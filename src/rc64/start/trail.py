"""What the earlier stages left behind at the start and what they changed in the program.

`Start` is the machine stopped at the hand-over, before the program's first instruction, and a
copy run on to the end of the path with every use of the memory as it was marked (`need`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.util import hx
from rc64.cpu.decode import decode
from rc64.start import screen
from rc64.start.path import PathError, Route, open_machine
from rc64.start.scout import LOW, Scout
from rc64.trace import inputs

NEARBY = 256  # how far off a branch or jump of an earlier stage still leads to its own code
VECTORS = 0x0300  # both answers leave the same here unless they change it: code may lie there
GAP = 64  # unused bytes between two leftover runs that join them
FILE_GAP = 1024  # ... when they came with the file and nothing has written there since
LEAST = 8  # bytes of a leftover run worth leaving out
FEW = 8  # bytes one instruction wrote, at most, to be a poke
BULK = 32  # ... and at least, to be a copier or decruncher
NEAR = 4  # bytes on each side that show what wrote the memory around a poke
# Frames between the pictures compared further from a rest; a prime meets every turn of an effect
SHOT = 11
AROUND = 60  # frames after a rest that are pictured


@dataclass
class Shot:
    frame: int
    pixels: list[bytearray]
    rows: list[str]


@dataclass
class Start:
    at: Scout  # stopped at the hand-over
    step: int
    frame: int
    events: list[inputs.Event]  # the path's input after it, frames counted from it
    end: Scout  # the copy at the end of the path, with `need` marked
    rests: list[dict[str, Any]]  # the path's rests after it
    shots: dict[str, list[Shot]] = field(default_factory=dict)  # per rest: the pictures around it


def shot(m: Scout) -> Shot:
    return Shot(m.frame, screen.picture(m), screen.rows(m))


def _player(events: list[inputs.Event], frame: int) -> inputs.Player:
    p = inputs.Player(inputs.Script(events))
    p.at(frame)
    return p


def reach(route: Route, pc: int, after: int) -> Scout:
    """A machine on the route stopped at the first arrival at `pc` after `after` steps."""
    assert route.m is not None
    before = [r for r in route.rests if 0 < r["step"] <= after]
    m = open_machine(route.data, route.fmt, route.entry, route.box)
    m.player, m.clears = _player(route.events, 0), set(route.clears)
    for r in [*before, None]:  # (the screens' answers move what counts as the running stage)
        got = m.go(int(r["frame"]) if r is not None else route.m.frame + 1,
                   None if r is not None else (pc, after))  # fmt: skip
        if r is None:
            if got[0] != "at":
                raise PathError(f"the path does not reach {hx(pc)} ({got[0]} at {hx(got[1])})")
        else:
            m.answer()
    return m


def copy(route: Route, m: Scout, events: list[inputs.Event]) -> Scout:
    out = open_machine(route.data, route.fmt, route.entry, route.box)
    out.restore(m.state())
    out.player, out.clears = _player(events, m.frame), set(route.clears)
    return out


def begin(route: Route, pc: int, after: int) -> Start:
    """The start at the first arrival at `pc` after `after` steps, and the path run on from it."""
    at = reach(route, pc, after)
    end = copy(route, at, route.events)
    end.mark = at.steps
    rests = [r for r in route.rests if r["step"] > at.steps]
    shots: dict[str, list[Shot]] = {}
    for i, r in enumerate(rests):
        end.go(int(r["frame"]))
        got = [shot(end)]
        nxt = int(rests[i + 1]["frame"]) if i + 1 < len(rests) else 1 << 30
        while end.frame < min(int(r["frame"]) + AROUND, nxt):
            if end.go(end.frame + SHOT)[0] != "frames":
                break
            got.append(shot(end))
        shots[r["id"]] = got
    later = [
        inputs.Event(max(0, e.frame - at.frame), **{k: v for k, v in e.__dict__.items()
                                                    if k != "frame"})
        for e in route.events if e.frame > at.frame
    ]  # fmt: skip
    return Start(at, at.steps, at.frame, later, end, rests, shots)


def _screen(m: Scout) -> range:
    at = screen.matrix(m)
    return range(at, at + 0x400)


def leftover(s: Start) -> list[tuple[int, int]]:
    """The spans of memory at the start that the earlier stages ran, or used up as packed data
    (`Scout.spent`), and the program does not use on the path (end exclusive)."""
    m, need = s.at, s.end.need
    held = _screen(m)
    if m.ram[0x8004:0x8009] == b"\xc3\xc2\xcd80":
        # (the reset read it, but it is no packed data: RESTORE goes on looking at it)
        need = need[:0x8000] + bytes([1]) * 9 + need[0x8009:]
    mine = [
        a for a in range(LOW, 0x10000)
        if (m.first[a] or m.spent[a]) and not need[a] and a not in held
    ]  # fmt: skip
    code: set[int] = set()  # (the operands of an instruction that ran go with it)
    for a in mine:
        code.update(b for b in range(a, min(a + 3, 0x10000)) if not need[b] and m.first[a])
    code |= _unrun(m, need, code)
    own = _own(m, need)
    near: list[list[int]] = []
    for a in sorted(code.union(mine)):
        if near and a - near[-1][1] <= GAP and _joined(m, need, own, near[-1][1], a):
            near[-1][1] = a + 1
        else:
            near.append([a, a + 1])
    out: list[list[int]] = []
    for a, b in near:  # (a byte or two the ROM happened to read are no end of a longer run)
        if b - a < LEAST:
            continue
        if out and _joined(m, need, own, out[-1][1], a):
            out[-1][1] = b
        else:
            out.append([a, b])
    for r in out:  # (their variables behind their code)
        while True:
            if r[1] in own and r[1] not in held:
                r[1] += 1
                continue
            more = next((a for a in range(r[1], min(r[1] + GAP, 0x10000))
                         if a in own and _variable(m, a)), None)  # fmt: skip
            if more is None or any(need[a] or a in held for a in range(r[1], more + 1)):
                break
            r[1] = more + 1
    return [(a, b) for a, b in out if b - a >= LEAST]


def _own(m: Scout, need: bytearray) -> set[int]:
    """The bytes an instruction of the earlier stages wrote that wrote only a few: their
    variables, and not what a copier or decruncher of theirs put in memory."""
    count = _writes(m)
    return {
        a for a in range(LOW, 0x10000)
        if (by := m.by[a]) and count[by] <= FEW and m.first[by] and not need[by] and not need[a]
    }  # fmt: skip


def _unrun(m: Scout, need: bytearray, code: set[int]) -> set[int]:
    """The branches of the earlier stages' code the path did not take: what their instructions
    lead to a short way off (a key nobody pressed), up to what the program uses."""
    out: set[int] = set()
    todo = [a for a in range(LOW, 0x10000) if m.first[a] and a in code]
    seen = set(todo)
    while todo:
        a = todo.pop()
        ins = decode(m.ram.__getitem__, a)
        if ins.info.jam or ins.mnemonic == "brk":
            continue
        body = range(a, min(a + ins.length, 0x10000))
        if any(need[b] for b in body):
            continue
        out.update(body)
        to = [
            t for t in (ins.branch_target, ins.abs_target) if t is not None and abs(t - a) < NEARBY
        ]
        if not ins.ends_path:
            to.append(ins.next)
        for t in to:
            if t not in seen and t >= LOW and not need[t]:
                seen.add(t)
                todo.append(t)
    return out


def _variable(m: Scout, a: int) -> bool:
    """Read back by the stage that wrote it: its own variable, not a change to the program."""
    return m.seen[a] > m.stamp[a]


def _writes(m: Scout) -> dict[int, int]:
    """How many bytes each instruction was the last to write."""
    count: dict[int, int] = {}
    for b in m.by:
        count[b] = count.get(b, 0) + 1
    return count


def _joined(m: Scout, need: bytearray, own: set[int], a: int, b: int) -> bool:
    """The gap `a`-`b` is unused and came with what is around it, or holds what the earlier
    stages' own code wrote there (a counter or a flag between their instructions)."""
    if b - a > FILE_GAP or any(need[a:b]):
        return False
    if b - a > GAP:
        return not any(m.stamp[a:b]) and all(m.loaded[a:b])
    bulk = m.by[a - 1], m.by[min(b, 0xFFFF)]
    return all(m.by[i] in bulk or i in own for i in range(a, b))


def pokes(s: Start, left: list[tuple[int, int]]) -> list[dict[str, Any]]:
    """Bytes of the program an earlier stage changed after they were in place: written by an
    instruction that wrote a few bytes only, among bytes a copier, a decruncher or the file put
    there."""
    m = s.at
    count = _writes(m)
    gone = {a for lo, hi in left for a in range(lo, hi)}
    held = _screen(m)
    out = []
    for a in range(LOW, 0x10000):
        by = m.by[a]
        if not by or count[by] > FEW or a in gone or a in held or m.before[a] == m.ram[a]:
            continue
        around = [m.by[i & 0xFFFF] for i in range(a - NEAR, a + NEAR + 1) if i != a]
        bulk = sum(1 for b in around if b != by and (count[b] >= BULK if b else True))
        if bulk < NEAR + 2 or not any(m.ram[i & 0xFFFF] for i in range(a - NEAR, a + NEAR + 1)):
            continue
        out.append({"addr": hx(a), "before": f"${m.before[a]:02X}", "after": f"${m.ram[a]:02X}",
                    "by": hx(by)})  # fmt: skip
    return out


def opposite(route: Route, s: Start, rest: str, keys: list[str], pc: int) -> dict[str, Any]:
    """The program's memory at the start when the rest is answered with `keys` instead: the
    bytes that differ (`given`: with the answer the path holds)."""
    i = next(n for n, r in enumerate(route.rests) if r["id"] == rest)
    other = Route(route.data, route.fmt, route.entry, route.box, out=route.out, prior=route.prior)
    other.keep = False  # (the path up to this screen is saved: it goes on from there)
    answers = [dict(a) for a in route.answers[: len(route.rests)]]
    answers = answers[: sum(1 for r in route.rests if r["step"] <= s.step)]
    answers[i] = {"do": "press", "keys": keys}
    out: dict[str, Any] = {"rest": rest, "keys": keys}
    if route.rests[i]["step"] <= 0:
        return {**out, "reached": False, "detail": "asked while VICE ran the disk", "differs": []}
    try:
        other.follow(answers)
        assert other.m is not None
        met = [c for c in other.m.handovers() if c.dst == pc and c.step >= other.rests[i]["step"]]
        if not met:
            return {**out, "reached": False, "differs": []}
        m = reach(other, pc, met[0].step)
    except (PathError, IndexError) as exc:
        return {**out, "reached": False, "detail": str(exc), "differs": []}
    held = _screen(s.at)
    diff = [a for a in range(VECTORS, 0x10000) if m.ram[a] != s.at.ram[a] and a not in held]
    gone = {a for lo, hi in leftover(s) for a in range(lo, hi)}
    return {**out, "reached": True, "differs": [
        {"addr": hx(a), "given": f"${s.at.ram[a]:02X}", "opposite": f"${m.ram[a]:02X}"}
        for a in diff if a not in gone
    ]}  # fmt: skip

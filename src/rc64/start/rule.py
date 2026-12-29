"""The free rule: what needs no judgement is settled with no model.

The *try* is a copy of the machine at the first rest with every likely key pressed in turn. A
program with a crack in front of it hands over, or speaks of cracks and cheats, on the way.
"""

from __future__ import annotations

from typing import Any

from rc64.start import path as pathmod
from rc64.start import screen
from rc64.start.path import Route
from rc64.start.scout import Candidate, Scout
from rc64.trace import inputs

USUAL = ("space", "joy2:fire", "return", "joy1:fire", "n", "f1", "space", "1", "f7", "joy2:fire")
EVERY = 40  # frames per key of the try
AFTER = 100  # frames the try runs on after a hand-over, to see that it was one
RUNS_ON = 16  # instructions of a hand-over's memory still run after the last: its program
READS_ON = 256  # ... or bytes of it still read
MOVER = 48  # instructions a stage that only copies the program into place runs, at most
AUTOSTART = 0xFCEC  # the KERNAL's reset enters a cartridge, or a signature in RAM, by `JMP ($8000)`


def survives(m: Scout, k: int, last: Candidate) -> tuple[int, int]:
    """How many instructions, and how many bytes read, the program after `last` takes from
    memory as it was at step `k`."""
    ran = {a for f, _l, s, a, sd in m.intervals() if f > last.step and s <= k and sd & 1}
    read = sum(1 for a in range(0x0400, 0x10000) if m.seen[a] > last.step and m.stamp[a] <= k)
    return len(ran), read


def in_place(m: Scout, c: Candidate, until: int) -> Candidate:
    """The hand-over after `c` at which the program is in place: a stage that runs a few
    instructions and enters what they wrote is a mover, and its code is dead then."""
    got = m.handovers()
    i = next(n for n, x in enumerate(got) if x.step == c.step)
    for nxt in got[i + 1 :]:
        ran = {a for f, _l, _s, a, sd in m.intervals() if c.step < f <= nxt.step and sd & 1}
        if nxt.step > until or nxt.kind != "written" or len(ran) > MOVER:
            break
        c = nxt
    return c


def before_rest(route: Route) -> list[Candidate]:
    """The hand-overs before the first rest, the file's own entry among them."""
    assert route.m is not None
    first = route.rests[0]["step"] if route.rests else route.m.steps
    return [c for c in route.m.handovers() if c.step <= first]


def own_entry(route: Route) -> Candidate | None:
    """The hand-over out of the ROM into the file itself, when the path began with one: BASIC's
    `SYS`, or a file that started by being loaded."""
    assert route.m is not None
    got = before_rest(route)
    if not got or not got[0].rom:
        return None
    alone = route.m.drive.alone is not None
    return got[0] if got[0].files == int(alone) else None


def reset_entry(route: Route) -> Candidate | None:
    """The last time before the first rest that the KERNAL's reset entered the program through a
    cartridge signature in RAM. What ran before only got there: the reset set up the machine, and
    a program in memory all along is entered here and not at the file's own first instruction."""
    got = [c for c in before_rest(route) if c.src == AUTOSTART]
    return got[-1] if got else None


def earliest(route: Route) -> tuple[Candidate | None, list[dict[str, Any]]]:
    """The hand-over before the first rest whose memory the program still uses after the last
    one (None: the file's own entry), with the count for each."""
    m = route.m
    assert m is not None
    got = before_rest(route)
    if not got:
        return None, []
    last = got[-1]
    reset = reset_entry(route)
    tried: list[Candidate | None] = [None, *got]
    if reset is not None:
        tried = [c for c in got if c.step >= reset.step]
    seen = []
    pick: Candidate | None = None
    chosen = False
    for c in tried:
        ran, read = survives(m, c.step if c is not None else 0, last)
        ok = c is last or ran >= RUNS_ON or read >= READS_ON
        seen.append({"at": f"${c.dst:04X}" if c is not None else "the file",
                     "instructions": ran, "bytes_read": read})  # fmt: skip
        if ok and not chosen:
            pick, chosen = c, True
    own = own_entry(route)
    if pick is not None and (own is None or pick.step != own.step):
        pick = in_place(m, pick, last.step)
    return pick, seen


def attempt(route: Route) -> dict[str, Any]:
    """The try from the first rest: the keys pressed, the hand-overs into new memory it met and
    the words its screens showed."""
    m0 = route.m
    assert m0 is not None
    keys = list(dict.fromkeys(route.rests[0]["wants"]))
    keys += [k for k in USUAL if k not in keys or k in ("space", "joy2:fire")]
    m = route.fork(m0.state(), [])
    m.answer()
    known = {(c.step, c.dst) for c in m.handovers()}
    events: list[inputs.Event] = []
    words: set[str] = set()
    pressed: list[str] = []
    stop = None
    found: list[Candidate] = []
    for k in keys:
        events += pathmod.events_of({"keys": [k]}, m.frame)
        pressed.append(k)
        m.player = inputs.Player(inputs.Script(events))
        m.player.at(m.frame)
        reason, _pc, _d = m.go(m.frame + EVERY)
        words |= set(screen.words([" ".join(screen.text(m))]))
        m.answered = True
        new = [c for c in m.cands if (c.step, c.dst) not in known and c.kind == "written"]
        if new and reason == "frames":
            reason, _pc, _d = m.go(m.frame + AFTER)
            words |= set(screen.words([" ".join(screen.text(m))]))
            found = [c for c in m.handovers() if (c.step, c.dst) not in known
                     and c.kind == "written"]  # fmt: skip
        if reason != "frames":
            stop = reason
            break
        if found:
            break
    return {
        "pressed": pressed, "words": sorted(words), "stop": stop,
        "handovers": [{"from": f"${c.src:04X}", "to": f"${c.dst:04X}", "written": c.fresh}
                      for c in found],
    }  # fmt: skip


def decide(route: Route, ask: bool = False) -> dict[str, Any]:
    """`rule`: `clean`, `decrunchers` or `ask`, with the reasons; for the first two `start` is
    the step of the hand-over (None: the file's own entry). `route` stands at its first rest."""
    if ask:
        return {"rule": "ask", "reasons": ["the search was asked for (--ask)"], "start": None}
    if not route.rests or route.stop is not None:
        why = (route.stop or {}).get("reason", "no rest")
        detail = (route.stop or {}).get("detail", "")
        return {"rule": "stopped", "start": None,
                "reasons": [f"the path stopped before a screen: {why} {detail}".strip()],
                }  # fmt: skip
    if route.fmt == "vsf" and route.box is None:
        return {"rule": "clean", "start": None,
                "reasons": ["a snapshot starts at the moment it was taken"]}  # fmt: skip
    first = route.rests[0]
    reasons: list[str] = []
    if first["words"]:
        reasons.append(f"screen {first['id']} or its texts say " + ", ".join(first["words"]))
    tried: dict[str, Any] | None = None
    if not reasons:
        tried = attempt(route)
        for h in tried["handovers"]:
            at = f"{h['from']} -> {h['to']}, {h['written']} bytes"
            reasons.append("after input the program at the first screen hands over to memory "
                           f"written since: {at}")  # fmt: skip
        if tried["words"]:
            reasons.append("a later screen says " + ", ".join(tried["words"]))
    if reasons:
        return {"rule": "ask", "reasons": reasons, "try": tried, "start": None}
    pick, seen = earliest(route)
    own = own_entry(route)
    same = pick is None or (own is not None and pick.step == own.step)
    if route.fmt == "vsf" and pick is None:
        return {"rule": "loaded", "try": tried, "memory": seen, "start": 0, "reasons": [
            "the disk's own loader brought the program in on a real drive, and nothing hands over "
            "after its last transfer: the hand-over itself cannot be isolated, so the program is "
            "taken from the machine at the end of that loading"]}  # fmt: skip
    got = before_rest(route)
    n = sum(1 for c in got if c.kind == "written")
    why = (
        "nothing hands over before the first screen or after input there" if same and not n else
        "the file's own code still runs after every hand-over: it moves parts of itself" if same
        else "the code in front only resets the machine, and the reset enters the program at "
        f"${pick.dst:04X} through the cartridge signature it finds in RAM"  # type: ignore[union-attr]
        if not n and pick is reset_entry(route)
        else f"{n} hand-over(s) before the first screen, none after input there; the memory at "
        f"${pick.dst:04X} is the first the program goes on using"  # type: ignore[union-attr]
    )  # fmt: skip
    return {"rule": "clean" if same else "decrunchers", "reasons": [why], "try": tried,
            "memory": seen, "start": None if same else pick.step}  # type: ignore[union-attr]  # fmt: skip

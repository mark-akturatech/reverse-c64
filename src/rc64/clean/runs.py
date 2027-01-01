"""What the program does with the bytes it starts with.

`Need` runs the program on rc64's machine and notes for every cell of memory whether the value it
starts with is ever used: run, read or shown by the VIC before anything was written there. The
same for the chips' registers and the color RAM. A cell written first needs no start value.
"""

from __future__ import annotations

import hashlib
import json
from array import array
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.relocate.evidence import spread
from rc64.relocate.step import Logged
from rc64.store.workspace import Workspace
from rc64.trace import inputs, profile, recorder
from rc64.trace.inputs import Event, Script
from rc64.trace.shown import STAYS, Span

FRAMES = 1500
VIDEO = -1  # who shows a cell, where others are read by an instruction
AFTER = 250  # frames a scene goes on after it used something new
PLAY = 200  # the frame from which the play script moves the stick, its start keys pressed
Scripts = list[tuple[str, Script]]
CARTRIDGE = ("roml", "romh")  # a write there goes to the RAM beneath
OWN = ("ram", *CARTRIDGE)  # where the program's own bytes answer


def play_script(frames: int, seed: int) -> Script:
    """The keys a title screen waits for, then the stick moved at random: a game under way."""
    ev = []
    for n, k in enumerate(("space", "return", "y", "f1")):
        ev += [Event(40 * n + 40, keys_down=(k,)), Event(40 * n + 45, keys_up=(k,))]
    ev += [Event(e.frame + PLAY, joy2=e.joy2)
           for e in inputs.random_script(seed, max(1, frames - PLAY)).events]  # fmt: skip
    return Script(ev, f"play:{seed}")


def scripts(ws: Workspace, frames: int) -> Scripts:
    """The four profile scripts, two of play, and each input the workspace's tests used."""
    out: Scripts = [(n, profile.script(n, frames)) for n in profile.SCRIPTS]
    out += [(f"play {n}", play_script(frames, n)) for n in (1, 2)]
    seen = {json.dumps([e.to_json() for e in s.events]) for _n, s in out}
    for p in sorted((ws.dir / "probes").glob("*/steps/0001.json")):
        got = (json.loads(p.read_text(encoding="utf-8")).get("request") or {}).get("input")
        try:
            s = inputs.from_json(got)
        except inputs.ScriptError:
            continue
        key = json.dumps([e.to_json() for e in s.events])
        if key not in seen:
            seen.add(key)
            out.append((f"test {hashlib.sha256(key.encode()).hexdigest()[:6]}", s))
    return out


@dataclass(frozen=True)
class Forced:
    """A run with bytes of the program set by hand, which brings it to a scene no input reaches."""

    name: str
    sets: tuple[tuple[int, int], ...]  # address, value
    script: Script
    frames: int


def forced(ws: Workspace) -> list[Forced]:
    """The runs the documents' confirmed tests made that way (the end of a level, a caught enemy),
    one for each set of bytes: the longest."""
    docs = (ws.semantics().get("_program") or {}).get("docs") or {}
    told = [c for d in docs.values() if isinstance(d, dict)
            for c in [*(c for s in d.get("sections") or [] for c in s.get("claims") or []),
                      *(d.get("bugs") or [])]]  # fmt: skip
    best: dict[tuple[tuple[int, int], ...], tuple[int, str]] = {}
    for c in told:
        t = c.get("test") or {}
        if (c.get("result") or {}).get("verdict") != "confirmed" or not t.get("overrides") \
                or t.get("script") not in profile.SCRIPTS:  # fmt: skip
            continue
        sets = tuple(sorted((parse_hex(x["addr"]), parse_hex(x["value"])) for x in t["overrides"]))
        best[sets] = max(best.get(sets, (0, "")), (int(t["frames"]), str(t["script"])))
    out = []
    for sets, (n, name) in sorted(best.items()):
        said = " ".join(f"{hx(a)}=${v:02X}" for a, v in sets)
        out.append(Forced(f"{name} with {said}", sets, profile.script(name, n), n))
    return out


class Need(Logged):
    """A run written down (`Logged`) that also notes which start values it uses."""

    def __init__(self, *args: Any, **kw: Any) -> None:
        super().__init__(*args, **kw)
        self.first = bytearray(0x10000)  # 1: the start value was used, 2: written first
        self.io_first: dict[int, str] = {}  # a register or color cell -> read | write
        self.io_when: dict[int, int] = {}  # -> the frame it was first written in
        self.looks: dict[Span, int] = {}
        self.used_at: dict[int, int] = {}  # a cell whose start value was used -> the frame
        self.code: set[int] = set()
        self.by: dict[int, int] = {}  # a cell -> the instruction that first used what it held

    def use(self, a: int) -> None:
        if not self.first[a]:
            self.first[a] = 1
            self.used_at[a] = self.frame

    def step(self) -> Any:
        pc = self.pc
        if pc not in self.code and self.pages[pc >> 12] in OWN:
            self.code.add(pc)
            for a in range(pc, pc + self.fetch().length):
                self.use(a & 0xFFFF)
        return super().step()

    def read(self, addr: int) -> int:
        a = addr & 0xFFFF
        if 0xD000 <= a < 0xE000 and self.pages[0xD] == "io":
            self.io_first.setdefault(a, "read")
        elif self.pages[a >> 12] in OWN and not self.first[a]:
            self.first[a] = 1
            self.used_at[a] = self.frame
            self.by[a] = self.pc
        return super().read(addr)

    def write(self, addr: int, value: int) -> None:
        a = addr & 0xFFFF
        if 0xD000 <= a < 0xE000 and self.pages[0xD] == "io":
            self.io_first.setdefault(a, "write")
            self.io_when.setdefault(a, self.frame)
        elif not self.first[a] and self.pages[a >> 12] not in CARTRIDGE:
            self.first[a] = 2
        super().write(addr, value)

    def showed(self, now: list[Span]) -> None:
        super().showed(now)
        for s in now:
            n = self.looks[s] = self.looks.get(s, 0) + 1
            if n == STAYS:  # (shown for good, not leftovers for a moment)
                for a in range(s[0], min(s[1], 0x10000)):
                    self.by.setdefault(a, VIDEO)
                    self.use(a)


@dataclass
class Use:
    """What the runs did, joined."""

    used: set[int] = field(default_factory=set)  # cells whose start value was used
    written: set[int] = field(default_factory=set)  # cells some run wrote before reading
    ran: set[int] = field(default_factory=set)  # instructions
    io: dict[int, tuple[str, int]] = field(default_factory=dict)  # first access, frame written
    shown: set[int] = field(default_factory=set)
    runs: list[dict[str, Any]] = field(default_factory=list)
    by: dict[int, int] = field(default_factory=dict)  # a cell -> the instruction, VIDEO
    scenes: dict[str, int] = field(default_factory=dict)  # a forced run -> the frames that tell


def _one(job: tuple[bytes, str, dict[str, bytes], str, Script, int]) -> dict[str, Any]:
    data, fmt, rom, name, script, frames = job
    m = recorder.start(Need, data, fmt, rom, script)
    m.log = array("I")
    why, pc, detail = m.run_frames(frames)
    return {"script": name, "frames": min(m.frame, frames), "stop": why, "detail": detail,
            "pc": pc, "steps": m.steps, "first": bytes(m.first),
            "ran": m.code, "at": m.used_at, "by": m.by, "io": m.io_first, "when": m.io_when,
            "shown": [s for s, n in m.looks.items() if n >= STAYS]}  # fmt: skip


def use(data: bytes, fmt: str, rom: dict[str, bytes], todo: Scripts, frames: int,
        more: list[Forced] | None = None) -> Use:  # fmt: skip
    from rc64.clean.proof import patched  # noqa: PLC0415

    out = Use()
    jobs = [(data, fmt, rom, n, s, frames) for n, s in todo]
    by_hand = [{a for a, _v in x.sets} for x in more or []]  # (its own doing, not the program's)
    jobs += [(patched(data, fmt, dict(x.sets)), fmt, rom, x.name, x.script, x.frames)
             for x in more or []]  # fmt: skip
    got = spread(_one, jobs)
    for r, cells in zip(got[len(todo) :], by_hand, strict=True):
        ran = {a for a in cells if a in r["ran"] or a - 1 in r["ran"] or a - 2 in r["ran"]}
        r["first"] = bytes(0 if a in cells - ran else v for a, v in enumerate(r["first"]))
        r["by"] = {a: w for a, w in r["by"].items() if a not in cells - ran}
    out.scenes = _telling(got[: len(todo)], got[len(todo) :])
    for r in got:
        out.used |= {a for a, v in enumerate(r["first"]) if v == 1}
        out.written |= {a for a, v in enumerate(r["first"]) if v == 2}
        out.ran |= r["ran"]
        out.by = r["by"] | out.by
        for s, e, _what in r["shown"]:
            out.shown |= set(range(s, min(e, 0x10000)))
        for a, how in r["io"].items():
            when = r["when"].get(a, frames)
            old = out.io.get(a, (how, when))
            out.io[a] = ("read" if "read" in (how, old[0]) else how, max(when, old[1]))
        out.runs.append({k: r[k] for k in ("script", "frames", "stop", "detail", "steps")})
    return out


def _telling(plain: list[dict[str, Any]], more: list[dict[str, Any]]) -> dict[str, int]:
    """Each forced run -> the frame up to which it uses bytes of the program no run before it did,
    0 when it uses none: what only repeats the others proves nothing about the clean program."""
    seen: set[int] = set().union(*(r["at"] for r in plain)) if plain else set()
    out = {}
    for r in sorted(more, key=lambda r: (-len(r["at"].keys() - seen), r["script"])):
        new = r["at"].keys() - seen
        out[r["script"]] = max((r["at"][a] for a in new), default=-1) + 1
        seen |= new
    return out


def telling(more: list[Forced], use: Use) -> list[Forced]:
    """The scenes that use something the others do not, each as long as it does."""
    return [replace(x, frames=min(x.frames, n + AFTER)) for x in more
            if (n := use.scenes.get(x.name, x.frames))]  # fmt: skip


USE = 3  # the number of what `use` says


def kept_use(path: Path, data: bytes, fmt: str, rom: dict[str, bytes], todo: Scripts,
             frames: int, more: list[Forced] | None = None) -> Use:  # fmt: skip
    """`use`, or what the same runs said the last time (`path`)."""
    from rc64.clean.view import cells, rows  # noqa: PLC0415

    said = json.dumps([USE] + [n for n, _s in todo] + [frames]
                      + [[x.name, x.frames] for x in more or []]).encode()  # fmt: skip
    key = hashlib.sha256(data + said).hexdigest()
    old = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    if old.get("key") == key and "scenes" in old:
        return Use(cells(old["used"]), cells(old["written"]), cells(old["ran"]),
                   {int(a): (h, w) for a, (h, w) in old["io"].items()}, cells(old["shown"]),
                   old["runs"], {int(a): w for a, w in old["by"].items()},
                   old["scenes"])  # fmt: skip
    got = use(data, fmt, rom, todo, frames, more)
    save(path, {"key": key, "used": rows(got.used), "written": rows(got.written),
                "ran": rows(got.ran), "io": got.io, "shown": rows(got.shown),
                "runs": got.runs, "by": got.by, "scenes": got.scenes})  # fmt: skip
    return got


def save(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=1) + "\n", encoding="utf-8")

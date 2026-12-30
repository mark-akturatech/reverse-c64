"""The original and the moved program in step on rc64's machine.

The machine counts steps, not cycles, so both take the same path at any distance. The original's
run is written down (every instruction, every address read or written, every value a chip gets);
the moved program's run is compared with it through the map of moves while it runs, and stops at the
first difference: the address there is one the source did not write as a label.

One difference is right: a pointer that walks over data crosses its page at another moment when the
data moved by less than a page (`inc lo / bne / inc hi`). There the two may part at a branch, when
they meet again within a few instructions and all one did more is step the high half of a known
pointer; its steps then count as the original's, and the pointer's next use is compared as ever.
"""

from __future__ import annotations

import contextlib
import zlib
from array import array
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from rc64.trace import recorder
from rc64.trace.inputs import Script
from rc64.trace.origins import Tracer
from rc64.trace.shown import STAYS, Span, Watching

EXEC, READ, WRITE, CHIP, SHOW = 1 << 24, 2 << 24, 3 << 24, 4 << 24, 5 << 24
KIND = 7 << 24
FIXED = 8 << 24  # with one of them: a ROM or a chip answers there, wherever the program lies
WHAT = {EXEC: "runs at", READ: "reads", WRITE: "writes", CHIP: "gives the chip",
        SHOW: "has the VIC show"}  # fmt: skip


DETOUR = 4  # instructions either run may take to meet the other again


class _Differs(Exception):
    pass


class Logged(Watching):
    """A run written down."""

    log: array[int]
    only = True
    view: list[Span] = []  # noqa: RUF012 (replaced, never changed)

    def load_cart(self, data: bytes) -> None:
        # (the processor's look at the reset vector is no part of the run)
        self.note = lambda what: None  # type: ignore[method-assign]
        super().load_cart(data)
        del self.note

    def note(self, what: int) -> None:
        self.log.append(what)

    def fixed(self, a: int) -> int:
        return 0 if self.pages[a >> 12] in ("ram", "roml", "romh") else FIXED

    def showed(self, now: list[Span]) -> None:
        self.view = now
        same = 0
        for s, e, _what in now:
            same = zlib.crc32(self.ram[s:e], same)
        self.note(SHOW | FIXED | same & 0xFFFFFF)

    def step(self) -> Any:
        self.note(EXEC | self.fixed(self.pc) | self.pc)
        return super().step()

    def read(self, addr: int) -> int:
        a = addr & 0xFFFF
        if a != self.jsr_fetch:
            self.note(READ | self.fixed(a) | a)
        return super().read(addr)

    def write(self, addr: int, value: int) -> None:
        a = addr & 0xFFFF
        if 0xD000 <= a < 0xE000 and self.pages[0xD] == "io":
            self.note(WRITE | FIXED | a)
            self.note(CHIP | FIXED | value & 0xFF)
        else:
            self.note(WRITE | a)  # (under a ROM too)
        super().write(addr, value)


class Followed(Logged):
    """The moved program's run, held against the original's."""

    want: array[int]
    to: list[int]  # where each address of the original went
    highs: frozenset[int] = frozenset()  # the high halves of the program's pointers, moved
    i = 0
    branched = False  # the instruction before was a branch
    apart: list[int] | None = None  # what this run did since it left the original at a branch
    held = 0  # the step count there
    carries = 0
    brief = 0  # frames that showed something else for less than `STAYS`

    def __init__(self, *args: Any, **kw: Any) -> None:
        super().__init__(*args, **kw)
        self.odd: dict[tuple[int, ...], int] = {}  # a picture's registers -> frames in a row

    def moved(self, w: int) -> int:
        kind = w & 0xFF000000
        return w if kind & FIXED else kind | self.to[w & 0xFFFF]

    def note(self, what: int) -> None:
        if self.apart is not None:
            self.apart.append(what)
            return
        i = self.i
        # (an address that is the same in both is wrong when its byte moved)
        if i >= len(self.want) or what != self.moved(self.want[i]):
            if i >= len(self.want) or not self._passing(what, self.want[i]):
                raise _Differs
        elif what & KIND == SHOW:
            self.odd.pop(self._picture(), None)
        self.i = i + 1

    def _picture(self) -> tuple[int, ...]:
        return tuple(self.register(a) for a in (0xD011, 0xD018, 0xDD00))

    def _passing(self, what: int, want: int) -> bool:
        """Another picture for a moment: a program that fills its screen shows what lay there
        before, addresses that moved included. Graphics that moved stay wrong."""
        if what & KIND != SHOW or want & KIND != SHOW:
            return False
        n = self.odd[self._picture()] = self.odd.get(self._picture(), 0) + 1
        self.brief += 1
        return n < STAYS

    def step(self) -> Any:
        at, i = EXEC | self.fixed(self.pc) | self.pc, self.i
        if self.apart is None and self.branched and i < len(self.want):
            w = self.want[i]
            if _runs(w) and self.moved(w) != at:
                self.apart, self.held = [], self.steps
        self.branched = self.ram[self.pc] & 0x1F == 0x10 and not at & FIXED
        out = super().step()
        if self.apart is not None:
            self._meet(self.apart)
        return out

    def _meet(self, mine: list[int]) -> None:
        """Go on as one when the original comes to this place too, a carry apart."""
        at = EXEC | self.fixed(self.pc) | self.pc
        theirs: list[int] = []
        n = 0
        for j in range(self.i, len(self.want)):
            w = self.moved(self.want[j])
            if _runs(w):
                if w == at and self._carry(theirs, mine):
                    self.i, self.steps, self.apart = j, self.held + n, None
                    self.carries += 1
                    return
                n += 1
                if n > DETOUR:
                    break
            theirs.append(w)
        if sum(map(_runs, mine)) >= DETOUR:
            raise _Differs
        self.steps = self.held  # (no frame ends in between)

    def _carry(self, theirs: list[int], mine: list[int]) -> bool:
        a, b = ([w for w in x if not _runs(w)] for x in (theirs, mine))
        if len(a) < len(b):
            a, b = b, a
        cells = {w & 0xFFFF for w in a if w & 0x0F000000 == WRITE} & self.highs
        return any(a != b and [w for w in a if w & 0xFFFF != c] == b for c in cells)


@dataclass
class Lockstep:
    script: str
    frames: int
    steps: int
    same: bool
    ran: set[int]  # instruction addresses the original ran
    detail: dict[str, Any]
    carries: int = 0  # pointers that crossed a page at another moment
    brief: int = 0  # frames whose picture was another for a moment


def write_down(
    data: bytes, fmt: str, rom: dict[str, bytes], script: Script, frames: int
) -> tuple[Logged, str]:
    """The original's run, and why it ended."""
    one = recorder.start(Logged, data, fmt, rom, script)
    one.log = array("I")
    return one, one.run_frames(frames)[0]


def follow(
    one: Logged,
    stop: str,
    b: bytes,
    fmt: str,
    rom: dict[str, bytes],
    script: tuple[str, Script],
    frames: int,
    to: Callable[[int], int],
    highs: set[int],
) -> Lockstep:
    """The moved program `b` held against the run `one`."""
    two = recorder.start(Followed, b, fmt, rom, script[1])
    return hold(one, stop, two, script[0], frames, to, highs)


def hold(
    one: Logged, stop: str, two: Followed, name: str, frames: int,
    to: Callable[[int], int], highs: set[int],
) -> Lockstep:  # fmt: skip
    """The machine `two`, ready at the program's first instruction, held against the run `one`."""
    ran = {w & 0xFFFF for w in one.log if w & 0xFF000000 == EXEC}  # (not the ROM's)
    two.want, two.to, two.log = one.log, [to(a) for a in range(0x10000)], one.log
    two.highs = frozenset(two.to[a] for a in highs)
    out = Lockstep(name, min(one.frame, frames), one.steps, True, ran, {"stop": stop})
    try:
        two.run_frames(frames)
        out.carries, out.brief = two.carries, two.brief
        if two.i == len(one.log) and two.apart is None:
            return out
    except _Differs:
        pass
    out.same, out.steps = False, two.steps
    out.detail |= _difference(one.log, two, to)
    return out


def _runs(note: int) -> bool:
    return note & 0x07000000 == EXEC


def _difference(log: array[int], two: Followed, to: Callable[[int], int]) -> dict[str, Any]:
    i = min(two.i, len(log) - 1)
    k = i
    while k > 0 and not _runs(log[k]):
        k -= 1
    if _runs(log[i]):  # (the instruction before it went to the wrong place)
        k = i - 1
        while k > 0 and not _runs(log[k]):
            k -= 1
    kind, value, fixed = log[i] & 0x07000000, log[i] & 0xFFFF, log[i] & FIXED
    if kind == SHOW:  # (what it shows that did not stay, else the first area)
        moved = [a for s, e, _ in two.view for a in range(s, e) if to(a) != a]
        value, fixed = moved[0] if moved else two.view[0][0] if two.view else 0, 0
    return {"site": log[k] & 0xFFFF, "what": WHAT[kind], "address": value,
            "wanted": value if fixed else to(value),
            "step": sum(1 for w in log[: i + 1] if _runs(w))}  # fmt: skip


def blame(
    data: bytes, fmt: str, rom: dict[str, bytes], script: Script, frames: int, site: int, steps: int
) -> list[int]:
    """The image bytes the address used at `site` was made from, in the original's run up to the
    step where the moved one left it."""

    class Until(Tracer):
        def step(self) -> Any:
            if self.steps > steps:
                raise _Differs
            return super().step()

    m = recorder.start(Until, data, fmt, rom, script)
    with contextlib.suppress(_Differs):
        m.run_frames(frames)
    us = [u for u in m.uses.values() if u.site == site]
    return sorted({x for u in us for x in (*u.lo, *u.hi)})

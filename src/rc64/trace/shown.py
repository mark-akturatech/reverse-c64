"""Which memory the VIC reads for its picture, from its registers as they are now:
the screen, the characters the screen uses or the bitmap, the sprites that are on. The bytes
stay at their addresses in the program, whatever else a character set's 2 KB hold (code behind the
32 characters a level uses).

A program may show several pictures in a frame: `Watching` looks once a frame and before every
write that changes where the VIC reads (`$D011`, `$D018`, `$DD00`). A program sets these one after
the other; what the VIC would read between two such writes, for less than a raster line or two
(`STOOD` instructions), nobody sees.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from rc64.trace.recorder import Recorder

Span = tuple[int, int, str]  # start, end, what is there
LEFT, RIGHT, TOP, BOTTOM = 24, 344, 51, 251  # the first column and line shown, the first not
STOOD = 40
STAYS = 5  # looks from which on a picture is meant: a program that fills its screen shows leftovers
SWITCHES = frozenset({0xD011, 0xD018, 0xDD00})


def spans(ram: Sequence[int], io: Callable[[int], int], only: bool = False) -> list[Span]:
    """`io(address)`: a register's value. Characters: from the set's start to the last one the
    screen uses, or, with `only`, those it uses alone (what is between them nobody sees)."""
    if not io(0xD011) & 0x10:
        return []
    bank = (3 - ((io(0xDD00) | ~io(0xDD02)) & 3)) * 0x4000
    rom = bank in (0x0000, 0x8000)

    def seen(off: int) -> bool:
        return not (rom and 0x1000 <= off < 0x2000)  # (the character ROM lies over it)

    out: list[Span] = []
    at = (io(0xD018) >> 4) * 0x400
    screen = bank + at
    if seen(at):
        out.append((screen, screen + 1000, "a screen"))
        on = [n for n in range(8) if io(0xD015) >> n & 1 and _visible(io, n)]
        if on:
            out.append((screen + 0x3F8, screen + 0x3F9 + on[-1], "a screen"))
        for n in on:
            s = ram[screen + 0x3F8 + n] * 64
            if seen(s):
                out.append((bank + s, bank + s + 63, "sprites"))
    if io(0xD011) & 0x20:
        s = (io(0xD018) & 8) * 0x400
        out.append((bank + s, bank + s + 8000, "a bitmap"))
    else:
        s = (io(0xD018) >> 1 & 7) * 0x800
        if seen(s) and seen(at):
            mask, at = 0x3F if io(0xD011) & 0x40 else 0xFF, bank + s
            used = sorted({c & mask for c in ram[screen : screen + 1000]})
            if only:
                out += [(at + 8 * c, at + 8 * c + 8, "characters") for c in used]
            else:
                out.append((at, at + 8 * used[-1] + 8, "characters"))
    return out


def _visible(io: Callable[[int], int], n: int) -> bool:
    """The sprite is on the screen, not parked beside it."""
    x, y = io(0xD000 + 2 * n) | (io(0xD010) >> n & 1) << 8, io(0xD001 + 2 * n)
    wide = 48 if io(0xD01D) >> n & 1 else 24
    high = 42 if io(0xD017) >> n & 1 else 21
    return x + wide > LEFT and x < RIGHT and y + high > TOP and y < BOTTOM


class Watching(Recorder):
    """A run that calls `showed` with every picture."""

    only = False  # (see `spans`)
    since = -STOOD  # the step the VIC reads where it reads now

    def register(self, a: int) -> int:
        return self.io[a - 0xD000]

    def showed(self, now: list[Span]) -> None:
        raise NotImplementedError

    def _tick(self) -> None:
        super()._tick()
        self._look()

    def write(self, addr: int, value: int) -> None:
        a = addr & 0xFFFF
        if a in SWITCHES and self.pages[0xD] == "io" and self.register(a) != value & 0xFF:
            self._look()
            self.since = self.steps
        super().write(addr, value)

    def _look(self) -> None:
        if self.steps - self.since >= STOOD:
            self.showed(spans(self.ram, self.register, self.only))

"""What a profile run's display was made of: each glyph, sprite and screen cell the VIC showed,
with its mode and colours and the image address its bytes came from (run-profile spec, design
D1 and D2 of graphics-decode).

`origin` follows bytes: every RAM address starts as its own origin; a write takes the origin
of the last read of the written value when that read is at most `FRESH` instructions old, else
the byte is computed (-1). Character ROM bytes have the origin `ROM` + their offset. A store
through a pointer reads the pointer first; those reads are left out. Two equal values read close
together can swap origins, which gives single odd bytes: only runs of bytes are kept.

`Display` samples. The machine takes one interrupt a frame, so the handlers of a raster chain
each leave their registers for a whole frame: a state is sampled when the next raster
interrupt is entered and counts for the lines from its own compare line to the next one's. A
frame with no raster interrupt is sampled at its end, for every line. Nothing is sampled in the
first `SETTLE` frames, where the chips still hold what the machine started with. Sprites are
sampled every time, characters in bursts (`BURST` frames every `EVERY`).

A program that unpacks its shapes to sprite blocks at the start may show a few of them in a run.
The blocks beside a shown one that hold a moved shape of their own, with something else behind it,
are kept as sprites without a reading (`beside`).
"""

from __future__ import annotations

from collections import Counter
from typing import Any

ROM = 0x10000  # origins of character ROM bytes
COMPUTED = -1
FRESH = 40  # instructions between the read of a value and its store
SETTLE = 10
EVERY, BURST = 25, 8
INDIRECT_STORES = frozenset({0x81, 0x91, 0x83, 0x93})
SPRITE_MIN = 12  # bytes of one origin run that make a sprite's frame known
NARROW_MIN = 10  # lines of a frame of one or two bytes a line (8 are a character drawn in)
CELL_MIN = 4  # screen cells of one run worth keeping
TOP, BOTTOM = 51, 251  # the raster lines of the display
TOPS = 3  # readings kept per glyph and frame

Band = tuple[int, int] | None  # raster lines (from, to), None for every line


def in_band(band: Band, line: int) -> bool:
    if band is None or band[0] == band[1]:
        return True
    lo, hi = band
    return lo <= line < hi if lo < hi else line >= lo or line < hi


def run_of(origins: list[int], least: int) -> tuple[int, int, int, int] | None:
    """(origin of the frame's first byte, first byte, last byte + 1, bytes a line) of the commonest
    straight run in a shape's `origins`, first and last as bytes of the shape. A frame of one or
    two bytes a line fills the left of the sprite, its lines 3 shape bytes apart. None with fewer
    than `least` bytes on a run (`NARROW_MIN` lines for the narrower frames)."""
    best: tuple[int, int, int] | None = None
    for wide in (3, 2, 1):
        c = Counter(
            o - i // 3 * wide - i % 3 for i, o in enumerate(origins) if o >= 0 and i % 3 < wide
        )
        if not c:
            continue
        base, n = max(c.items(), key=lambda t: (t[1], -t[0]))
        if n >= (least if wide == 3 else NARROW_MIN * wide) and (best is None or n > best[0]):
            best = n, base, wide
    if best is None:
        return None
    _n, base, wide = best
    on = [i for i, o in enumerate(origins) if i % 3 < wide and o == base + i // 3 * wide + i % 3]
    return base, on[0], on[-1] + 1, wide


class Display:
    """The samples of one run. The machine calls `read` and `wrote` per access and `sample`."""

    def __init__(self) -> None:
        self.origin = list(range(0x10000))
        self.last: list[tuple[int, int]] = [(COMPUTED, -FRESH - 1)] * 256
        self.sprites: dict[tuple[int, int, int, int], Counter[tuple[Any, ...]]] = {}
        self.blocks: set[tuple[int, int]] = set()  # (bank, pointer) shown
        self.glyphs: dict[int, Counter[tuple[Any, ...]]] = {}
        self.charsets: dict[tuple[Any, ...], int] = {}
        self.screens: dict[tuple[Any, ...], dict[int, Counter[int]]] = {}

    def wrote(self, addr: int, value: int, step: int) -> None:
        got, at = self.last[value]
        self.origin[addr] = got if step - at <= FRESH else COMPUTED

    # ---- samples --------------------------------------------------------------------------------

    def sample(self, ram: bytearray, io: bytearray, colour: bytearray, band: Band,
               chars: bool) -> None:  # fmt: skip
        if not io[0x11] & 0x10:
            return
        base = (3 - ((io[0xD00] | ~io[0xD02]) & 3)) * 0x4000
        self._sprites(ram, io, base, band)
        if chars and not io[0x11] & 0x20:
            self._chars(ram, io, colour, base, band)

    @staticmethod
    def _rom(base: int, off: int) -> bool:
        return base in (0x0000, 0x8000) and 0x1000 <= off < 0x2000

    def _sprites(self, ram: bytearray, io: bytearray, base: int, band: Band) -> None:
        pointers = base + (io[0x18] >> 4) * 0x400 + 0x3F8
        for n in range(8):
            y = io[2 * n + 1]
            if not io[0x15] >> n & 1 or not TOP - 21 < y < BOTTOM or not in_band(band, y):
                continue
            off = ram[pointers + n] * 64
            if self._rom(base, off):
                continue
            got = run_of(self.origin[base + off : base + off + 63], SPRITE_MIN)
            if got is None or got[0] >= ROM:
                continue
            self.blocks.add((base, off // 64))
            mode = "multicolour" if io[0x1C] >> n & 1 else "hires"
            look = (mode, io[0x27 + n] & 15, io[0x25] & 15, io[0x26] & 15, io[0x21] & 15)
            self.sprites.setdefault(got, Counter())[look] += 1

    def beside(self) -> list[tuple[int, int, int, int]]:
        """The shapes moved to the blocks next to shown ones, outwards to the first other block."""
        out: set[tuple[int, int, int, int]] = set()
        done = set(self.blocks)
        for base, n in sorted(self.blocks):
            for step in (-1, 1):
                p = n + step
                while 0 <= p < 256 and (base, p) not in done and not self._rom(base, p * 64):
                    done.add((base, p))
                    a = base + p * 64
                    got = run_of(self.origin[a : a + 63], SPRITE_MIN)
                    if got is None or got[0] >= ROM or got[0] == a or got[1] or got[2] >= 63:
                        break
                    out.add(got)
                    p += step
        return sorted(out - set(self.sprites))

    def _chars(self, ram: bytearray, io: bytearray, colour: bytearray, base: int,
               band: Band) -> None:  # fmt: skip
        ecm, mcm = bool(io[0x11] & 0x40), bool(io[0x16] & 0x10)
        if ecm and mcm:
            return
        mode = "ecm" if ecm else "multicolour" if mcm else "hires"
        pal = tuple(io[0x21 + i] & 15 for i in range(4 if ecm else 3))
        screen = base + (io[0x18] >> 4) * 0x400
        glyphs = self._glyphs(base, (io[0x18] >> 1 & 7) * 0x800, 64 if ecm else 256)
        cs = self.charsets.setdefault(_segments(glyphs), len(self.charsets))
        codes: dict[int, Counter[int]] = {}
        for row in range(25):
            if not in_band(band, TOP + 8 * row + 4):
                continue
            for i in range(row * 40, row * 40 + 40):
                ink = colour[i] & 15
                codes.setdefault(ram[screen + i] & (63 if ecm else 255), Counter())[ink] += 1
                o = self.origin[screen + i]
                if 0 <= o < ROM:
                    key = (o - i, cs, mode, pal)
                    self.screens.setdefault(key, {}).setdefault(i, Counter())[ink] += 1
        for code, inks in codes.items():
            g = glyphs[code]
            if not 0 <= g < ROM:
                continue
            seen = self.glyphs.setdefault(g, Counter())
            for ink, n in inks.items():
                how = "hires" if mode == "multicolour" and not ink & 8 else mode
                seen[(how, ink & 7 if mode == "multicolour" else ink, pal, g - 8 * code)] += n

    def _glyphs(self, base: int, cb: int, count: int) -> list[int]:
        """Per character code the origin of its glyph, COMPUTED where its bytes are no run."""
        if self._rom(base, cb):
            return [ROM + cb - 0x1000 + 8 * c for c in range(count)]
        org = self.origin
        out = []
        for a in range(base + cb, base + cb + 8 * count, 8):
            o = org[a]
            out.append(o if o >= 0 and org[a : a + 8] == list(range(o, o + 8)) else COMPUTED)
        return out

    # ---- the result -----------------------------------------------------------------------------

    def result(self) -> dict[str, Any]:
        """The display as the profile keeps it: addresses as numbers, readings most seen first."""
        kept = [(k, _runs(cells)) for k, cells in self.screens.items()]
        used = sorted({k[1] for k, runs in kept if runs})
        number = {cs: i for i, cs in enumerate(used)}
        by_id = {i: segs for segs, i in self.charsets.items()}
        screens = []
        for (base, cs, mode, pal), runs in sorted(kept, key=lambda t: t[0]):
            cells = self.screens[base, cs, mode, pal]
            for a, b in runs:
                inks = "".join(f"{_top(cells[i]) if i in cells else 0:X}" for i in range(a, b))
                n = max(sum(cells[i].values()) for i in range(a, b) if i in cells)
                screens.append([base + a, a, b - a, number[cs], mode, list(pal), inks, n])
        return {
            "sprites": [
                [*key, [[look[0], list(look[1:]), n] for look, n in _most(c)]]
                for key, c in sorted(self.sprites.items())
            ],
            "beside": [list(key) for key in self.beside()],
            "glyphs": [
                [g, [[how, ink, list(pal), base, n] for (how, ink, pal, base), n in _most(c)]]
                for g, c in sorted(self.glyphs.items())
            ],
            "charsets": [[list(s) for s in by_id[cs]] for cs in used],
            "screens": screens,
        }


def _most(c: Counter[tuple[Any, ...]]) -> list[tuple[tuple[Any, ...], int]]:
    return sorted(c.items(), key=lambda t: (-t[1], t[0]))[:TOPS]


def _top(c: Counter[int]) -> int:
    return max(c.items(), key=lambda t: (t[1], -t[0]))[0]


def _runs(cells: dict[int, Any], gap: int = 3) -> list[tuple[int, int]]:
    """The stretches of cells of one origin: gaps of at most `gap` cells joined, `CELL_MIN` long."""
    out: list[list[int]] = []
    for i in sorted(cells):
        if out and i - out[-1][1] <= gap:
            out[-1][1] = i + 1
            out[-1][2] += 1
        else:
            out.append([i, i + 1, 1])
    return [(a, b) for a, b, n in out if n >= CELL_MIN]


def _segments(glyphs: list[int]) -> tuple[Any, ...]:
    """The charset as (first code, count, "image" | "rom" | "computed", address or ROM offset)."""
    out: list[list[Any]] = []
    for code, g in enumerate(glyphs):
        src = "computed" if g < 0 else "rom" if g >= ROM else "image"
        at = None if g < 0 else g - ROM if g >= ROM else g
        if out:
            c0, n, s, a = out[-1]
            if s == src and c0 + n == code and (at is None or at == a + 8 * n):
                out[-1][1] += 1
                continue
        out.append([code, 1, src, at])
    return tuple(tuple(s) for s in out)

"""The picture of a frame, line by line, from the VIC's state on each line:
modes, character sets, scrolling, colours, sprites and borders as they were set there, so a
split screen and a sprite used twice are drawn as the screen shows them.

The rules are the chip's: a character row is fetched on a bad line (`$D011` bits 0-2 against the
line), the border opens and closes at the lines `$D011` bit 3 gives, a sprite starts on the line
its Y names. Memory is the frame's end (a character redrawn while the beam passed is drawn as it
was left). The picture is the window VICE's own pictures have: 384 by 272 from raster line 16, the
display at (32, 35).
"""

from __future__ import annotations

from collections.abc import Sequence

from rc64.render.png import Pixels
from rc64.start.beam import FIRST_BAD, LAST_BAD, LINES, Lit

WIDTH, HEIGHT, LEFT, TOP_LINE = 384, 272, 32, 16  # (the window of VICE's pictures)
Cell = tuple[bytes, bytes]  # eight pixels, and which of them are foreground


def memory(ram: bytes | bytearray, bank: int, chargen: bytes | None) -> bytes:
    """The 16 KB the VIC sees: RAM, with the character ROM in banks 0 and 2."""
    got = bytearray(ram[bank : bank + 0x4000])
    if chargen is not None and bank in (0x0000, 0x8000):
        got[0x1000:0x2000] = chargen[:0x1000]
    return bytes(got)


def _bits(g: int, ink: int, paper: int) -> Cell:
    on = [g >> (7 - i) & 1 for i in range(8)]
    return bytes(ink if b else paper for b in on), bytes(on)


def _pairs(g: int, inks: tuple[int, int, int, int]) -> Cell:
    two = [g >> (6 - 2 * i) & 3 for i in range(4)]
    return bytes(inks[t] for t in two for _ in (0, 1)), bytes(t >> 1 for t in two for _ in (0, 1))


def cell(regs: bytes, code: int, colour: int, g: int) -> Cell:
    """Eight pixels of the display: `g` the bitmap or glyph byte."""
    ecm, bmm, mcm = regs[0x11] & 0x40, regs[0x11] & 0x20, regs[0x16] & 0x10
    if ecm and (bmm or mcm):
        return bytes(8), _bits(g, 0, 0)[1]
    b0, b1, b2 = (regs[0x21 + i] & 15 for i in range(3))
    if bmm:
        if mcm:
            return _pairs(g, (b0, code >> 4, code & 15, colour))
        return _bits(g, code >> 4, code & 15)
    if mcm and colour & 8:
        return _pairs(g, (b0, b1, b2, colour & 7))
    paper = regs[0x21 + (code >> 6)] & 15 if ecm else b0
    return _bits(g, colour, paper)


def _sprite_line(lit: Lit, mem: bytes, rows: list[int], want: int) -> dict[int, tuple[int, bool]]:
    """Display column -> (colour, behind) of the sprites on this line, the front one's."""
    regs, out = lit.regs, {}
    for n in range(8):
        if not want >> n & 1:
            continue
        x = regs[2 * n] | (regs[0x10] >> n & 1) << 8
        body = mem[lit.pointers[n] * 64 + rows[n] * 3 :][:3]
        v = int.from_bytes(body.ljust(3, b"\0"), "big")
        ink, wide = regs[0x27 + n] & 15, 1 + (regs[0x1D] >> n & 1)
        multi, behind = regs[0x1C] >> n & 1, bool(regs[0x1B] >> n & 1)
        inks = (None, regs[0x25] & 15, ink, regs[0x26] & 15)
        x0 = x - 24 if x < 0x1E0 else x - 24 - 0x1F8  # (the chip's X counts to $1F7)
        for col in range(24):
            c = (
                inks[v >> (22 - 2 * (col // 2)) & 3]
                if multi
                else (ink if v >> (23 - col) & 1 else None)
            )
            if c is None:
                continue
            for px in range(x0 + col * wide, x0 + col * wide + wide):
                if 0 <= px < 320 and px not in out:
                    out[px] = (c, behind)
    return out


def draw(
    shown: Sequence[Lit], ram: bytes | bytearray, colours: bytes | bytearray, chargen: bytes | None
) -> Pixels:
    mems: dict[int, bytes] = {}
    cells: dict[tuple[bytes, int, int, int], Cell] = {}
    pix: Pixels = []
    on = den = False
    border = True
    base, rc = 0, 7
    codes, inks = bytes(40), bytes(40)
    rows, twice, live = [0] * 8, [0] * 8, 0
    for ln in range(LINES):
        lit = shown[ln]
        regs = lit.regs
        d011, d016, d018 = regs[0x11], regs[0x16], regs[0x18]
        if lit.bank not in mems:
            mems[lit.bank] = memory(ram, lit.bank, chargen)
        mem = mems[lit.bank]
        if ln == FIRST_BAD:
            den, base = bool(d011 & 0x10), 0
        if den and FIRST_BAD <= ln <= LAST_BAD and ln & 7 == d011 & 7:
            on, rc = True, 0
            at = (d018 >> 4) * 0x400 + base
            codes, inks = mem[at : at + 40].ljust(40, b"\0"), bytes(colours[base : base + 40])
            inks = inks.ljust(40, b"\0")
        top, bottom = (51, 251) if d011 & 8 else (55, 247)
        if ln == bottom:
            border = True
        elif ln == top and d011 & 0x10:
            border = False
        y = ln - TOP_LINE
        if 0 <= y < HEIGHT:
            row = bytearray([regs[0x20] & 15]) * WIDTH
            if not border:
                line, front = _display(regs, mem, cells, on, codes, inks, base, rc)
                if live:
                    for px, (c, behind) in _sprite_line(lit, mem, rows, live).items():
                        if not (behind and front[px]):
                            line[px] = c
                lo, hi = (0, 320) if d016 & 8 else (7, 311)
                row[LEFT + lo : LEFT + hi] = line[lo:hi]
            pix.append(row)
        for n in range(8):
            if live >> n & 1:
                if regs[0x17] >> n & 1 and not twice[n]:
                    twice[n] = 1
                    continue
                twice[n] = 0
                rows[n] += 1
                if rows[n] == 21:
                    live &= ~(1 << n)
            if regs[0x15] >> n & 1 and not live >> n & 1 and ln & 0xFF == regs[2 * n + 1]:
                live |= 1 << n
                rows[n] = twice[n] = 0
        if on:
            if rc == 7:
                on, base = False, base + 40
            else:
                rc += 1
    return pix


def _display(
    regs: bytes, mem: bytes, cells: dict[tuple[bytes, int, int, int], Cell], on: bool,
    codes: bytes, inks: bytes, base: int, rc: int,
) -> tuple[bytearray, bytearray]:  # fmt: skip
    """The 320 pixels of a display line and which are foreground."""
    d011, d016, d018 = regs[0x11], regs[0x16], regs[0x18]
    xs = d016 & 7
    line, front = bytearray([regs[0x21] & 15]) * xs, bytearray(xs)
    key = bytes([d011 & 0x60, d016 & 0x10]) + regs[0x21:0x25]
    if not on:
        g = mem[0x39FF if d011 & 0x40 else 0x3FFF]
        got = cell(regs, 0, 0, g)
        return line + got[0] * 40, front + got[1] * 40
    bmm, ecm = d011 & 0x20, d011 & 0x40
    at = ((d018 & 8) * 0x400 + base * 8 if bmm else (d018 >> 1 & 7) * 0x800) + rc
    for c in range(40):
        code, ink = codes[c], inks[c] & 15
        g = mem[(at + 8 * c if bmm else at + 8 * (code & 63 if ecm else code)) & 0x3FFF]
        k = (key, code if bmm or ecm else 0, ink, g)
        if k not in cells:
            cells[k] = cell(regs, code, ink, g)
        pixels, over = cells[k]
        line += pixels
        front += over
    return line[:320], front[:320]

"""The screen at a step's stop, rendered from the machine.

384 by 272 pixels: the 320 by 200 display with a 32-pixel border left and right and 36 above
and below, in the border colour (`$D020`). The VIC bank is CIA 2's port A (what it drives,
inputs high); screen, character set and bitmap from `$D018`; the character ROM at bank
offsets `$1000-$1FFF` in banks 0 and 2. Text (hires, multicolour, extended colour) and bitmaps
(hires, multicolour) are drawn by the preview renderers (`rc64.render.previews`); `$D011` bit 4
clear blanks the display and an invalid mode is black. The eight sprites are drawn over it
from `$D015`, their pointers at screen + `$3F8`, `$D010`, expansion, multicolour and priority
(a `$D01B` sprite is behind the display's non-background pixels), sprite 0 in front, clipped to
the display window as the border covers them. A sprite at X, Y has its top left pixel at
X + 8, Y - 14 in the picture. No raster effects: one picture of the registers as they are.
"""

from __future__ import annotations

from typing import Any, Protocol

from rc64.load import roms
from rc64.render import png, previews
from rc64.render.png import Pixels

WIDTH, HEIGHT = 384, 272
LEFT, TOP = 32, 36  # where the display starts
SPRITE_DX, SPRITE_DY = LEFT - 24, TOP - 50  # sprite X, Y to picture pixels


class Machine(Protocol):
    """What the picture reads: a probe machine (`rc64.probe.machine.Machine`) or any other
    that has the 64 KB of RAM, the VIC's registers, colour RAM and CIA 2's registers (the
    profile runs' timed machine, `rc64.trace.profile`)."""

    @property
    def ram(self) -> bytearray: ...
    @property
    def vic(self) -> bytes | bytearray: ...
    @property
    def colour(self) -> bytes | bytearray: ...
    @property
    def cia2(self) -> bytes | bytearray: ...


def bank(m: Machine) -> int:
    lines = (m.cia2[0] | ~m.cia2[2]) & 3
    return (3 - lines) * 0x4000


class _Vic:
    """What the VIC reads in its bank: RAM, and the character ROM in banks 0 and 2."""

    def __init__(self, m: Machine, chargen: bytes | None) -> None:
        self.m, self.base, self.chargen = m, bank(m), chargen
        self.rom_missing = False

    def read(self, off: int, n: int) -> bytes | None:
        out = bytearray()
        for i in range(n):
            o = (off + i) & 0x3FFF
            if self.base in (0x0000, 0x8000) and 0x1000 <= o < 0x2000:
                if self.chargen is None:
                    self.rom_missing = True
                    return None
                out.append(self.chargen[o - 0x1000])
            else:
                out.append(self.m.ram[self.base + o])
        return bytes(out)


def _colours(vic: bytes | bytearray) -> dict[str, Any]:
    names = ("background", "multicolour1", "multicolour2", "background3")
    return {n: {"value": vic[0x21 + i] & 15} for i, n in enumerate(names)}


def display(m: Machine, v: _Vic, notes: list[str]) -> Pixels:
    """The 320 by 200 display."""
    vic = m.vic
    d011, d016, d018 = vic[0x11], vic[0x16], vic[0x18]
    if not d011 & 0x10:
        notes.append("display blanked ($D011 bit 4 clear)")
        return png.canvas(320, 200, vic[0x20] & 15)
    ecm, bmm, mcm = bool(d011 & 0x40), bool(d011 & 0x20), bool(d016 & 0x10)
    if ecm and (bmm or mcm):
        notes.append("invalid mode (extended colour with bitmap or multicolour): black")
        return png.canvas(320, 200, 0)
    screen = v.read((d018 >> 4) * 0x400, 1000) or bytes(1000)
    colour = bytes(c & 15 for c in m.colour[:1000])
    params: dict[str, Any] = {"stride": 40, "colours": _colours(vic)}
    if bmm:
        params["mode"] = "multicolour" if mcm else "hires"
        data = v.read((d018 & 8) * 0x400, 8000) or bytes(8000)
        return previews.bitmap(data, params, screen, colour)
    params["mode"] = "ecm" if ecm else "multicolour" if mcm else "hires"
    chars = v.read((d018 >> 1 & 7) * 0x800, 0x800)
    if chars is None:
        notes.append("charset: rom missing (cells drawn as blocks)")
    return previews.screen(screen, params, chars, colour)


def _sprites(m: Machine, v: _Vic, pix: Pixels, front: list[bytearray]) -> None:
    vic = m.vic
    screen = (vic[0x18] >> 4) * 0x400
    ptrs = v.read(screen + 0x3F8, 8) or bytes(8)
    for n in range(7, -1, -1):
        if not vic[0x15] >> n & 1:
            continue
        data = v.read(ptrs[n] * 64, 63) or bytes(63)
        x = vic[2 * n] | (vic[0x10] >> n & 1) << 8
        y = vic[2 * n + 1]
        ink, mc0, mc1 = vic[0x27 + n] & 15, vic[0x25] & 15, vic[0x26] & 15
        multi = vic[0x1C] >> n & 1
        xs, ys = 1 + (vic[0x1D] >> n & 1), 1 + (vic[0x17] >> n & 1)
        behind = vic[0x1B] >> n & 1
        for line in range(21):
            for col in range(24):
                byte = data[line * 3 + col // 8]
                if multi:
                    bits = byte >> (6 - 2 * (col % 8 // 2)) & 3
                    c = (None, mc0, ink, mc1)[bits]
                else:
                    c = ink if byte >> (7 - col % 8) & 1 else None
                if c is None:
                    continue
                for dy in range(ys):
                    py = y + SPRITE_DY + line * ys + dy
                    if not TOP <= py < TOP + 200:
                        continue
                    for dx in range(xs):
                        px = x + SPRITE_DX + col * xs + dx
                        if not LEFT <= px < LEFT + 320:
                            continue
                        if behind and front[py - TOP][px - LEFT]:
                            continue
                        pix[py][px] = c


def render(m: Machine, chargen: bytes | None) -> tuple[Pixels, list[str]]:
    """The picture's rows of palette indexes and notes on what could not be drawn."""
    notes: list[str] = []
    v = _Vic(m, chargen)
    shown = display(m, v, notes)
    bg = m.vic[0x21] & 15
    front = [bytearray(1 if p != bg else 0 for p in row) for row in shown]
    pix = png.canvas(WIDTH, HEIGHT, m.vic[0x20] & 15)
    for y, row in enumerate(shown):
        pix[TOP + y][LEFT : LEFT + 320] = row
    _sprites(m, v, pix, front)
    return pix, notes


def render_png(m: Machine) -> tuple[bytes, list[str]]:
    """The PNG at the stop, with the installed character ROM."""
    pix, notes = render(m, roms.locate().images.get("chargen"))
    return png.encode(pix), notes

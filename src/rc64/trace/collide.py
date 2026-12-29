"""Sprite-to-sprite collisions for the timed machine (`$D01E`), from the VIC's registers and the
sprite data it reads.

A pair of enabled sprites collides when a non-transparent pixel of each falls on the same
screen pixel: hires pixels that are set, multicolour pixel pairs that are not `00`, each
doubled by `$D01D` across and `$D017` down; position from `$D000-$D010`, data from the
pointers at screen + `$3F8` in the VIC bank (`rc64.probe.picture`: CIA 2's port A, the
character ROM at `$1000-$1FFF` in banks 0 and 2). As on the chip, the border does not hide a
collision. No raster: the sprites collide where the registers put them when asked
(`Recorder`'s latch asks once a frame). Sprite-to-background collisions (`$D01F`) are not
modelled.
"""

from __future__ import annotations

from collections.abc import Callable

Reader = Callable[[int, int], bytes | None]


def _rows(vic: bytes, n: int, data: bytes) -> dict[int, int]:
    """Sprite `n`'s set pixels: screen row -> mask (bit i = screen X i)."""
    multi = vic[0x1C] >> n & 1
    xs, ys = 1 + (vic[0x1D] >> n & 1), 1 + (vic[0x17] >> n & 1)
    x = vic[2 * n] | (vic[0x10] >> n & 1) << 8
    y = vic[2 * n + 1]
    wide = (1 << xs) - 1
    out: dict[int, int] = {}
    for line in range(21):
        bits = int.from_bytes(data[line * 3 : line * 3 + 3], "big")
        if not bits:
            continue
        if multi:  # a pair that is not 00 shows both its pixels
            for k in range(12):
                if bits >> (22 - 2 * k) & 3:
                    bits |= 3 << (22 - 2 * k)
        mask = 0
        for col in range(24):
            if bits >> (23 - col) & 1:
                mask |= wide << (col * xs)
        for dy in range(ys):
            out[y + line * ys + dy] = mask << x
    return out


def bank_reader(ram: bytes | bytearray, pra: int, ddra: int, chargen: bytes | None) -> Reader:
    """What the VIC reads in its bank (CIA 2's port A: what it drives, inputs high), with the
    character ROM at offsets `$1000-$1FFF` in banks 0 and 2 (None when that image is missing)."""
    base = (3 - ((pra | ~ddra) & 3)) * 0x4000

    def read(off: int, n: int) -> bytes | None:
        out = bytearray()
        for i in range(n):
            o = (off + i) & 0x3FFF
            if base in (0x0000, 0x8000) and 0x1000 <= o < 0x2000:
                if chargen is None:
                    return None
                out.append(chargen[o - 0x1000])
            else:
                out.append(ram[base + o])
        return bytes(out)

    return read


def sprite_sprite(vic: bytes, read: Reader) -> int:
    """The `$D01E` bits of the enabled sprites that overlap another (`read(offset, n)`: the
    bytes the VIC reads at a bank offset, None when it cannot)."""
    on = [n for n in range(8) if vic[0x15] >> n & 1]
    if len(on) < 2:
        return 0
    screen = (vic[0x18] >> 4) * 0x400
    ptrs = read(screen + 0x3F8, 8) or bytes(8)
    shapes = {n: _rows(vic, n, read(ptrs[n] * 64, 63) or bytes(63)) for n in on}
    hit = 0
    for i, a in enumerate(on):
        for b in on[i + 1 :]:
            ra, rb = shapes[a], shapes[b]
            if any(ra[r] & rb[r] for r in ra.keys() & rb.keys()):
                hit |= 1 << a | 1 << b
    return hit

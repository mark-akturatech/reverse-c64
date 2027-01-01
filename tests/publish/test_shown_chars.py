"""The character sets of a release as the running program shows them."""

from __future__ import annotations

from collections import Counter

from rc64.publish import shown_chars
from rc64.render import png

SHAPES = {n: bytes([n + 1, 0, 0, 0, 0, 0, 0, 0x80]) for n in range(10)}


def _shown(d016: int, ink: int) -> shown_chars.Shown:
    ram, io, colour = bytearray(0x10000), bytearray(0x1000), bytearray([ink]) * 1000
    io[0x11], io[0x16], io[0x18] = 0x1B, d016, 0x1C  # screen $0400, characters $3000
    io[0xD00], io[0xD02], io[0x21], io[0x22], io[0x23] = 3, 3, 6, 5, 9
    for n, s in SHAPES.items():
        ram[0x3000 + 8 * n : 0x3008 + 8 * n] = s
    ram[0x400 : 0x400 + 1000] = bytes(i % 10 for i in range(1000))
    d = shown_chars.Shown()
    for _ in range(shown_chars.SEEN):
        d._chars(ram, io, colour, 0, None)
    return d


def test_a_character_is_drawn_as_the_screen_showed_it() -> None:
    (hires,) = shown_chars.settled(_shown(0x08, 1).looks)
    assert hires.base == 0x3000 and hires.shapes == SHAPES
    assert hires.chars[0][:8] == bytes([6, 6, 6, 6, 6, 6, 6, 1])
    (multi,) = shown_chars.settled(_shown(0x18, 10).looks)  # ink bit 3: color 2 as pair 11
    assert multi.chars[2][:8] == bytes([6, 6, 6, 6, 6, 6, 2, 2])
    assert multi.chars[0][56:] == bytes([9, 9, 6, 6, 6, 6, 6, 6])
    _w, _h, px = png.read(shown_chars.draw(hires))
    assert px[2][16] == 1 and px[2][2] == 6
    assert px[2][2 * (31 * 9 + 1)] == shown_chars.FRAME  # code 31 was never on the screen


def test_sets_that_are_no_picture_of_their_own() -> None:
    looks = _shown(0x08, 1).looks
    assert not shown_chars.settled(looks, b"".join(SHAPES.values()))  # the machine's own font
    once = {b: {c: Counter({k: 1 for k in seen}) for c, seen in codes.items()}
            for b, codes in looks.items()}  # fmt: skip
    assert not shown_chars.settled(once)  # a leftover of a screen being drawn
    (s,) = shown_chars.settled(looks)
    assert shown_chars.stored(s, [b"".join(SHAPES.values())])
    assert not shown_chars.stored(s, [SHAPES[0] + SHAPES[1]])


def test_a_character_no_run_showed_is_drawn_like_its_neighbor() -> None:
    ram = bytearray(0x1000)
    ram[0x800 + 8 * 5 : 0x800 + 8 * 7] = bytes([0x18]) * 16  # codes 5 and 6 of a table
    ram[0x800 + 8 * 9 : 0x800 + 8 * 10] = bytes([0x3C]) * 8  # code 9: not in it
    look = (bytes([0x18]) * 8, "hires", (0, 7))
    s = shown_chars.Set(0x800, {5: shown_chars.pixels(look)}, {5: look[0]})
    shown_chars.beside(s, bytes(ram), [(0x800, 0x840)], {5: Counter({look: 9})})
    assert set(s.chars) == {5, 6} and s.chars[6] == s.chars[5]

"""The sprites of a release as the running program holds them."""

from __future__ import annotations

from rc64.publish import shown_chars, shown_sprites
from rc64.render import png
from rc64.trace import display

STORED = 0x9000  # where the file keeps the shapes
SHAPES = [bytes([0x81 + n] * 60 + [0] * 3) for n in range(4)]


def _run(homes: list[tuple[int, int]]) -> shown_sprites.Shown:
    """Blocks 128 to 130 are copies of stored shapes, 131 only bytes of the file; 129 is shown."""
    ram, io = bytearray(0x10000), bytearray(0x1000)
    d = shown_sprites.Shown()
    d.homes = homes
    for n, s in enumerate(SHAPES):
        ram[0x2000 + 64 * n : 0x2000 + 64 * n + 63] = s
        if n < 3:
            for i in range(63):
                d.origin[0x2000 + 64 * n + i] = STORED + 64 * n + i
    io[0x11], io[0x18], io[0x15], io[0x01], io[0x27] = 0x1B, 0x14, 1, 100, 0
    io[0xD00], io[0xD02], io[0x21] = 3, 3, 0
    ram[0x400 + 0x3F8] = 129
    for _ in range(shown_chars.SEEN):
        d._sprites(ram, io, 0, None)
    d.finish(ram)
    return d


def test_the_shapes_beside_a_shown_one_are_drawn_too() -> None:
    got = shown_sprites.pick([_run([])])
    assert [(s.place, s.seen) for s in got] == [
        ((0, 128), False),
        ((0, 129), True),
        ((0, 130), False),
    ]
    assert {s.mode for s in got} == {("hires", (shown_sprites.CLEAR, 0))}
    with_file = shown_sprites.pick([_run([(0x20C0, 0x2100)])])
    assert [s.place[1] for s in with_file] == [128, 129, 130, 131]


def test_a_black_shape_on_a_black_screen_can_be_seen() -> None:
    _w, _h, px = png.read(shown_sprites.draw(shown_sprites.pick([_run([])])))
    assert px[2][2] == 0 and px[2][4] == shown_sprites.BACKS[0]


def test_a_flicker_is_no_sprite() -> None:
    d = _run([])
    for c in d.looks.values():
        for k in c:
            c[k] = 1
    assert not shown_sprites.pick([d])
    assert isinstance(d, display.Display)


def test_a_sprite_table_is_drawn_whole_and_nothing_else_with_it() -> None:
    """Character shapes copied to the block after the sprites are none; a shape apart is one."""
    ram = bytearray(0x10000)
    d = _run([])
    d.near.clear()
    d.homes, d.others = [(STORED, STORED + 128), (0xA000, 0xA040)], [(STORED + 128, STORED + 512)]
    for n, s in enumerate(SHAPES):
        ram[0x2000 + 64 * n : 0x2000 + 64 * n + 63] = s
    ram[0x3000] = 1  # (all but empty)
    d.origin[0x3000:0x303F] = range(0xA000, 0xA03F)
    d.origin[0x3040:0x307F] = range(0xA010, 0xA04F)  # (a copy that is no whole shape)
    ram[0x3080 + 62] = 7
    d.packed = {bytes(62) + b"\x07"}
    d.finish(ram)
    assert sorted(b for _base, b in d.near) == [128, 192, 194]


def test_a_table_apart_from_the_shown_sprites_is_drawn_too() -> None:
    """The bonus figures of later levels: in the VIC's memory, no run came to them."""
    ram = bytearray(0x10000)
    d = _run([])
    d.homes = [(0x2800, 0x2840)]
    ram[0x2800:0x283F] = SHAPES[2]
    d.finish(ram)
    assert d.near[0, 160] == SHAPES[2] and (0, 161) not in d.near

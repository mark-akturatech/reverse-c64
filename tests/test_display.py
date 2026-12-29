"""The display census of a profile run, on hand-built chip states."""

from __future__ import annotations

from typing import Any

from rc64.trace.display import ROM, Display, in_band, run_of


def _io(**regs: int) -> bytearray:
    io = bytearray(0x1000)
    io[0x11], io[0x18], io[0xD00], io[0xD02] = 0x1B, 0x18, 3, 3
    for k, v in regs.items():
        io[int(k[1:], 16)] = v
    return io


def test_a_copied_byte_keeps_its_place_in_the_image() -> None:
    d = Display()
    d.last[0x55] = (0x4000, 10)
    d.wrote(0x2000, 0x55, 12)
    d.wrote(0x2001, 0x55, 10_000)  # read long ago: the value was made, not moved
    assert d.origin[0x2000] == 0x4000 and d.origin[0x2001] == -1


def test_the_lines_a_raster_handler_rules() -> None:
    assert in_band(None, 100) and in_band((50, 150), 100) and not in_band((50, 150), 150)
    assert in_band((200, 50), 20) and not in_band((200, 50), 100)


def test_frames_of_three_two_and_one_byte_a_line() -> None:
    assert run_of([0x5000 + i for i in range(54)] + [-1] * 9, 12) == (0x5000, 0, 54, 3)
    two = [0x900 + i // 3 * 2 + i % 3 if i % 3 < 2 and i < 48 else -1 for i in range(63)]
    got = run_of(two, 12)
    assert got is not None and (got[0], got[3]) == (0x900, 2)
    assert run_of([-1] * 63, 12) is None


def test_a_split_screen_gives_each_part_its_own_mode() -> None:
    d = Display()
    ram, colour = bytearray(0x10000), bytearray([9] * 1000)
    top, rest = _io(r16=0x18, r21=1), _io(r16=0x08, r21=2)
    d.sample(ram, top, colour, (0, 131), True)
    d.sample(ram, rest, colour, (131, 0), True)
    screens: list[list[Any]] = d.result()["screens"]
    assert {(s[1], s[2], s[4], s[5][0]) for s in screens} == {
        (0, 400, "multicolour", 1),
        (400, 600, "hires", 2),
    }


def test_a_charset_put_together_from_the_file_and_the_rom() -> None:
    d = Display()
    for i in range(64 * 8):
        d.origin[0x2000 + i] = 0x6000 + i
    for i in range(192 * 8):
        d.origin[0x2200 + i] = ROM + 64 * 8 + i
    d.sample(bytearray(0x10000), _io(), bytearray(1000), None, True)
    assert d.result()["charsets"] == [[[0, 64, "image", 0x6000], [64, 192, "rom", 512]]]


def test_shapes_unpacked_beside_a_shown_one() -> None:
    d = Display()
    for n in range(3):  # three shapes of 30 bytes moved to the blocks $80 to $82
        for i in range(30):
            d.origin[0x2000 + 64 * n + i] = 0x6000 + 33 * n + i
        d.origin[0x2000 + 64 * n + 30 : 0x2040 + 64 * n] = [-1] * 34
    ram = bytearray(0x10000)
    ram[0x07F8] = 0x80
    d.sample(ram, _io(r15=1, r1=100), bytearray(1000), None, False)
    out = d.result()
    assert [s[:4] for s in out["sprites"]] == [[0x6000, 0, 30, 3]]
    assert out["beside"] == [[0x6021, 0, 30, 3], [0x6042, 0, 30, 3]]

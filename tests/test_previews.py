"""The preview generators on tiny hand-built images."""

from __future__ import annotations

from typing import Any

from rc64.render import previews


def _p(**kw: Any) -> dict[str, Any]:
    colours = {k: {"value": v, "assumed": False} for k, v in kw.pop("colours", {}).items()}
    return {"colours": colours, **kw}


def test_hires_sprite_of_stride_54_has_18_lines() -> None:
    data = bytes([0x80, 0, 0x01]) + bytes(51)
    pix = previews.sprites(data, _p(stride=54, count=1, mode="hires", colours={"sprite": 7}))
    assert (len(pix[0]), len(pix)) == (24, 18)
    assert pix[0][0] == 7 and pix[0][23] == 7 and pix[0][1] == 0 and pix[1][0] == 0


def test_multicolour_sprites_are_two_wide_and_sheeted() -> None:
    frame = bytes([0b01101100, 0, 0]) + bytes(61)
    p = _p(
        stride=64,
        count=9,
        mode="multicolour",
        colours={"background": 6, "sprite": 1, "multicolour0": 2, "multicolour1": 3},
    )
    pix = previews.sprites(frame * 9, p)
    assert len(pix[0]) == 8 * 24 + 7 and len(pix) == 2 * 21 + 1
    assert list(pix[0][:8]) == [2, 2, 1, 1, 3, 3, 6, 6]
    assert pix[0][24] == previews.FRAME and pix[21][0] == previews.FRAME
    assert pix[22][0] == 2 and pix[22][25] == previews.FRAME  # the ninth frame, then no frame


def test_charset_sheet_hires_and_multicolour() -> None:
    data = bytes([0xFF] + [0] * 7) * 33
    pix = previews.charset(data, _p(mode="hires", colours={"background": 0, "foreground": 5}))
    assert (len(pix[0]), len(pix)) == (256, 16) and pix[0][0] == 5 and pix[1][0] == 0
    assert pix[8][0] == 5 and pix[8][8] == previews.FRAME
    mc = _p(mode="multicolour", colours={"foreground": 5, "multicolour1": 2, "multicolour2": 3})
    assert previews.charset(bytes([0b00011011] + [0] * 7), mc)[0] == bytearray(
        [0, 0, 2, 2, 3, 3, 5, 5]
    )


def test_screen_through_its_charset_and_colours() -> None:
    chars = bytes(8) + bytes([0x80] * 8)
    pix = previews.screen(
        bytes([1, 0, 1]),
        _p(stride=2, mode="hires", colours={"background": 6}),
        chars,
        bytes([3, 4, 5]),
    )
    assert (len(pix[0]), len(pix)) == (16, 16)
    assert pix[0][0] == 3 and pix[0][1] == 6 and pix[0][8] == 6 and pix[8][0] == 5
    blocks = previews.screen(bytes([0x12, 0x07]), _p(stride=2, role="colour"), None, None)
    assert blocks[0][0] == 2 and blocks[7][15] == 7


def test_bitmaps_take_cell_colours_from_their_companions() -> None:
    data = bytes([0xF0] + [0] * 7) + bytes(8)
    hires = previews.bitmap(data, _p(mode="hires"), bytes([0x1E, 0]), None)
    assert list(hires[0][:8]) == [1, 1, 1, 1, 14, 14, 14, 14] and len(hires[0]) == 320
    plain = previews.bitmap(data, _p(mode="hires", colours={"background": 0}), None, None)
    assert list(plain[0][:8]) == [1, 1, 1, 1, 0, 0, 0, 0]
    multi = previews.bitmap(
        bytes([0b00011011] + [0] * 7),
        _p(mode="multicolour", colours={"background": 9}),
        bytes([0x12]),
        bytes([0x05]),
    )
    assert list(multi[0][:8]) == [9, 9, 1, 1, 2, 2, 5, 5]

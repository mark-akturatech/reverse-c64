"""Pictures made of several characters, drawn whole in the source (`rc64.values.pictures`), and the
files pictures get (`rc64.render.graphics`)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from rc64.render import datafiles, graphics, shapes
from rc64.values import pictures, strips

LEFT = [0b11000000, 0b01000000, 0, 0, 0, 0, 0, 0b10000000]
RIGHT = [0b00000011, 0, 0, 0, 0, 0, 0, 0b00000001]
MEM = dict(enumerate([*LEFT, *RIGHT, *([0] * 48), *LEFT], 0x1000))


def _read(a: int) -> int:
    return MEM.get(a, 0)


def _picture(**more: Any) -> dict[str, Any]:
    return {"at": "$1000", "what": "a thing", "back": 0, "rows": ["0 1", "0v 1v"], **more}


def test_a_picture_is_drawn_whole_with_its_turned_half() -> None:
    got = pictures.draw(_read, _picture(), True)
    assert len(got) == 16 and got == got[::-1]
    assert got[0] == "##" + " " * 12 + "##" and got[7] == "oo" + " " * 12 + "--"
    turned = pictures.draw(_read, _picture(rows=["0h ."]), True)
    assert turned[0] == " " * 6 + "##"
    assert pictures.draw(_read, _picture(rows=["0 $1008"]), False)[0] == "##" + " " * 12 + "##"


def test_a_picture_may_have_pixels_of_its_own() -> None:
    assert pictures.draw(_read, _picture(pixels="hires"), True)[1] == " #"
    assert pictures.draw(_read, _picture(pixels="multicolor"), False)[1] == "--"


def test_the_background_is_blank_whatever_its_value() -> None:
    assert pictures.line(0b01011011, True, 1) == "    oo##"
    assert pictures.line(0b00011011, True, 1) == "..  oo##"


def test_a_multicolor_pixel_is_two_columns_where_there_is_room() -> None:
    assert datafiles.picture([0b00011011], True) == "..--oo##"
    assert len(datafiles.picture([0] * 10, True)) == 40
    assert datafiles.picture([0b00011011], True, seen=False) == ".123"  # (a text asked about)


def _codes(kept: tuple[str, ...] = (), **more: Any) -> set[str]:
    answer = {"kept": [{"at": list(kept), "why": "letters"}], "pictures": [_picture(**more)]}
    tables = {0x1000: (0x1010, "data__a"), 0x1040: (0x1048, "data__b")}
    return {f.code for f in pictures.check(answer, tables)}


def test_what_a_picture_is_refused_for() -> None:
    assert _codes(("$1040",)) == set()
    assert _codes(rows=["0 1 $1040"]) == set()  # (a piece of the other table answers for it)
    assert _codes() == {"not_answered"}
    for more, code in (({"rows": ["0 2"]}, "wrong_value"), ({"rows": ["0 x"]}, "schema"),
                       ({"rows": ["0 1", "0"]}, "schema"), ({"rows": ["0"]}, "empty"),
                       ({"at": "$1008"}, "no_number"), ({"back": 4}, "value"),
                       ({"rows": [" ".join("0" * 13)]}, "wide")):  # fmt: skip
        assert code in _codes(("$1040",), **more), more


def test_where_a_piece_lies() -> None:
    assert pictures.place(2, 3, 1, 1) == "bottom middle"
    assert pictures.place(1, 2, 0, 1) == "right"
    assert pictures.place(2, 5, 0, 3) == "top, column 4"


def test_empty_characters_are_one_line() -> None:
    r = SimpleNamespace(img=SimpleNamespace(read=_read), strings={})
    assert shapes._empty(r, 0x1010, 0x1000, 0x1048, 0x1000) == 0x1040  # six of them
    assert shapes._empty(r, 0x1000, 0x1000, 0x1048, 0x1000) == 0x1000
    assert shapes._empty(r, 0x1011, 0x1000, 0x1048, 0x1000) == 0x1011  # (within a character)


def test_a_file_of_several_pictures_is_named_after_what_they_share() -> None:
    two = [SimpleNamespace(start=1, form=graphics.FORM), SimpleNamespace(start=2, form="sprites")]
    names = {1: "data__frog_sprite_list", 2: "data__lost_frog_sprite"}
    assert graphics._stem(two, names, "sprites") == "sprites_frog"
    assert graphics._stem(two[:1], names, "sprites") == "sprites_frog_sprite_list"
    assert graphics._stem(two[1:], names, "sprites") == "data__lost_frog_sprite"


def test_a_picture_in_rows_is_shown_the_right_way_round() -> None:
    kept = {0: 0xFF, 1: 0x0F, 2: 0x00, 3: 0x03}  # the foot first, right to left
    p = {"at": "$0000", "what": "a hill", "back": 0, "turned": "vh"}
    assert strips.draw(kept.__getitem__, 0, 4, 2, True, p) == ["      ##", "    " + "#" * 12]
    f = SimpleNamespace(semantics={"_program": {"values": {"strips": [p]}}})
    r = SimpleNamespace(f=f, img=SimpleNamespace(read=kept.__getitem__), strings={},
                        string_starts=[])  # fmt: skip
    assert strips.above(r, 0, 4, 2, True) == "vh"
    assert r.strings[0].split("\n")[0] == "// a hill:" and r.string_starts == [0]


def test_a_picture_in_rows_is_answered_for() -> None:
    table: dict[int, strips.Table] = {0x2000: (0x2004, "data__hill", 2, True)}
    ok = {"at": "$2000", "what": "a hill", "back": 0, "turned": None}
    assert strips.check({"kept": [], "strips": [ok]}, table) == []
    assert strips.check({"kept": [{"at": ["$2000"], "why": "edges"}], "strips": []}, table) == []
    codes = [f.code for f in strips.check({"kept": [], "strips": [{**ok, "at": "$3000"}]}, table)]
    assert codes == ["no_number", "not_answered"]

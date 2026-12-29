"""`split_text` on purpose-built programs (static-splitters group 4)."""

from __future__ import annotations

from conftest import needs_kickass
from programs import Ran, run
from rc64.analyze.split.common import row
from rc64.analyze.split.text import string_rows
from rc64.analyze.util import hx

pytestmark = needs_kickass


def ok(name: str) -> Ran:
    r = run(name)
    assert r.gate == "PASS", f"{name}: the rebuilt program is not byte-identical"
    assert r.res.converged, f"{name}: did not converge ({r.res.still_changing})"
    return r


def test_string_rows_keep_text_apart_from_codes() -> None:
    text = row(2, 1, "text", encoding="petscii_upper")
    assert string_rows(b"HI\x00", "petscii_upper", True) == [
        text,
        row(1, 1, "hex", comment="terminator"),
    ]
    assert string_rows(b"\x1cHI\x0dHI", "petscii_upper", False) == [
        row(1, 1, "hex", comment="red"),
        text,
        row(1, 1, "hex", comment="return"),
        text,
    ]
    # $A0 is no character `.text` writes: a hex byte between two text rows
    assert string_rows(b"\x08\x09\xa0\x08\x09", "screencode_upper", False) == [
        row(2, 1, "text", encoding="screencode_upper"),
        row(1, 1, "hex"),
        row(2, 1, "text", encoding="screencode_upper"),
    ]


def test_pointer_table_of_messages_printed_with_chrout() -> None:
    r = ok("text_table")
    starts = [r.sym(f"m{i}") for i in range(5)]
    pieces = r.of("piece.text")
    assert [p.data["start"] for p in pieces] == [hx(a) for a in starts]
    assert {p.data["basis"] for p in pieces} == {"pointer_entry"}
    assert {(p.data["kind"], p.authority) for p in pieces} == {("text", "derived")}
    (sp,) = r.of("split.text")
    assert sp.data["start"] == hx(starts[0]) and sp.authority == "derived"
    assert (sp.data["encoding"], sp.data["encoding_basis"]) == ("petscii_upper", "sink")
    assert (sp.data["strings"], sp.data["terminator"]) == (5, "$00")
    rows = sp.data["rows"]
    assert rows[:2] == [
        row(19, 1, "text", encoding="petscii_upper"),
        row(1, 1, "hex", comment="terminator"),
    ]
    assert row(1, 1, "hex", comment="red") in rows
    assert sum(1 for x in rows if x.get("comment") == "terminator") == 5
    assert all(x["encoding"] == "petscii_upper" for x in rows if x["format"] == "text")
    (g,) = sp.data["groups"]
    assert (g["start"], g["end"]) == (sp.data["start"], sp.data["end"])
    # each message is an object of its own, described by its rows
    for a, b in zip(starts, starts[1:], strict=False):
        o = r.obj(a)
        assert (o.data["start"], o.data["end"], o.data["kind"]) == (hx(a), hx(b), "text")
        assert o.data["bounds"]["start"]["basis"] == "split.text"
        lay = r.get(f"layout:{o.id}")
        assert lay is not None and lay.data["rows"][-1] == row(1, 1, "hex", comment="terminator")


def test_screen_strings_and_a_byte_with_no_character() -> None:
    r = ok("text_screen")
    title, status = r.sym("title"), r.sym("status")
    pieces = r.of("piece.text")
    assert [(p.data["start"], p.data["basis"]) for p in pieces] == [
        (hx(title), "accessor_base"),
        (hx(status), "accessor_base"),
    ]
    (sp,) = r.of("split.text")
    assert sp.data["kind"] == "screen_data" and sp.data["encoding"] == "screencode_upper"
    assert sp.data["terminator"] == "$FF"
    text5 = row(5, 1, "text", encoding="screencode_upper")
    assert sp.data["rows"] == [
        row(11, 1, "text", encoding="screencode_upper"),
        row(1, 1, "hex", comment="terminator"),
        text5,
        row(1, 1, "hex"),
        text5,
        row(1, 1, "hex", comment="terminator"),
    ]
    assert sp.data["groups"] == []  # two strings are not a string table


def test_inline_argument_string_is_a_guessed_piece() -> None:
    r = ok("inline_args")
    (p,) = r.of("piece.text")
    assert (p.data["kind"], p.data["basis"], p.authority) == (
        "inline_args",
        "accessor_base",
        "inferred",
    )
    (sp,) = r.of("split.text")
    assert sp.data["rows"] == [
        row(2, 1, "text", encoding="screencode_upper"),
        row(1, 1, "hex", comment="terminator"),
    ]
    assert sp.data["encoding_basis"] == "candidate"

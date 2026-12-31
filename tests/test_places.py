"""Places in a table by name, and packed pictures line by line (`rc64.values.places`, `packed`)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from conftest import needs_kickass
from programs import run
from rc64 import verify
from rc64.facts import Facts
from rc64.render.source import Renderer
from rc64.semantics import tables
from rc64.values import packed, places
from rc64.values.answer import whole
from rc64.values.packet import Desk

RECORD = {
    "at": "$2000", "what": "an entry of data__move_list",
    "size": {"name": "MOVE_SIZE", "value": 16}, "entries": ["", "SPRITE_BRUSH"],
    "fields": [{"at": 2, "name": "MOVE_CONTROL"}],
}  # fmt: skip


def _said(off: int, flat: bool = False, **known: int) -> str:
    names = {"MOVE_SIZE": 16, "SPRITE_BRUSH": 1, "MOVE_CONTROL": 2, **known}
    facts = SimpleNamespace(semantics={"_program": {"values": {"records": [RECORD]}}})
    r: Any = SimpleNamespace(flat=flat, packet=False, f=facts,
                             constants=SimpleNamespace(values=names))  # fmt: skip
    return places.offset(r, 0x2000, "data__move_list", off)


def test_a_distance_says_which_entry_and_which_field() -> None:
    assert _said(2) == "data__move_list+MOVE_CONTROL"
    assert _said(16) == "data__move_list+SPRITE_BRUSH*MOVE_SIZE"
    assert _said(18) == "data__move_list+SPRITE_BRUSH*MOVE_SIZE+MOVE_CONTROL"
    # an entry and a field nobody named keep their numbers; a name that means another number is none
    assert _said(35) == "data__move_list+2*MOVE_SIZE+3"
    assert _said(18, SPRITE_BRUSH=5) == "data__move_list+1*MOVE_SIZE+MOVE_CONTROL"
    assert _said(18, MOVE_SIZE=8) == "data__move_list+18" == _said(18, flat=True)


SHAPE = {"at": "$1000", "what": "a thing", "empty": 4, "bytes": 8, "wide": 3, "pixels": None}
MEM = {0x1000: 3, 0x1001: 0b11000000, 0x1002: 1, 0x1003: 0x80, 0x1004: 7}


def test_a_packed_picture_is_written_line_by_line() -> None:
    got = list(packed.rows(MEM.__getitem__, SHAPE))
    assert packed.end(SHAPE) == 0x1005 and [r[:2] for r in got] == [
        (0x1000, 0x1001), (0x1001, 0x1003), (0x1003, 0x1005)]  # fmt: skip
    assert got[0][2] == ".byte 3" and "a thing: 4 empty bytes" in got[0][3]
    assert got[1][2:] == (".byte %11000000, %00000001", "........##.............#")
    assert got[2][2:] == (".byte 128, 7", "")  # (no whole line: no part of the picture)


def test_the_bytes_behind_the_last_line_are_no_picture() -> None:
    last = list(packed.rows(lambda a: 0, {**SHAPE, "empty": 60, "bytes": 64}))[-1]
    assert last == (0x1004, 0x1005, ".byte 0", "")


def _refused(**more: Any) -> set[str]:
    o = SimpleNamespace(data={"class": "data", "start": "$1000", "end": "$1005"})
    d = SimpleNamespace(facts=SimpleNamespace(of=lambda _k: [o],
                                              image=SimpleNamespace(read=lambda a: MEM[a])),
                        places={})  # fmt: skip
    return {f.code for f in packed.check({"packed": [{**SHAPE, **more}]}, d, {})}


def test_what_a_packed_picture_is_refused_for() -> None:
    assert _refused() == set()
    assert _refused(empty=6) == {"wrong_value"}  # (the byte counts 3)
    assert _refused(bytes=64) == {"no_number"}  # (past the table's end)
    assert _refused(empty=9) == {"value"}


@needs_kickass
def test_places_in_a_table_are_asked_about_and_written_by_name() -> None:
    r = run("table_places", 0x1000)
    base = r.sym("moves")
    table = {"start": f"${base:04X}", "end": f"${base + 32:04X}", "label": "data__move_list",
             "header": "", "purpose": "", "kind": "table", "row": 16}  # fmt: skip
    prog = {"rewrite": {"contexts": {"program": {"tables": [table]}}}}
    f = Facts.load(r.ws, moves=True)
    f = tables.joined(f.with_semantics({f"d:${base:04X}": {"label": "data__move_list"},
                                        "_program": prog}))  # fmt: skip
    d = Desk.of(r.ws, f)
    assert set(d.offsets) == {base} and {2, 16, 18} <= set(d.offsets[base])
    rec = {**RECORD, "at": f"${base:04X}", "entries": [],
           "fields": [{"at": n, "name": f"MOVE_FIELD_{'ABCD'[n]}"} for n in range(4)]}  # fmt: skip
    nothing: dict[str, Any] = {k: [] for k in ("kept", "tables", "groups", "labels", "records")}
    found = places.check(nothing, d, set())
    assert "not_answered" in {x.code for x in found}
    assert not [x for x in places.check({**nothing, "records": [rec]}, d, set())
                if "labels" not in x.path]  # fmt: skip
    more = whole({"records": [rec], "labels": [
        {"at": f"${base + 16:04X}", "name": "data__second_move"}]})  # fmt: skip
    sem = {**f.semantics, "_program": {**prog, "values": more}}
    out = Renderer(f.with_semantics(sem)).render("t")
    src = "\n".join(ln for rows in out.files.values() for ln in rows)
    assert "+MOVE_FIELD_C" in src and ".const MOVE_SIZE = 16" in src
    assert "data__second_move:" in src
    flat = Renderer(f.with_semantics(sem)).render("t", flat=True)  # (no question to a model moves)
    text = "\n".join(ln for rows in flat.files.values() for ln in rows)
    assert "MOVE_FIELD" not in text and "second_move" not in text
    assert r.gate == verify.Status.PASS.name

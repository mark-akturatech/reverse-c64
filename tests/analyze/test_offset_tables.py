"""Offset-table extents (data-discovery delta of static-dispatch-passes): pointers summed from
table words, their extents under a loop of known length, authority, and entries that leave
loaded data."""

from __future__ import annotations

from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64.analyze.util import hx
from rc64.cli import main

pytestmark = needs_kickass


def _acc(name: str) -> tuple[Ran, dict[str, Any]]:
    r = run(name)
    assert r.gate == "PASS" and r.res.converged
    return r, {
        a.data["start"]: a for a in r.of("accessor") if a.data["size_evidence"] == "offset_table"
    }


def _table(r: Ran, sym: str) -> Any:
    (t,) = [
        a for a in r.of("accessor")
        if a.data["size_evidence"] == "word_table" and a.data["start"] == hx(r.sym(sym))
    ]  # fmt: skip
    return t


def test_sprite_frames_from_a_base_and_an_offset_table() -> None:
    r, got = _acc("off_sprite_frames")
    a, b = r.sym("icons_a"), r.sym("icons_b")
    # each base plus each frame offset: four 54-byte frames per icon set. The two sets sit end
    # to end on one 54-byte grid, so they are one extent with an entry per set
    # (table entries on one grid are groups, not objects)
    assert {k: v.data["end"] for k, v in got.items()} == {hx(a): hx(b + 216)}
    assert got[hx(a)].data["entries"] == [hx(a), hx(b)]
    bases, offs = _table(r, "bases"), _table(r, "offs")
    assert (bases.data["count"], offs.data["count"]) == (2, 4)
    assert bases.data["stride"] == offs.data["stride"] == 2
    assert bases.data["end"] == hx(r.sym("offs")) and offs.data["end"] == hx(a)
    for acc in got.values():
        d = acc.data
        assert (d["stride"], d["count"], d["length_basis"]) == (54, 8, "cell_values")
        assert d["tables"] == sorted([bases.id, offs.id]) and d["sites"] == [hx(r.sym("c1"))]
        assert acc.authority == "derived"
        o = r.get(f"d:{d['start']}")
        assert o is not None and o.authority == "derived" and o.supports == (acc.id,)
        assert (o.data["end"], o.data["stride"]) == (d["end"], 54)
    # the word tables are one object each, not a column of bytes
    for t in (bases, offs):
        o = r.get(f"d:{t.data['start']}")
        assert o is not None and o.data["end"] == t.data["end"] and o.data["kind"] == "word_table"
    assert not r.of("unknown.accessors")


def test_two_lengths_take_the_longest_and_are_inferred() -> None:
    r, got = _acc("off_two_lengths")
    data = r.sym("data")
    (acc,) = got.values()
    # offsets 0 and 54, lengths 54 and 255: 54 + 255 bytes from the start
    assert (acc.data["start"], acc.data["end"]) == (hx(data), hx(data + 54 + 255))
    assert acc.authority == "inferred" and acc.data["length_basis"] == "cell_values"
    assert (acc.data["stride"], acc.data["count"]) == (54, 2)
    assert _table(r, "offs").authority == "derived"


def test_an_entry_that_points_into_code_ends_an_unbounded_table() -> None:
    r, got = _acc("off_entry_in_code")
    d1, d2, tbl = r.sym("d1"), r.sym("d2"), r.sym("tbl")
    assert d2 == d1 + 16  # end to end: one extent of two 16-byte entries
    assert {k: v.data["end"] for k, v in got.items()} == {hx(d1): hx(d2 + 16)}
    assert got[hx(d1)].data["entries"] == [hx(d1), hx(d2)]
    assert all(a.authority == "inferred" for a in got.values())  # the index has no bound
    assert all(a.data["length_basis"] == "cpy_immediate" for a in got.values())
    t = _table(r, "tbl")
    assert (t.data["end"], t.data["count"], t.authority) == (hx(tbl + 4), 2, "inferred")
    (u,) = r.of("unknown.accessors")
    assert u.data["kind"] == "offset_entry" and hx(r.sym("start")) in u.data["where"]
    assert f"table {hx(tbl)} index 4" in u.data["why"]
    assert not [a for a in r.of("accessor") if a.data["start"] == hx(r.sym("start"))]


def test_unbounded_base_table_behind_a_cell_array() -> None:
    r, got = _acc("off_unbounded_base")
    a, b = r.sym("icons_a"), r.sym("icons_b")
    assert hx(a) in set(got) and hx(b) in got[hx(a)].data["entries"]
    assert all(x.authority == "inferred" for x in got.values())
    assert got[hx(a)].data["stride"] == 54
    t = _table(r, "bases")
    assert t.authority == "inferred" and t.data["count"] == 2  # ends before `offs`


@pytest.mark.parametrize("name", ["int_pattern_player", "shape_decruncher", "sm_voice_fetch"])
def test_other_pointers_keep_their_evidence(name: str) -> None:
    _r, got = _acc(name)
    assert not got


def test_status_counts_offset_table_bytes(capsys: pytest.CaptureFixture[str]) -> None:
    r, got = _acc("off_sprite_frames")
    assert main(["status", str(r.ws.root)]) == 0
    assert "offset tables: 1 extents, 432 bytes\n" in capsys.readouterr().out


def test_frames_on_a_grid_when_offsets_and_lengths_disagree() -> None:
    r, got = _acc("off_grid_frames")
    a, b = r.sym("icons_a"), r.sym("icons_b")
    # offsets 0, 54, 108, 162 and 8; lengths 54 and 200: the 54-byte frames are the extent
    (acc,) = got.values()
    d = acc.data
    assert (d["start"], d["end"]) == (hx(a), hx(b + 216))
    assert (d["stride"], d["count"], d["length_basis"]) == (54, 8, "grid")
    assert d["entries"] == [hx(a), hx(b)]
    assert acc.authority == "inferred"  # a reading of the evidence, not a proof

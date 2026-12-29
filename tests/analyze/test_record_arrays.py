"""Interleaved record arrays (run-hardening 5a.1): one array with fields, an object per field and
one for the later records; parallel tables are no array."""

from __future__ import annotations

from conftest import needs_kickass
from programs import run
from rc64.ai import arrays, data_groups, data_packet
from rc64.analyze.data.record_arrays import steps
from rc64.analyze.util import hx
from rc64.facts import Facts

pytestmark = needs_kickass


def test_single_bytes_a_stride_apart() -> None:
    assert steps([["$1000", "$1001"], ["$1007", "$1008"], ["$100E", "$100F"]]) == (0x1000, 7, 3)
    assert steps([["$1000", "$1001"], ["$1007", "$1008"], ["$100F", "$1010"]]) is None
    assert steps([["$1000", "$1003"]]) is None
    assert steps([["$1000", "$1001"], ["$1002", "$1003"]]) is None  # (a word table)


def test_voices_are_one_array_with_fields() -> None:
    r = run("voice_records")
    assert r.gate == "PASS"
    (a,) = r.data("record_array")
    at = {n: hx(r.sym(n)) for n in ("length", "position", "pitch", "after")}
    assert (a["base"], a["stride"], a["count"], a["whole"]) == (at["length"], 7, 3, True)
    assert [(f["at"], f["offset"]) for f in a["fields"]] == [
        (at["length"], 0), (at["position"], 3), (at["pitch"], 4)]  # fmt: skip
    # a field's object is its byte in the first record; the later records are one object
    for n in ("length", "position", "pitch"):
        o = r.obj(r.sym(n)).data
        assert o["start"] == at[n] and o["end"] == hx(r.sym(n) + 1)
    later = r.obj(r.sym("length") + 7).data
    assert (later["start"], later["end"]) == (hx(r.sym("length") + 7), hx(r.sym("length") + 21))


def test_packets_show_the_array_and_names_of_one_record_are_refused() -> None:
    r = run("voice_records")
    facts = Facts.load(r.ws)
    base = r.sym("length")
    gid = data_groups.group_of(facts, hx(base)).gid
    text = data_packet.build(r.ws, facts, gid)
    assert "## interleaved record arrays" in text and "3 records of 7 bytes" in text
    assert f"field +3 at {hx(base + 3)}" in text
    assert f"later records: {hx(base + 7)}-{hx(base + 20)}, one object" in text
    assert "interleaved" not in "\n".join(arrays.lines(facts, [(r.sym("first"), r.sym("second"))]))
    given = [("a", base, "data__voice_1_length"), ("b", base + 3, "idx__position"),
             ("c", base + 7, "data__voices_2_and_3")]  # fmt: skip
    assert [(f.code, f.path) for f in arrays.entry_names(facts, given)] == [
        ("entry_in_field_name", "a")]  # fmt: skip

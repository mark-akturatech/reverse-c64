"""The trace file model: schema, stable save and load, value sets, refusal by
format, merging runs."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from rc64.store import schema
from rc64.trace import tracefile as tf
from rc64.trace.tracefile import Handler, Patch, Phase, Trace, Transfer, Values

SHA = "ab" * 32


def _model(recorder: str = "machine") -> Trace:
    ph = Phase("title", 0)
    ph.starts = {0x0810, 0x0812, 0x0815}
    ph.exec = {0x0810, 0x0811, 0x0812, 0x0813, 0x0814, 0x0815}
    ph.read = {0xD012, 0x0900, 0x0901}
    ph.write = {0xD020, 0x0400, 0x0401, 0x0402}
    ph.values = {0x0810: {"a": Values([1, 2]), "x": Values(range(20)), "port": Values([0x37])}}
    ph.transfers = {0x0820: Transfer("rts", None, {0x0830, 0x0840})}
    h = Handler(0xC000, 0xFFFE, 0x0314, {"raster"}, Values([0x37]))
    ph.handlers = {h.key: h}
    ph.patches = {0x0813: Patch(Values([0x10, 0x20]), {0x0850})}
    ph.config = {(0xD018, 0x15): {0, 1, 2, 7}}
    play = Phase("play", 200)
    play.starts, play.exec = {0x0900}, {0x0900}
    return Trace(
        recorder,
        SHA,
        "game.prg",
        300,
        300,
        1_800_000,
        {"reason": "frames", "pc": "$0810", "frame": 300},
        {"format": 1, "source": "random:7", "events": [{"frame": 0, "joy2": ["fire"]}]},
        "2026-11-24T10:00:00+00:00",
        [ph, play],
    )


def test_a_saved_file_validates_against_the_schema(tmp_path: Path) -> None:
    p = tmp_path / f"r1{tf.SUFFIX}"
    tf.save(_model(), p)
    obj = json.loads(gzip.decompress(p.read_bytes()))
    schema.validate(obj, "trace")
    assert obj["evidence"] == "simulated" and obj["format"] == tf.FORMAT
    assert obj["phases"][0]["exec"] == [["$0810", "$0816"]]


def test_save_then_load_is_identity(tmp_path: Path) -> None:
    p = tmp_path / f"r1{tf.SUFFIX}"
    tr = _model("vice")
    tf.save(tr, p)
    back = tf.load(p)
    assert back == tr
    assert back.evidence == "observed"
    assert tf.run_name(p) == "r1"


def test_two_saves_of_one_model_are_byte_identical(tmp_path: Path) -> None:
    a, b = tmp_path / f"a{tf.SUFFIX}", tmp_path / f"b{tf.SUFFIX}"
    tf.save(_model(), a)
    tf.save(_model(), b)
    assert a.read_bytes() == b.read_bytes()


def test_the_ninth_value_turns_the_set_into_known_bits() -> None:
    v = Values(range(0x10, 0x18))
    assert v.to_json() == list(range(0x10, 0x18))
    v.add(0x18)
    assert v.vals is None
    assert v.to_json() == {"known": 0xF0, "bits": 0x10}  # $10-$18: bits 4-7 agree
    assert Values.from_json(v.to_json()) == v
    w = Values([0x80])
    w.merge(v)
    assert w.to_json() == {"known": 0x60, "bits": 0x00}


def test_another_format_number_is_refused_by_name(tmp_path: Path) -> None:
    obj = _model().to_json()
    obj["format"] = 2
    p = tmp_path / f"old{tf.SUFFIX}"
    p.write_bytes(gzip.compress(json.dumps(obj).encode()))
    with pytest.raises(tf.TraceError, match=r"old\.trace\.json\.gz: trace format 2"):
        tf.load(p)
    p.write_bytes(b"not gzip")
    with pytest.raises(tf.TraceError, match="not a trace file"):
        tf.load(p)


def test_merge_keeps_the_runs_behind_each_fact() -> None:
    a, b = _model(), _model("vice")
    b.phases[0].exec |= {0x0816}
    b.phases[0].transfers[0x0820].targets.add(0x0850)
    m = tf.merge([("a", a), ("b", b)])
    assert m.exec[0x0810] == {("a", "title"), ("b", "title")}
    assert m.exec[0x0816] == {("b", "title")}
    assert m.evidence(m.exec[0x0816]) == "observed"
    assert m.evidence({("a", "play")}) == "simulated"
    assert m.transfers[0x0820][0].targets == {0x0830, 0x0840, 0x0850}
    spans = list(tf.grouped(m.exec))
    assert spans[0][:2] == (0x0810, 0x0816) and spans[1][:2] == (0x0816, 0x0817)
    assert tf.runs_of(spans[0][2]) == {"runs": ["a", "b"], "phases": ["title"]}

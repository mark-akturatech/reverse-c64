"""The store: schemas, records and authority, atomic writes, the pass registry (tasks 2.1-2.4)."""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import DATA
from rc64 import pipeline
from rc64.analyze import passes
from rc64.analyze.base import Pass
from rc64.analyze.runner import RegistryError, check_registry
from rc64.store import schema
from rc64.store.records import Record, weakest
from rc64.store.workspace import Workspace


def _ws(tmp_path: Path) -> Workspace:
    ws = Workspace(tmp_path / "ws")
    ws.init(DATA / "verify" / "hello.prg", "prg", 0x0801, [])
    return ws


def test_each_schema_accepts_a_minimal_document() -> None:
    rec = {"id": "ins:$0801", "type": "ins", "authority": "derived", "data": {}}
    minimal = {
        "facts": {
            "meta": {"rc64": "0", "input_sha256": "0" * 64, "rounds": 1, "converged": True},
            "evidence": [rec],
            "claims": [],
            "objects": [],
            "lineage": [],
        },
        "semantics": {},
        "unknowns": {"unknowns": []},
        "directives": {"entries": ["$0801"]},
        "project": {
            "input": "input/x.prg",
            "format": "prg",
            "sha256": "0" * 64,
            "size": 3,
            "created": "2026-11-22T00:00:00+00:00",
            "rc64": "0",
        },
        "record": rec,
    }
    for name, doc in minimal.items():
        schema.validate(doc, name)


def test_a_record_without_authority_is_rejected() -> None:
    bad = {"id": "ins:$0801", "type": "ins", "data": {}}
    with pytest.raises(schema.SchemaError):
        schema.validate(bad, "record")
    with pytest.raises(schema.SchemaError):
        schema.validate(
            {"meta": {}, "evidence": [bad], "claims": [], "objects": [], "lineage": []}, "facts"
        )


def test_authority_is_at_most_the_weakest_support() -> None:
    assert weakest("observed", "derived") == "derived"
    assert weakest("derived", "inferred", "observed") == "inferred"
    r = Record("x:1", "x", "derived", {"a": 1}, ("y:1",), "p")
    assert r.content_hash == Record("x:1", "x", "derived", {"a": 1}, ("y:1",), "p").content_hash


def test_ids_are_stable_across_two_builds(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    a = {r.id: r.content_hash for r in pipeline.analyze(ws).view.all()}
    b = {r.id: r.content_hash for r in pipeline.analyze(ws).view.all()}
    assert a == b and len(a) > 20


def test_a_failing_write_leaves_the_old_file(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    before = ws.directives_path.read_text()
    with pytest.raises(schema.SchemaError):
        ws.write_json(ws.directives_path, {"entries": 5}, "directives")
    assert ws.directives_path.read_text() == before
    assert not list(ws.directives_path.parent.glob("*.tmp*"))


def _pass(name: str, needs: set[str], produces: set[str]) -> Pass:
    cls: type[Pass] = type(
        f"P_{name}",
        (Pass,),
        {
            "name": name,
            "needs": frozenset(needs),
            "produces": frozenset(produces),
            "run": lambda self, v, c: [],
        },
    )
    return cls()


def test_registry_refuses_a_cycle_and_a_duplicate_producer() -> None:
    check_registry(passes.stages())  # the real registry is a DAG with one producer per type
    with pytest.raises(RegistryError):
        check_registry(
            {"analysis": [_pass("a", {"b_out"}, {"a_out"}), _pass("b", set(), {"b_out"})]}
        )
    with pytest.raises(RegistryError):
        check_registry({"analysis": [_pass("a", set(), {"x"}), _pass("b", set(), {"x"})]})


# ---- semantics v2 (proposals-gateway 1.1-1.3) -------------------------------------------------


def test_semantics_v1_file_still_validates() -> None:
    schema.validate({"r:$0810": {"label": "init_game", "purpose": "sets up"}}, "semantics")


def test_semantics_unknown_field_names_the_record_and_field() -> None:
    with pytest.raises(schema.SchemaError) as exc:
        schema.validate({"_version": 2, "d:$2000": {"label": "x", "colour": "red"}}, "semantics")
    assert "d:$2000" in str(exc.value) and "colour" in str(exc.value)


def test_semantics_bad_proposal_entry_fails() -> None:
    good = {"id": "p:0123456789ab", "command": "code", "addr": "$C000", "evidence": ["ins:$C000"]}
    schema.validate({"_version": 2, "_proposals": [good]}, "semantics")
    for bad in ({**good, "command": "explode"}, {"command": "code"}, {**good, "addr": "C000"}):
        with pytest.raises(schema.SchemaError):
            schema.validate({"_proposals": [bad]}, "semantics")


def test_semantics_records_leave_out_reserved_sections(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    ws.write_json(
        ws.semantics_path,
        {"_version": 2, "_proposals": [], "_groups": {}, "r:$0810": {"label": "a"}},
        "semantics",
    )
    assert ws.semantics_records() == {"r:$0810": {"label": "a"}}
    assert ws.proposals() == []


def test_new_record_types_land_in_their_layers(tmp_path: Path) -> None:
    import json

    ws = _ws(tmp_path)
    recs = [
        Record("pclaim:p:0123456789ab", "proposal_claim", "inferred", {"command": "code"}),
        Record("outcome:p:0123456789ab", "proposal_outcome", "derived", {"outcome": "accepted"}),
        Record("semantic_status:d:$2000", "semantic_status", "derived", {"status": "current"}),
    ]
    ws.write_facts(recs, {"rc64": "0", "input_sha256": "0" * 64, "rounds": 1, "converged": True})
    f = json.loads(ws.facts_path.read_text())
    assert [r["type"] for r in f["claims"]] == ["proposal_claim"]
    assert sorted(r["type"] for r in f["evidence"]) == ["proposal_outcome", "semantic_status"]


def test_facts_are_written_one_compact_record_per_line(tmp_path: Path) -> None:
    from rc64.store.workspace import Workspace

    ws = Workspace(tmp_path)
    ws.dir.mkdir()
    recs = [Record(f"ins:${a:04X}", "ins", "derived", {"addr": f"${a:04X}"}, by="walk")
            for a in (0x1000, 0x1001)]  # fmt: skip
    meta = {"rc64": "0", "input_sha256": "0" * 64, "rounds": 1, "converged": True}
    ws.write_facts(recs, meta)
    lines = ws.facts_path.read_text().splitlines()
    assert sum(ln.startswith('{"id":"ins:') for ln in lines) == 2
    got, back = ws.read_facts()
    assert [r.id for r in got] == ["ins:$1000", "ins:$1001"] and back == meta

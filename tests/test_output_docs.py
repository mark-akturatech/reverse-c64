"""`rc64 docs` and `rc64 audit`: the generated docs and the obligation ledger."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64 import audit, pipeline
from rc64.cli import main
from rc64.facts import Facts
from rc64.render import data_formats, memory_map, source, verification
from rc64.store.workspace import Workspace

pytestmark = needs_kickass


def fresh(name: str, tmp_path: Path) -> tuple[Ran, Workspace]:
    r = run(name)
    assert r.gate == "PASS"
    shutil.copytree(r.ws.root, tmp_path / "ws")
    return r, Workspace(tmp_path / "ws")


def _map(r: Ran) -> dict[str, object]:
    facts = Facts.load(r.ws)
    out = source.Renderer(facts).plan_only()
    return memory_map.build(facts, out.items, out.names)


def test_memory_map_rows_cover_the_loaded_bytes_and_free_ram_is_listed() -> None:
    r = run("detectors")
    m = _map(r)
    rows = m["rows"]
    assert isinstance(rows, list) and sum(x["size"] for x in rows) == len(r.prg) - 2 == m["loaded"]
    assert all(a["end"] < b["start"] for a, b in zip(rows, rows[1:], strict=False))
    kinds = {x["label"]: x["evidence"] for x in rows}
    assert "Conclusion" in kinds.values() and "Code" in kinds.values()
    free = m["free"]
    assert isinstance(free, list) and {"start": "$C000", "end": "$CFFF", "size": 4096} in free
    text = memory_map.markdown("detectors", m)
    assert "| $C000 | $CFFF | 4096 |" in text and "indirect access sites" in text
    rows.pop(2)
    with pytest.raises(memory_map.MapError, match="rows cover"):
        memory_map.check(Facts.load(r.ws), rows)


def test_a_snapshot_map_shows_extent_classes() -> None:
    from programs import run_snapshot  # noqa: PLC0415

    r = run_snapshot("snap_extent")
    m = _map(r)
    rows = m["rows"]
    assert isinstance(rows, list) and m["loaded"] == 0x10000
    assert {"program"} <= {c for x in rows for c in x.get("extent", "").split("/")}
    assert "| extent |" in memory_map.markdown("snap", m)


def test_data_formats_rows_sum_and_open_items_are_listed(tmp_path: Path) -> None:
    r, ws = fresh("sprites_stride54", tmp_path)
    text = data_formats.markdown("x", Facts.load(ws))
    assert "| +0 | 54 |" in text and "Check: rows sum to" in text
    described, still = data_formats.layouts(Facts.load(ws))
    for d in described:
        total = sum(int(x["bytes"]) * int(x.get("repeat", 1)) for x in d["rows"])
        assert total == d["end"] - d["start"]
    assert any("no layout (bytes only)" in s for s in still)
    assert any("default for" in s for s in still)  # previews with colours not from the program
    # a semantics layout that does not sum is listed and not used
    victim = described[0]
    bad = [{"bytes": victim["end"] - victim["start"] + 2, "repeat": 1}]
    ws.semantics_path.write_text(json.dumps({"_version": 2, victim["object"]: {"layout": bad}}))
    described2, still2 = data_formats.layouts(Facts.load(ws))
    assert any("+2 against the object; not used" in s for s in still2)
    assert next(d for d in described2 if d["object"] == victim["object"])["rows"] == victim["rows"]
    good = [{"bytes": 2, "repeat": (victim["end"] - victim["start"]) // 2, "label": "pair"}]
    ws.semantics_path.write_text(json.dumps({"_version": 2, victim["object"]: {"layout": good}}))
    mine = next(
        d for d in data_formats.layouts(Facts.load(ws))[0] if d["object"] == victim["object"]
    )
    assert mine["source"] == "semantics.json" and mine["rows"][0]["sub_label"] == "pair"
    assert r.gate == "PASS"


def test_streams_appear_under_their_interpreter() -> None:
    r = run("stream_voices")
    text = data_formats.markdown("x", Facts.load(r.ws))
    assert "## Streams" in text and "### Interpreter at $" in text
    assert text.count("| command byte |") >= 1
    streams = r.of("stream_object")
    assert streams and all(s.data["start"] in text for s in streams)


def test_verification_says_what_ran_and_when_the_gate_is_stale(tmp_path: Path) -> None:
    _r, ws = fresh("two_callers_01", tmp_path)
    text = verification.markdown("x", ws, Facts.load(ws))
    assert "- result: PASS" in text and "the result applies" in text
    assert text.count("| not run |") == 3 and "were only read" in text
    assert "| Code (`derived`) |" in text
    p = ws.root / "src" / "program.asm"
    p.write_text(p.read_text() + "// edited\n")
    text = verification.markdown("x", ws, Facts.load(ws))
    assert "does not apply to the current source (1 files changed, first src/program.asm)" in text
    (ws.build_dir / "verify.json").unlink()
    assert "- result: not run" in verification.markdown("x", ws, Facts.load(ws))


def test_docs_command_writes_and_leaves_the_stores_alone(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _r, ws = fresh("two_callers_01", tmp_path)
    before = (ws.facts_path.read_bytes(), ws.semantics_path.read_bytes())
    assert main(["docs", str(ws.root)]) == 0
    out = capsys.readouterr().out
    for name in ("MEMORY_MAP.md", "memory_map.json", "DATA_FORMATS.md", "VERIFICATION.md"):
        assert (ws.docs_dir / name).is_file() and name in out
    assert "note: no interrupt chain records" in out
    assert (ws.facts_path.read_bytes(), ws.semantics_path.read_bytes()) == before
    assert "## Still open" in (ws.docs_dir / "DATA_FORMATS.md").read_text()
    proj = ws.project()
    proj["sha256"] = "0" * 64
    ws.write_json(ws.project_path, proj, "project")
    assert main(["docs", str(ws.root)]) == 2
    assert "different input" in capsys.readouterr().err


def test_ledger_of_a_fresh_static_run(tmp_path: Path) -> None:
    r, ws = fresh("call_rom", tmp_path)
    led = audit.ledger(ws)
    t = led["totals"]
    assert t["objects"] == len(led["obligations"]) > 0 and t["complete"] == 0
    assert t["open"]["reproduces"] == 0
    assert t["open"]["documented"] == t["open"]["reviewed"] == t["objects"]
    assert t["open"]["named"] == len(led["review"]["auto_labels"])
    assert isinstance(led["review"]["linter"], str) and "not available" in led["review"]["linter"]
    assert isinstance(led["review"]["banners"], list)
    assert len(led["review"]["no_purpose"]) == len(r.of("routine"))
    assert audit.is_open(led)
    # a name, a purpose and a review close three obligations of one object
    rid = sorted(x.id for x in r.of("routine"))[0]
    oid = next(o.id for o in r.of("object") if o.data.get("routine") == rid)
    sem = {"_version": 2, rid: {"label": "start_here", "purpose": "starts", "status": "reviewed"}}
    ws.semantics_path.write_text(json.dumps(sem))
    pipeline.analyze(ws)
    pipeline.build(ws)
    pipeline.verify_workspace(ws)
    row = audit.ledger(ws)["obligations"][oid]
    assert [row[k]["state"] for k in audit.OBLIGATIONS] == ["closed"] * 4, row


def test_a_failed_gate_names_the_object(tmp_path: Path) -> None:
    _r, ws = fresh("two_callers_01", tmp_path)
    p = ws.root / "src" / "program.asm"
    p.write_text(p.read_text().replace("rts", "rti", 1))
    pipeline.verify_workspace(ws)
    # (the gate assembled the edited tree, so its result is bound to it)
    rows = audit.ledger(ws)["obligations"]
    named = [r for r in rows.values() if "first differing byte" in r["reproduces"]["reason"]]
    others = [r for r in rows.values() if r["reproduces"]["reason"] == "the gate failed elsewhere"]
    assert len(named) == 1 and len(others) == len(rows) - 1


def test_audit_command_is_repeatable_and_writes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _r, ws = fresh("two_callers_01", tmp_path)
    stores = sorted(ws.dir.rglob("*"))
    before = {p: p.read_bytes() for p in stores if p.is_file()}
    assert main(["audit", "--json", str(ws.root)]) == 1
    first = capsys.readouterr().out
    assert main(["audit", "--json", str(ws.root)]) == 1
    assert capsys.readouterr().out == first
    led = json.loads(first)
    assert set(led) == {"obligations", "review", "totals"}
    item = led["review"]["auto_labels"][0]
    assert item["start"].startswith("$") and item["evidence"]
    assert {p: p.read_bytes() for p in sorted(ws.dir.rglob("*")) if p.is_file()} == before
    assert main(["audit", str(ws.root)]) == 1
    text = capsys.readouterr().out
    assert (
        text.startswith("ledger: 0/") and "auto labels:" in text and "linter: not available" in text
    )
    assert main(["status", str(ws.root)]) == 0
    lines = capsys.readouterr().out.splitlines()
    # the ledger, then the gate, then the quality scores behind it
    i = next(i for i, ln in enumerate(lines) if ln.startswith("ledger: "))
    assert lines[i + 1].startswith("verify: PASS")
    assert lines[i + 2] == "quality (behind a passing gate):"


def test_build_command_reports_the_tree(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _r, ws = fresh("bitmap_koala", tmp_path)
    assert main(["build", str(ws.root)]) == 0
    out = capsys.readouterr().out
    assert "files," in out and "lines:" in out and str(ws.main_asm) in out
    assert "src/ " in out and "docs/assets/ " in out and "src/data/ " in out
    assert " assets/ " not in out and {p.name for p in ws.root.iterdir() if p.is_file()} == {
        "main.asm"
    }

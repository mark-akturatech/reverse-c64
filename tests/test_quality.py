"""Quality scores in `rc64 status`, behind the byte gate."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bench_program import fresh, reanalyse
from conftest import needs_kickass
from rc64 import quality
from rc64.facts import Facts
from rc64.semantics import setter
from rc64.semantics.naming import Refused

pytestmark = needs_kickass


def _lines(ws_root: Path) -> list[str]:
    from rc64.cli_ws import status_lines  # noqa: PLC0415
    from rc64.store.workspace import Workspace  # noqa: PLC0415

    lines = status_lines(Workspace(ws_root))
    i = next(i for i, ln in enumerate(lines) if ln.startswith("quality"))
    return lines[i : i + 5]


def test_not_scored_behind_a_failed_gate(tmp_path: Path) -> None:
    ws = fresh(tmp_path / "ws")
    vj = ws.build_dir / "verify.json"
    v = json.loads(vj.read_text())
    vj.write_text(json.dumps({**v, "status": "FAIL"}))
    assert _lines(ws.root)[0] == "quality: not scored (the byte gate failed; correctness first)"
    vj.unlink()
    assert "has not run" in _lines(ws.root)[0]


def test_fresh_workspace_scores(tmp_path: Path) -> None:
    ws = fresh(tmp_path / "ws")
    s = quality.scores(ws, Facts.load(ws))
    assert s["routines"] == 3 and s["headers"] == 0
    assert s["auto_by_kind"]["sub"] == 3  # every routine label is automatic
    assert s["labels"] - s["auto_labels"] == 1  # the table's name, derived from its copy
    # `lda #$20` and `ldx #2` are magic numbers; `ldx #0` is plain (as 1 and 255)
    assert s["immediates"] == 3 and s["magic_numbers"] == 2
    lines = _lines(ws.root)
    assert lines[0] == "quality (behind a passing gate):"
    assert "routine headers 0 of 3" in lines[4]


def test_names_comments_and_linter(tmp_path: Path) -> None:
    ws = fresh(tmp_path / "ws")
    setter.apply(ws, "label", "r:$0815", "clear_screen")
    setter.apply(ws, "purpose", "r:$0815", "fills the first screen page with spaces")
    setter.apply(ws, "comment", "r:$0815", "space is the blank screen code", "$0815")
    reanalyse(ws)
    before = quality.scores(fresh(tmp_path / "plain"), Facts.load(fresh(tmp_path / "p2")))
    s = quality.scores(ws, Facts.load(ws))
    assert s["auto_labels"] == before["auto_labels"] - 1
    assert s["headers"] == 1 and s["commented"] == before["commented"] + 1
    assert s["lint_failures"] == before["lint_failures"]
    # a record written before the linter (or by hand) is still counted, by rule
    sem = json.loads(ws.semantics_path.read_text())
    sem["r:$0815"]["comments"]["$0817"] = "load X with zero"
    ws.semantics_path.write_text(json.dumps(sem))
    s = quality.scores(ws, Facts.load(ws))
    assert s["lint_failures"].get("mechanical_verb") == 1


def test_house_style_in_the_block(tmp_path: Path) -> None:
    ws = fresh(tmp_path / "ws")
    # clear_screen sets A to $20 and X to 0: a header that claims X is preserved is refused
    with pytest.raises(Refused) as exc:
        setter.apply(ws, "header", "r:$0815", "Fills the screen.\nPreserves:\n- X")
    assert exc.value.code == "preserves_contradicted"
    setter.apply(ws, "header", "r:$0815", "Fills the first screen page with spaces.\nMutates:\n- A")
    setter.apply(ws, "label", "r:$0820", "draw_score")
    sem = json.loads(ws.semantics_path.read_text())
    sem["r:$0820"]["header"] = "Mutates:\n- X"  # planted: no purpose, written past the linter
    ws.semantics_path.write_text(json.dumps(sem))
    reanalyse(ws)
    s = quality.scores(ws, Facts.load(ws))
    assert s["style"]["headers"] == {"no_purpose": 1}
    assert s["style"]["naming"] == {}
    line = next(
        ln
        for ln in _lines(ws.root) + quality.status_lines(ws, Facts.load(ws))
        if "house style" in ln
    )
    assert "headers 1 (no_purpose 1)" in line


def test_tool_annotations_are_held_to_raw_addresses_only() -> None:
    from rc64.semantics import lint  # noqa: PLC0415

    rts = {"mn": "rts", "addr": "$0820", "mode": "imp"}
    lint.comment("opcode patched by init", rts, {}, tool=True)
    with pytest.raises(Refused):
        lint.comment("back to the caller", rts, {})

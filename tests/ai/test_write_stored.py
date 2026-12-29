"""`rc64 ai batch carry`: every stored or carried answer written in one process, to
the fixpoint, with no model; what needs a question or its checks is left and named."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from test_routines import _a, draw_answer
from test_triage_ws import TOK, _overview
from test_variables import scratch_answer

from conftest import needs_kickass
from programs import run
from rc64.ai import calls, write_stored
from rc64.cli import main
from rc64.store.workspace import Workspace


def _copy(tmp: Path, name: str = "digest_game") -> tuple[Workspace, str]:
    r = run(name)
    shutil.copytree(r.ws.root, tmp / "ws")
    return Workspace(tmp / "ws"), f"r:{_a(r, 'draw')}" if name == "digest_game" else ""


def _record(tmp: Path, what: str, unit: str, w: str, answer: object) -> None:
    f = tmp / "answer.json"
    f.write_text(json.dumps(answer))
    assert main(["ai", what, "record", unit, w, "--answer", str(f), "--tokens", TOK]) == 0


def _store(ws: Workspace) -> str:
    return (ws.root / ".rc64/ai/answers.jsonl").read_text()


@needs_kickass
def test_moved_answers_are_written_to_the_fixpoint(tmp_path: Path) -> None:
    ws, draw = _copy(tmp_path)
    w = str(ws.root)
    _overview(ws, "draw_start_prompt draws the start prompt in the border colour.", [draw])
    _record(tmp_path, "routines", draw, w, draw_answer(run("digest_game")))
    assert main(["ai", "routines", "write", draw, w]) == 0
    _overview(ws, "draw_start_prompt draws the start prompt in the border colour!", [draw])

    res = write_stored.run(ws, run_id="t", say=lambda _s: None)
    assert res.written["routines"] == [draw] and not res.refused and not res.circular
    assert ws.semantics()[draw]["ai"]["version"] == 2
    mine = [c for c in calls.read(calls.log_path(ws.root)) if c.get("run") == "t"]
    assert mine and all(c["source"] == "cache" for c in mine)

    before = (_store(ws), ws.semantics_path.read_text())
    again = write_stored.run(ws, run_id="t", say=lambda _s: None)
    assert again.total() == 0 and again.rounds == 1
    assert (_store(ws), ws.semantics_path.read_text()) == before


@needs_kickass
def test_a_question_is_left_to_a_session(tmp_path: Path) -> None:
    ws, draw = _copy(tmp_path)
    w = str(ws.root)
    _overview(ws, "draw_start_prompt draws the start prompt in the border colour.", [draw])
    _record(tmp_path, "routines", draw, w, draw_answer(run("digest_game")))
    assert main(["ai", "routines", "write", draw, w]) == 0
    _overview(ws, "draw_start_prompt plays the title music on the SID.", [draw])
    before = (_store(ws), ws.semantics_path.read_text())
    res = write_stored.run(ws, say=lambda _s: None)
    assert res.total() == 0 and (draw, "question") in res.asks["routines"]
    assert (_store(ws), ws.semantics_path.read_text()) == before


@needs_kickass
def test_a_first_draft_waits_for_its_checks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stored answer with no stored checks goes to a session (nothing would ask for them once
    the routine is done); with them it is written, and its checks are graded."""
    monkeypatch.setenv("RC64_SEALED_DIR", str(tmp_path / "sealed"))
    ws, draw = _copy(tmp_path)
    fresh = tmp_path / "fresh"
    shutil.copytree(ws.root, fresh)
    w = str(ws.root)
    a = draw_answer(run("digest_game"))
    _record(tmp_path, "routines", draw, w, a)
    res = write_stored.run(ws, ("routines",), say=lambda _s: None)
    assert res.total() == 0 and (draw, "its checks") in res.asks["routines"]

    assert main(["ai", "routines", "write", draw, w]) == 0
    name = {"routine": draw, "label": a["label"], "purpose": a["purpose"], "why": "y"}
    for kind in ("second", "blind", "predict"):
        f = tmp_path / f"{kind}.json"
        capsys.readouterr()
        assert main(["ai", "routines", kind, draw, w, "--json"]) == 0
        body = name if kind != "predict" else {
            "routine": draw, "reads": [], "writes": ["colour_ram"], "rom_calls": "no",
            "loops": "yes", "returns": "yes", "note": "n"}  # fmt: skip
        f.write_text(json.dumps(body))
        got = main(["ai", "routines", kind, draw, w, "--answer", str(f), "--tokens", TOK])
        assert got == 0, capsys.readouterr().out

    new = Workspace(fresh)  # the same program in a new workspace, the store given
    (fresh / ".rc64/ai").mkdir(exist_ok=True)
    (fresh / ".rc64/ai/answers.jsonl").write_text(_store(ws))
    res = write_stored.run(new, ("routines",), say=lambda _s: None)
    assert res.written["routines"] == [draw], res.asks
    graded = [json.loads(x) for x in (fresh / ".rc64/ai/checks.jsonl").read_text().splitlines()]
    assert {g["kind"] for g in graded} == {"second", "blind", "predict"}


@needs_kickass
def test_stored_variables_and_the_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ws, _ = _copy(tmp_path, "lives_game")
    w = str(ws.root)
    _record(tmp_path, "variables", "cell:$00FB", w, scratch_answer())
    capsys.readouterr()
    assert main(["ai", "batch", "carry", w, "--exclude", "cell:$00FB"]) == 0
    assert "no model call: nothing" in capsys.readouterr().out
    assert main(["ai", "batch", "carry", w]) == 0
    out = capsys.readouterr().out
    assert "wrote cell:$00FB" in out and "no model call: 1 variables" in out
    assert main(["ai", "batch", "carry", w]) == 0
    assert "no model call: nothing" in capsys.readouterr().out
    ws.facts_path.unlink()
    assert main(["ai", "batch", "carry", w]) == 2  # (nothing is judged on facts not there)
    assert "rc64 ai batch carry: " in capsys.readouterr().err

"""Moved answers on the test program `digest_game` (ai-token-economy): a reworded own overview
line carries the answer and its checks, a changed claim asks the cheap question and its `no`
carries, a caller's finding re-asks; `rc64 ai reask` states the round's estimate. Answers are
synthetic: no model is called."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from test_routines import _a, draw_answer

from conftest import needs_kickass
from programs import run
from rc64.ai import calls, packet_files
from rc64.cli import main
from rc64.store.workspace import Workspace

TOK = '{"input": 1, "output": 1}'


def _overview(ws: Workspace, claim: str, routines: list[str]) -> None:
    sem = ws.semantics()
    sem.setdefault("_program", {})["overview"] = {
        "version": 1,
        "identification": {"status": "identified", "title": "Demo"},
        "sketch": {"summary": "A small game.", "phases": [{"name": "play"}],
                   "subsystems": [{"name": "Prompt drawing", "claim": claim,
                                   "routines": routines}]},
    }  # fmt: skip
    ws.write_json(ws.semantics_path, sem, "semantics")


def _json(capsys: pytest.CaptureFixture[str], argv: list[str]) -> dict[str, object]:
    assert main(argv) == 0
    return dict(json.loads(capsys.readouterr().out))


@needs_kickass
def test_moved_answers_carry_question_and_reask(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RC64_SEALED_DIR", str(tmp_path / "sealed"))
    r = run("digest_game")
    dest = tmp_path / "quokkaprog"
    shutil.copytree(r.ws.root, dest)
    ws = Workspace(dest)
    draw = f"r:{_a(r, 'draw')}"
    _overview(ws, "draw_start_prompt draws the start prompt in the border colour.", [draw])
    ans = tmp_path / "answer.json"
    ans.write_text(json.dumps(draw_answer(r)))
    w = str(ws.root)
    assert main(["ai", "routines", "record", draw, w, "--answer", str(ans), "--tokens", TOK]) == 0
    assert main(["ai", "routines", "write", draw, w]) == 0
    second = tmp_path / "second.json"
    second.write_text(json.dumps({"routine": draw, "label": "render_start_prompt",
                                  "purpose": "Draws the prompt.", "why": "y"}))  # fmt: skip
    assert main(["ai", "routines", "second", draw, w, "--answer", str(second),
                 "--tokens", TOK]) == 0  # fmt: skip
    capsys.readouterr()

    # a reworded own overview line: carried, with its check
    _overview(ws, "draw_start_prompt draws the start prompt in the border colour!", [draw])
    info = _json(capsys, ["ai", "routines", "packet", draw, w, "--json"])
    tri = info["triage"]
    assert info["answer"] == "hit" and info["stored"] == "accepted (carried)", tri
    assert isinstance(tri, dict) and tri["decision"] == "carry" and tri["carried"]
    assert main(["ai", "routines", "write", draw, w]) == 0
    capsys.readouterr()
    block = ws.semantics()[draw]["ai"]
    assert block["carried"]["decision"] == "carry" and block["version"] == 2
    got = _json(capsys, ["ai", "routines", "second", draw, w, "--json"])
    assert got["answer"] == "hit" and got["carried"]
    recs = [json.loads(x) for x in (ws.root / ".rc64/ai/answers.jsonl").read_text().splitlines()]
    assert [x["source"] for x in recs[-2:]] == ["carried", "carried"]
    log = calls.read(calls.log_path(ws.root))
    assert any(c["source"] == "carried" for c in log)

    # a changed claim: the cheap question; its `no` carries
    _overview(ws, "draw_start_prompt plays the title music on the SID.", [draw])
    info = _json(capsys, ["ai", "routines", "packet", draw, w, "--json"])
    tri = info["triage"]
    assert info["answer"] == "ask" and isinstance(tri, dict) and tri["do"] == "ask", tri
    q = Path(tri["question_packet"][0]).read_text()
    assert "## the earlier answer" in q and "plays the title music" in q
    assert tri["agent"] == "change-judge" and tri["effort"] == "low"
    no = tmp_path / "no.json"
    no.write_text(json.dumps({"subject": draw, "changes": "no", "parts": [], "why": "w"}))
    # an answer given to another question (the packet moved since) is not recorded for this one
    other = packet_files.sealed_dir("sha256:" + "ab" * 32, {"key": "sha256:" + "ab" * 32})
    (other / "triage.json").write_text(no.read_text())
    before = (ws.root / ".rc64/ai/answers.jsonl").read_text()
    assert main(["ai", "routines", "triage", draw, w, "--answer", str(other / "triage.json"),
                 "--tokens", TOK]) == 2  # fmt: skip
    assert "answers sha256:abab" in capsys.readouterr().err
    assert (ws.root / ".rc64/ai/answers.jsonl").read_text() == before
    assert main(["ai", "routines", "triage", draw, w, "--answer", str(no), "--tokens", TOK]) == 0
    capsys.readouterr()
    info = _json(capsys, ["ai", "routines", "packet", draw, w, "--json"])
    assert info["answer"] == "hit"

    # a caller's finding (asked again by hand) re-asks
    assert main(["ai", "routines", "requeue", draw, w, "--why", "a test"]) == 0
    capsys.readouterr()
    info = _json(capsys, ["ai", "routines", "packet", draw, w, "--json"])
    tri = info["triage"]
    assert info["answer"] == "ask" and isinstance(tri, dict) and tri["do"] == "reask"
    recs = [json.loads(x) for x in (ws.root / ".rc64/ai/answers.jsonl").read_text().splitlines()]
    assert recs[-1]["task"] == "routine-reask" and recs[-1]["answer"]["tier"] == info["tier"]
    est = json.loads(_reask(capsys, w))
    rows = {x["subject"]: x for x in est[0]["rows"]}
    assert rows[draw]["do"] == "reask" and rows[draw]["full"][0] >= 1

    # the re-ask's second naming is compared with the answer just recorded, not the old draft
    new = dict(draw_answer(r), label="paint_start_prompt")
    ans.write_text(json.dumps(new))
    assert main(["ai", "routines", "record", draw, w, "--answer", str(ans), "--tokens", TOK]) == 0
    second.write_text(json.dumps({"routine": draw, "label": "paint_start_prompt",
                                  "purpose": new["purpose"], "why": "y"}))  # fmt: skip
    assert main(["ai", "routines", "second", draw, w, "--answer", str(second),
                 "--tokens", TOK]) == 0  # fmt: skip
    graded = [json.loads(x) for x in (ws.root / ".rc64/ai/checks.jsonl").read_text().splitlines()]
    assert graded[-1]["level"] == "same" and graded[-1]["first"] == "paint_start_prompt"


def _reask(capsys: pytest.CaptureFixture[str], w: str) -> str:
    assert main(["ai", "reask", w, "--pass", "routines", "--json"]) == 0
    return capsys.readouterr().out

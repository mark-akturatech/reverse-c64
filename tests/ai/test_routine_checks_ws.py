"""Routine checks on the test program `digest_game`: packets that do not
move when an analysis runs and show no drafts where none belong, name twice with the ladder, the
prediction against the facts, callee findings. Answers are synthetic: no model is called."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from test_routines import _a, draw_answer, start_answer

from conftest import needs_kickass
from programs import Ran, run
from rc64.ai import routine_checks, routine_packet, routine_queue, routine_write
from rc64.cli import main
from rc64.facts import Facts
from rc64.store.workspace import Workspace


def _ws(tmp: Path) -> tuple[Ran, Workspace]:
    r = run("digest_game")
    assert r.gate == "PASS"
    dest = tmp / "quokkaprog"
    shutil.copytree(r.ws.root, dest)
    return r, Workspace(dest)


def _write(ws: Workspace, a: dict[str, Any], k: str) -> None:
    routine_write.write(ws, a, "sha256:" + k * 64, Facts.load(ws), a["routine"])


@needs_kickass
def test_packets_do_not_move_when_an_analysis_runs(tmp_path: Path) -> None:
    r, ws = _ws(tmp_path)
    draw, start = f"r:{_a(r, 'draw')}", f"r:{_a(r, 'start')}"
    assert main(["analyze", str(ws.root)]) == 0  # the copy as this checkout analyses it
    _write(ws, draw_answer(r), "1")
    _write(ws, start_answer(r), "2")
    before = {x: routine_packet.build(ws, Facts.load(ws), x) for x in (draw, start)}
    blind = routine_checks.blind_packet(ws, Facts.load(ws), start)
    assert main(["analyze", str(ws.root)]) == 0
    facts = Facts.load(ws)
    assert any(lab.data.get("tool_name") for lab in facts.of("label"))
    assert "draw_start_prompt" in facts.labels().values()  # the source still gets the draft
    for x in (draw, start):
        assert routine_packet.build(ws, facts, x) == before[x]
    assert routine_checks.blind_packet(ws, facts, start) == blind
    assert "start_game" not in before[start]  # never its own name
    assert "draw_start_prompt" in before[start]  # a callee's draft, through the callee section
    for name in ("draw_start_prompt", "start_game", "Draws the start prompt"):
        assert name not in blind


@needs_kickass
def test_predict_packet_and_grading(tmp_path: Path) -> None:
    r, ws = _ws(tmp_path)
    draw = f"r:{_a(r, 'draw')}"
    with pytest.raises(KeyError):
        routine_checks.predict_packet(Facts.load(ws), draw)  # no draft yet
    _write(ws, draw_answer(r), "1")
    facts = Facts.load(ws)
    text = routine_checks.predict_packet(facts, draw)
    assert "draw_start_prompt" in text and "border colour follows the game state" in text
    assert "sta " not in text.lower() and "$d020" not in text.lower()
    got = routine_checks.actual(facts, draw)
    assert "vic" in got["writes"] and got["returns"]
    pred = {"routine": draw, "reads": [], "writes": sorted(set(got["writes"])), "note": "",
            "rom_calls": "yes" if got["rom_calls"] else "no",
            "loops": "yes" if got["loops"] else "no", "returns": "yes"}  # fmt: skip
    assert routine_checks.grade("predict", pred, facts, draw, None)["level"] == "agree"
    pred["writes"] = ["sid"]
    assert routine_checks.grade("predict", pred, facts, draw, None)["level"] == "differ"


def _check(ws: Workspace, kind: str, rid: str, ans: dict[str, Any], tmp: Path) -> int:
    f = tmp / f"{kind}.json"
    f.write_text(json.dumps(ans))
    return main(["ai", "routines", kind, rid, str(ws.root), "--answer", str(f),
                 "--tokens", '{"input": 1, "output": 1}'])  # fmt: skip


@needs_kickass
def test_name_twice_reopens_then_goes_to_the_architect(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    r, ws = _ws(tmp_path)
    draw = f"r:{_a(r, 'draw')}"
    ans = tmp_path / "answer.json"
    ans.write_text(json.dumps(draw_answer(r)))
    assert main(["ai", "routines", "record", draw, str(ws.root), "--answer", str(ans),
                 "--tokens", '{"input": 1, "output": 1}']) == 0  # fmt: skip
    assert main(["ai", "routines", "write", draw, str(ws.root)]) == 0
    same = {"routine": draw, "label": "render_start_prompt", "purpose": "x", "why": "y"}
    assert _check(ws, "second", draw, same, tmp_path) == 0
    assert "same" in capsys.readouterr().out
    other = {"routine": draw, "label": "play_tune", "purpose": "Plays a tune.", "why": "y"}
    assert _check(ws, "second", draw, other, tmp_path) == 1
    assert "task reopened" in capsys.readouterr().out
    assert main(["ai", "routines", "packet", draw, str(ws.root), "--json"]) == 0
    info = json.loads(capsys.readouterr().out)
    assert info["answer"] == "ask" and info["stored"] == "disputed by the second naming"
    assert routine_checks.naming_failures(ws.root, draw)
    other["label"] = "play_song"
    assert _check(ws, "second", draw, other, tmp_path) == 0
    assert "architect" in capsys.readouterr().out
    arch = (ws.root / ".rc64/ai/architect.jsonl").read_text().splitlines()
    assert json.loads(arch[-1])["reason"] == "names_disagree_twice"
    assert _check(ws, "blind", draw, other, tmp_path) == 0  # a measure: the architect only
    arch = (ws.root / ".rc64/ai/architect.jsonl").read_text().splitlines()
    assert json.loads(arch[-1])["reason"] == "blind_differs"
    assert main(["ai", "routines", "checks", str(ws.root)]) == 0
    assert "architect queue: 2" in capsys.readouterr().out


@needs_kickass
def test_a_same_tier_reask_is_graded_against_the_stored_second_naming(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from rc64.ai import answers, reconcile  # noqa: PLC0415

    r, ws = _ws(tmp_path)
    draw = f"r:{_a(r, 'draw')}"
    ans = tmp_path / "answer.json"
    ans.write_text(json.dumps(draw_answer(r)))
    assert main(["ai", "routines", "record", draw, str(ws.root), "--answer", str(ans),
                 "--tokens", '{"input": 1, "output": 1}']) == 0  # fmt: skip
    assert main(["ai", "routines", "write", draw, str(ws.root)]) == 0
    other = {"routine": draw, "label": "play_tune", "purpose": "Plays a tune.", "why": "y"}
    assert _check(ws, "second", draw, other, tmp_path) == 1  # reopened
    capsys.readouterr()
    assert main(["ai", "routines", "packet", draw, str(ws.root), "--json"]) == 0
    key = json.loads(capsys.readouterr().out)["key"]
    store = answers.Store(answers.store_path(ws.root, None))
    facts = Facts.load(ws)
    # (at the top of the ladder the analyst is asked again at the tier the second naming
    # already answered: its stored naming is the one the new answer is graded against)
    again = {**draw_answer(r), "label": "show_start_prompt"}
    assert routine_checks.regrade_same_tier(ws.root, store, facts, draw, key, again) is None
    ans.write_text(json.dumps(again))  # (above: not asked again yet)
    first = store.get(key)
    assert first is not None
    store.put({**first, "answer": again})
    agrees = {**draw_answer(r), "label": "play_tune_now"}
    assert routine_checks.regrade_same_tier(ws.root, store, facts, draw, key, agrees) is None
    row = routine_checks.regrade_same_tier(ws.root, store, facts, draw, key, again)
    assert row is not None and row["reason"] == "names_disagree_twice"
    assert routine_checks.regrade_same_tier(ws.root, store, facts, draw, key, again) is None
    # a behaviour prediction in the queue reads as one
    pred = {"item": "x", "subject": draw, "kind": "predict", "predicted": [], "facts": ["vic"],
            "missing": ["vic"], "extra": [], "wrong": ["loops"]}  # fmt: skip
    text = reconcile.item_text(pred)
    assert "missing vic" in text and "wrong loops" in text and "None" not in text


@needs_kickass
def test_callee_feedback_requeues_and_reaches_the_packet(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    r, ws = _ws(tmp_path)
    draw, start = f"r:{_a(r, 'draw')}", f"r:{_a(r, 'start')}"
    _write(ws, draw_answer(r), "1")
    before = routine_packet.build(ws, Facts.load(ws), draw)
    # a cite that is not one of the caller's calls is refused
    assert main(["ai", "routines", "feedback", draw, str(ws.root), "--from", draw,
                 "--text", "x", "--cites", draw]) == 2  # fmt: skip
    capsys.readouterr()
    why = "it draws the score, not the prompt"
    assert main(["ai", "routines", "feedback", draw, str(ws.root), "--from", start,
                 "--text", why, "--cites", start]) == 0  # fmt: skip
    rows = {x["subject"]: x for x in routine_queue.state(Facts.load(ws), ws.semantics(), ws.root)}
    assert not rows[draw]["done"]
    after = routine_packet.build(ws, Facts.load(ws), draw)
    assert after != before and why in after


def test_a_finding_filed_again_about_the_answer_to_it_requeues_nothing() -> None:
    from rc64.ai.routine_queue import requeued  # noqa: PLC0415

    def row(version: int, text: str) -> dict[str, Any]:
        return {"subject": "r:$1000", "because": "r:$2000", "version": version,
                "kind": "callee_draft", "finding": text, "cites": []}  # fmt: skip

    def sem(version: int) -> dict[str, Any]:
        return {"r:$1000": {"ai": {"version": version}}}

    assert requeued(sem(1), [row(1, "a")]) == {"r:$1000": ["r:$2000"]}
    assert requeued(sem(2), [row(1, "a"), row(2, "a")]) == {}
    assert requeued(sem(2), [row(1, "a"), row(2, "b")]) == {"r:$1000": ["r:$2000"]}

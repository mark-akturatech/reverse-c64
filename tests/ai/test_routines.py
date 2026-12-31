"""The routine pass: queue, packet, answer checks, records with revisions,
recording and replay, on the test program `digest_game` (a main loop calling `step`, which
jumps through a state table to `h0`/`h1`, and `draw`, a leaf that colours the border and copies
the start prompt to the screen). Answers here are synthetic: no model is called."""

from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64.ai import routine_packet, routine_queue, routine_write, routines
from rc64.cli import main
from rc64.facts import Facts
from rc64.semantics import naming, setter
from rc64.store.workspace import Workspace


def _ran() -> Ran:
    r = run("digest_game")
    assert r.gate == "PASS"
    return r


def _copy(r: Ran, tmp: Path, name: str = "quokkaprog") -> Workspace:
    dest = tmp / name
    shutil.copytree(r.ws.root, dest)
    return Workspace(dest)


def _a(r: Ran, sym: str, off: int = 0) -> str:
    return f"${r.sym(sym) + off:04X}"


def draw_answer(r: Ran) -> dict[str, Any]:
    rid = f"r:{_a(r, 'draw')}"
    purpose = "Draws the start prompt and colours the border by the game state."
    return {
        "routine": rid,
        "label": "draw_start_prompt",
        "purpose": purpose,
        "header": purpose + "\nNotes:\n- The prompt ends at its zero byte.",
        "comments": [{"at": _a(r, "draw", 6), "text": "border colour follows the game state"}],
        "blocks": [{"at": _a(r, "draw", 9), "text": "Prompt to the top screen row."}],
        "code_labels": [{"at": _a(r, "draw", 11), "name": "draw_next_letter"},
                        {"at": _a(r, "draw", 22), "name": "color_border"}],
        "cells": [],
        "evidence": [{"claim": "It stores the prompt bytes to the screen.",
                      "cites": [rid, f"ins:{_a(r, 'draw', 9)}"]}],
        "open_questions": [{"question": "Is the prompt drawn every frame on purpose?",
                            "cites": [rid]}],
        "proposals": [],
        "findings": [{"kind": "technique", "text": "Border colour as a state indicator.",
                      "cites": [rid]}],
    }  # fmt: skip


def start_answer(r: Ran) -> dict[str, Any]:
    rid = f"r:{_a(r, 'start')}"
    purpose = "Sets up the raster split and runs the main loop, which never returns."
    return {
        "routine": rid, "label": "start_game", "purpose": purpose, "header": purpose,
        "comments": [], "blocks": [], "code_labels": [], "cells": [],
        "evidence": [{"claim": "It installs the top handler.", "cites": [rid]}],
        "open_questions": [], "proposals": [], "findings": [],
    }  # fmt: skip


def _facts(ws: Workspace) -> Facts:
    return Facts.load(ws)


def _key(ws: Workspace, rid: str) -> str:
    facts = _facts(ws)
    return routine_packet.key(facts, rid, routine_packet.build(ws, facts, rid))


# ---- queue and packet ---------------------------------------------------------------------------


@needs_kickass
def test_queue_is_callee_first(tmp_path: Path) -> None:
    r = _ran()
    ws = _copy(r, tmp_path)
    rows = routine_queue.state(_facts(ws), ws.semantics(), ws.root)
    order = [x["subject"] for x in rows]
    start, draw = f"r:{_a(r, 'start')}", f"r:{_a(r, 'draw')}"
    assert order.index(draw) < order.index(start)
    by = {x["subject"]: x for x in rows}
    assert by[draw]["ready"] and not by[start]["ready"]


@needs_kickass
def test_packet_deterministic_anonymous_and_own_record_left_out(tmp_path: Path) -> None:
    r = _ran()
    ws = _copy(r, tmp_path)
    draw, start = f"r:{_a(r, 'draw')}", f"r:{_a(r, 'start')}"
    one = routine_packet.build(ws, _facts(ws), draw)
    assert one == routine_packet.build(ws, _facts(ws), draw)
    for name in ("quokkaprog", "digest_game", str(tmp_path)):
        assert name not in one
    assert "## computed ABI" in one and "## listing and context" in one
    before_draw, before_start = _key(ws, draw), _key(ws, start)
    routine_write.write(ws, draw_answer(r), "sha256:" + "1" * 64, _facts(ws), draw)
    assert _key(ws, draw) == before_draw  # its own record is not in its packet
    after = routine_packet.build(ws, _facts(ws), start)
    assert _key(ws, start) != before_start
    assert "draw_start_prompt" in after and "Draws the start prompt" in after


# ---- checks -------------------------------------------------------------------------------------


@needs_kickass
def test_a_good_answer_passes() -> None:
    r = _ran()
    rid = f"r:{_a(r, 'draw')}"
    assert routines.check(draw_answer(r), _facts(r.ws), r.ws, rid) == []


def _broken(r: Ran, edit: str) -> dict[str, Any]:
    a = copy.deepcopy(draw_answer(r))
    if edit == "unknown_cite":
        a["evidence"][0]["cites"].append("r:$FFF0")
    elif edit == "no_fact_cite":
        a["evidence"] = [{"claim": "x", "cites": ["overview"]}]
    elif edit == "bad_casing":
        a["label"] = "DrawPrompt"
    elif edit == "claim_unreached":
        a["purpose"] = "Prints the start prompt through CHROUT."
        a["header"] = a["purpose"]
    elif edit == "profile_contradicts":
        a["purpose"] = "Plays the title tune on the SID."
        a["header"] = a["purpose"]
    elif edit == "purpose_mismatch":
        a["header"] = "Something else entirely."
    elif edit == "restates_instruction":
        a["comments"] = [{"at": _a(r, "draw", 6), "text": "sta $d020"}]
    elif edit == "not_instruction_start":
        a["blocks"] = [{"at": _a(r, "draw", 1), "text": "Prompt to the screen."}]
    elif edit == "wrong_routine":
        a["routine"] = f"r:{_a(r, 'start')}"
    elif edit == "bad_proposal":
        a["proposals"] = [{"command": "fly", "words": [], "options": [], "evidence": [a["routine"]],
                           "why": "x"}]  # fmt: skip
    elif edit == "proposal_refused":  # the cited instruction does not touch the cell
        a["proposals"] = [{"command": "cell", "words": ["$00FB"],
                           "options": [{"name": "role", "value": "state"}],
                           "evidence": [f"ins:{_a(r, 'draw')}"], "why": "x"}]  # fmt: skip
    elif edit == "schema":
        del a["blocks"]
    return a


@needs_kickass
@pytest.mark.parametrize(
    "code",
    ["unknown_cite", "no_fact_cite", "bad_casing", "claim_unreached", "profile_contradicts",
     "purpose_mismatch", "not_instruction_start", "wrong_routine", "bad_proposal",
     "proposal_refused", "schema"],
)  # fmt: skip
def test_refusals(code: str) -> None:
    r = _ran()
    rid = f"r:{_a(r, 'draw')}"
    got = {f.code for f in routines.check(_broken(r, code), _facts(r.ws), r.ws, rid)}
    assert code in got, got


@needs_kickass
def test_exit_unstated_for_the_main_loop() -> None:
    r = _ran()
    a = start_answer(r)
    a["purpose"] = a["header"] = "Sets up the raster split and runs the main loop."
    got = {f.code for f in routines.check(a, _facts(r.ws), r.ws, a["routine"])}
    assert "exit_unstated" in got


@needs_kickass
def test_check_many_returns_every_refusal(tmp_path: Path) -> None:
    r = _ran()
    ws = _copy(r, tmp_path)
    rid = f"r:{_a(r, 'draw')}"
    before = ws.semantics()
    got = setter.check_many(ws, [("label", rid, "flag__x", None),
                                 ("comment", rid, "sta $d020", _a(r, "draw", 6))])  # fmt: skip
    assert [i for i, _ in got] == [0, 1]
    assert ws.semantics() == before


# ---- records ------------------------------------------------------------------------------------


@needs_kickass
def test_versions_noop_flip_back_and_requeue(tmp_path: Path) -> None:
    r = _ran()
    ws = _copy(r, tmp_path)
    draw, start = f"r:{_a(r, 'draw')}", f"r:{_a(r, 'start')}"
    k1, k2, k3, k4 = ("sha256:" + c * 64 for c in "1234")
    got = routine_write.write(ws, draw_answer(r), k1, _facts(ws), draw)
    assert got["version"] == 1 and got["questions"] == 1 and got["findings"] == 1
    rec = ws.semantics()[draw]
    assert rec["status"] == "draft" and rec["label"] == "draw_start_prompt"
    assert rec["blocks"] and rec["comments"] and rec["ai"]["key"] == k1
    assert routine_write.write(ws, draw_answer(r), k1, _facts(ws), draw)["unchanged"]
    routine_write.write(ws, start_answer(r), k4, _facts(ws), start)
    # a rename only: version 2, nothing re-queued
    a2 = draw_answer(r)
    a2["label"] = "show_start_prompt"
    got = routine_write.write(ws, a2, k2, _facts(ws), draw)
    assert got["version"] == 2 and got["requeued"] == []
    assert ws.semantics()[draw]["ai"]["history"][0]["label"] == "draw_start_prompt"
    # back to the first name with nothing new: refused
    with pytest.raises(routine_write.RoutineError) as exc:
        routine_write.write(ws, draw_answer(r), k3, _facts(ws), draw)
    assert exc.value.findings[0].code == "flip_back"
    # what the place was called before it became this routine is no clash; another's name is one
    f, addr = _facts(ws), draw[2:]
    was = {f"c:{addr}": {"label": "draw_it_here"}, "r:$1234": {"label": "draw_it_there"}}
    naming.check("draw_it_here", draw, f, was)
    with pytest.raises(naming.Refused, match="already the label"):
        naming.check("draw_it_there", draw, f, was)
    # a change of meaning (a flag output stated) re-queues the caller
    a3 = draw_answer(r)
    a3["label"] = "paint_start_prompt"
    a3["header"] = a3["purpose"] + "\nMutates:\n- X: length of the prompt"
    got = routine_write.write(ws, a3, k3, _facts(ws), draw)
    assert got["requeued"] == [start]
    rows = {x["subject"]: x for x in routine_queue.state(_facts(ws), ws.semantics(), ws.root)}
    assert rows[start]["requeued"] == [draw] and not rows[start]["done"]
    logged = (ws.root / ".rc64" / "ai" / "findings.jsonl").read_text().splitlines()
    assert json.loads(logged[0])["subject"] == draw


# ---- record, verdict and replay -----------------------------------------------------------------


@needs_kickass
def test_record_replay_and_disagree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    r = _ran()
    ws = _copy(r, tmp_path)
    draw = f"r:{_a(r, 'draw')}"
    ans = tmp_path / "answer.json"
    ans.write_text(json.dumps(draw_answer(r)))
    verdict = tmp_path / "verdict.json"
    verdict.write_text(json.dumps({"verdict": "disagree", "note": "x", "conflicts": [
        {"field": "purpose", "claim": "colours the border", "cites": [draw], "why": "it does not"}
    ]}))  # fmt: skip
    tok = '{"input": 10, "output": 20}'
    rc = main(["ai", "routines", "record", draw, str(ws.root), "--answer", str(ans),
               "--verdict", str(verdict), "--tokens", tok, "--verifier-tokens", tok])  # fmt: skip
    assert rc == 1 and "recorded disagree" in capsys.readouterr().out
    rc = main(["ai", "routines", "record", draw, str(ws.root), "--answer", str(ans),
               "--tokens", tok])  # fmt: skip
    assert rc == 0, capsys.readouterr()
    log = [json.loads(x) for x in (ws.root / ".rc64/ai/calls.jsonl").read_text().splitlines()]
    assert [x["task"] for x in log] == ["routine", "routine-verify", "routine"]
    store = ws.root / ".rc64" / "ai" / "answers.jsonl"
    # replay on a fresh copy: no call, the record written from the store
    ws2 = _copy(r, tmp_path, "other")
    monkeypatch.setenv("RC64_AI_MODE", "replay")
    monkeypatch.setenv("RC64_AI_ANSWERS", str(store))
    assert main(["ai", "routines", "write", draw, str(ws2.root), "--store", str(store)]) == 0
    assert ws2.semantics()[draw]["label"] == "draw_start_prompt"
    log2 = [json.loads(x) for x in (ws2.root / ".rc64/ai/calls.jsonl").read_text().splitlines()]
    assert log2[-1]["source"] == "replay"
    start = f"r:{_a(r, 'start')}"
    assert main(["ai", "routines", "write", start, str(ws2.root), "--store", str(store)]) == 11

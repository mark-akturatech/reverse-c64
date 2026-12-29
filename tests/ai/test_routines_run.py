"""The routine pass run unattended: packet parts and pending answers,
sealed check packets, the predict reach, the settle (re-queue by hand, cycles to the architect,
the fixpoint) on the test program `digest_game`. Answers are synthetic: no model is called."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from test_routines import _a, draw_answer

from conftest import needs_kickass
from programs import Ran, run
from rc64 import show
from rc64.ai import (
    packet_files,
    plan,
    routine_checks,
    routine_packet,
    routine_queue,
    routine_write,
    settle,
)
from rc64.cli import main
from rc64.facts import Facts
from rc64.store.workspace import Workspace


def test_split_parts_join_to_the_text(tmp_path: Path) -> None:
    text = "".join(f"line {i:04d} " + "x" * 30 + "\n" for i in range(100))
    parts = packet_files.split(text, 400)
    assert "".join(parts) == text and all(len(p) <= 400 for p in parts) and len(parts) > 5
    assert packet_files.split("", 10) == [""]
    assert packet_files.split("a" * 50 + "\n", 10) == ["a" * 50 + "\n"]  # a long line stays whole
    paths = packet_files.write_parts(tmp_path / "packet.txt", text, 400)
    assert [p.name for p in paths[:3]] == ["packet.txt", "packet.2.txt", "packet.3.txt"]
    assert "continued in packet.2.txt" in paths[0].read_text()
    packet_files.write_parts(tmp_path / "packet.txt", "short\n", 400)  # old parts go
    assert not (tmp_path / "packet.2.txt").exists()


def test_pending_answer(tmp_path: Path) -> None:
    names = packet_files.names_routine
    ans = tmp_path / "answer.json"
    assert packet_files.pending_answer(ans, "k1", names("r:$1000")) is None
    packet_files.mark_pending(ans, "k1", "now")
    ans.write_text(json.dumps({"routine": "r:$1000"}))
    assert packet_files.pending_answer(ans, "k1", names("r:$1000")) == ans
    assert packet_files.pending_answer(ans, "k2", names("r:$1000")) is None  # another packet
    assert packet_files.pending_answer(ans, "k1", names("r:$2000")) is None
    ans.write_text("{half")
    assert packet_files.pending_answer(ans, "k1", names("r:$1000")) is None
    packet_files.clear_pending(ans)
    ans.write_text(json.dumps({"routine": "r:$1000"}))
    assert packet_files.pending_answer(ans, "k1", names("r:$1000")) is None


def _ws(tmp: Path) -> tuple[Ran, Workspace]:
    r = run("digest_game")
    assert r.gate == "PASS"
    dest = tmp / "quokkaprog"
    shutil.copytree(r.ws.root, dest)
    return r, Workspace(dest)


def _write(ws: Workspace, a: dict[str, Any], k: str) -> dict[str, Any]:
    return routine_write.write(ws, a, "sha256:" + k * 64, Facts.load(ws), a["routine"])


@needs_kickass
def test_whole_listing_in_parts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r, ws = _ws(tmp_path)
    draw = f"r:{_a(r, 'draw')}"
    monkeypatch.setattr(show, "CHUNK", 4)
    facts = Facts.load(ws)
    cut = show.routine(ws, r.sym("draw"), None, facts)
    whole = show.routine(ws, r.sym("draw"), "all", facts)
    assert "--part all" in cut and "--- part 1 of" in whole and "--- part 2 of" in whole
    rows = [ln for ln in whole.splitlines() if ln.startswith("  ") and ln[2:6].isalnum()]
    blocks = {b.data["start"]: b.data for b in facts.of("block")}
    rec = next(x.data for x in facts.of("routine") if x.id == draw)
    n = sum(len(blocks[b]["ins"]) for b in rec["blocks"])
    assert len(rows) >= n > 4  # every instruction
    assert "--- part 2 of" in routine_packet.build(ws, facts, draw)
    assert "--- part 2 of" in routine_checks.blind_packet(ws, facts, draw)


@needs_kickass
def test_sealed_check_packets_and_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    r, ws = _ws(tmp_path)
    monkeypatch.setenv(packet_files.SEALED_ENV, str(tmp_path / "sealed"))
    draw = f"r:{_a(r, 'draw')}"
    _write(ws, draw_answer(r), "1")
    assert main(["ai", "routines", "blind", draw, str(ws.root), "--json"]) == 0
    info = json.loads(capsys.readouterr().out)
    d = Path(info["packet"]).parent
    assert d.is_relative_to(tmp_path / "sealed") and not d.is_relative_to(ws.root)
    assert sorted(p.name for p in d.iterdir()) == ["blind-packet.txt", "blind.pending.json",
                                                   "meta.json"]  # fmt: skip
    meta = json.loads((d / "meta.json").read_text())
    assert meta["routine"] == draw and meta["check"] == "blind"
    Path(info["answer_file"]).write_text(json.dumps({"routine": draw, "label": "x"}))
    assert main(["ai", "routines", "blind", draw, str(ws.root), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["pending_answer"] == info["answer_file"]
    # the analyst's packet too
    assert main(["ai", "routines", "packet", f"r:{_a(r, 'start')}", str(ws.root), "--json"]) == 0
    info = json.loads(capsys.readouterr().out)
    assert info["packet_parts"] == [info["packet"]] and info["pending_answer"] is None


@needs_kickass
def test_predict_reach_and_returns(tmp_path: Path) -> None:
    r, ws = _ws(tmp_path)
    facts = Facts.load(ws)
    start = f"r:{_a(r, 'start')}"
    assert routine_checks.reach(facts, start)[0] == start
    assert set(routine_checks.direct(facts, start)) <= set(routine_checks.reach(facts, start))
    got = routine_checks.actual(facts, f"r:{_a(r, 'draw')}")
    assert got["returns"] is True  # an RTS back to the caller
    pred = {"routine": "x", "reads": ["cia1"], "writes": [], "rom_calls": "yes", "loops": "no",
            "returns": "no", "note": ""}  # fmt: skip
    facts_side = {"reads": [], "writes": [], "rom_calls": False, "loops": False,
                  "returns": True, "deep_reads": ["cia1"], "deep_writes": [],
                  "deep_rom": True, "open_jumps": True}  # fmt: skip
    g = routine_checks.compare_prediction(pred, facts_side)
    # a deeper callee's CIA read is no extra; a deeper ROM call and a return behind an
    # unresolved jump are not counted
    assert g["level"] == "agree" and g["not_counted"] == ["returns", "rom_calls"]
    facts_side.update(deep_reads=[], deep_rom=False, open_jumps=False)
    assert routine_checks.compare_prediction(pred, facts_side)["level"] == "differ"


def _meaning(a: dict[str, Any], verb: str, label: str) -> dict[str, Any]:
    purpose = f"{verb} the start prompt and colours the border by the game state."
    return {**a, "label": label, "purpose": purpose, "header": purpose}


@needs_kickass
def test_settle_cycle_goes_to_the_architect(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    r, ws = _ws(tmp_path)
    draw = f"r:{_a(r, 'draw')}"
    a = draw_answer(r)
    _write(ws, _meaning(a, "Draws", "draw_start_prompt"), "1")
    _write(ws, _meaning(a, "Paints", "paint_start_prompt"), "2")
    cfg = plan.load_tiers(None)
    assert draw not in [x["subject"] for x in settle.status(ws, Facts.load(ws), cfg)["left"]]
    assert main(["ai", "routines", "requeue", draw, str(ws.root), "--why",
                 "its listing was cut at 120 instructions"]) == 0  # fmt: skip
    capsys.readouterr()
    st = settle.status(ws, Facts.load(ws), cfg, only={draw})
    assert [x["subject"] for x in st["left"]] == [draw] and not st["fixpoint"]
    assert "its listing was cut" in routine_packet.build(ws, Facts.load(ws), draw)
    rec = [json.loads(x) for x in (ws.root / ".rc64/ai/answers.jsonl").read_text().splitlines()]
    assert rec[-1]["actions"][0][:3] == ["ai", "routines", "requeue"]
    with pytest.raises(routine_write.RoutineError) as exc:  # version 1's meaning, nothing new
        _write(ws, _meaning(a, "Draws", "show_start_prompt"), "3")
    assert exc.value.findings[0].code == "meaning_back"
    arch = [json.loads(x) for x in (ws.root / ".rc64/ai/architect.jsonl").read_text().splitlines()]
    assert arch[-1]["reason"] == "settle_cycle" and arch[-1]["subject"] == draw
    st = settle.status(ws, Facts.load(ws), cfg, only={draw})
    assert (
        st["fixpoint"]
        and st["cycles"]
        and draw not in routine_queue.requeued(ws.semantics(), routine_queue.read_requeue(ws.root))
    )
    assert main(["ai", "routines", "settle", str(ws.root), "--only", draw]) == 0
    assert "fixpoint" in capsys.readouterr().out


@needs_kickass
def test_settle_waits_at_a_model_not_allowed(tmp_path: Path) -> None:
    r, ws = _ws(tmp_path)
    cfg = plan.load_tiers(None)
    st = settle.status(ws, Facts.load(ws), cfg, allow={"no-such-model"})
    assert not st["left"] and st["waiting"] and st["fixpoint"]
    st = settle.status(ws, Facts.load(ws), cfg)
    assert st["left"] and settle.next_batch(st, 2) == st["order"][:2]


def test_settle_follows_the_ladder_once_asked_again(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A re-queued routine starts at its scored tier; refused since the re-queue, it climbs."""
    from rc64.ai import answers, tiers

    r, ws = _ws(tmp_path)
    draw = f"r:{_a(r, 'draw')}"
    _write(ws, draw_answer(r), "1")
    assert main(["ai", "routines", "requeue", draw, str(ws.root), "--why", "test"]) == 0
    capsys.readouterr()
    cfg = plan.load_tiers(None)
    row = settle.status(ws, Facts.load(ws), cfg, only={draw})["left"][0]
    base = row["tier"]
    for _ in range(2):
        tiers.append_jsonl(tiers.state_path(ws.root), {
            "at": answers.now() + "z", "kind": "routine", "subject": draw, "key": "k2",
            "tier": base, "outcome": "refused"})  # fmt: skip
    st = settle.status(ws, Facts.load(ws), cfg, only={draw})
    after = (st["left"] + st["waiting"] + st["given_up"])[0]
    assert after["tier"] != base


# ---- review items and partial acceptance ------------------------------------------


def test_reduced_drops_disputed_claims() -> None:
    from rc64.ai import review

    a: dict[str, Any] = {"routine": "r:$1000", "label": "draw_x", "purpose": "Draws x.",
         "header": "Draws x.\nNotes:\n- The count is never zero.\n- Keeps the border.",
         "comments": [{"at": "$1002", "text": "bad"}, {"at": "$1004", "text": "good"}],
         "blocks": [{"at": "$1006", "text": "Block."}], "cells": [{"x": 1}],
         "code_labels": [{"x": 1}], "proposals": [{"x": 1}]}  # fmt: skip
    ds: list[dict[str, Any]] = [
          {"field": "comment", "claim": "bad", "at": "$1002", "reason": "r", "cites": []},
          {"field": "header", "claim": "Notes: The count is never zero.", "at": None,
           "reason": "r", "cites": []}]  # fmt: skip
    got = review.reduced(a, ds)
    assert got and [c["at"] for c in got["comments"]] == ["$1004"] and got["blocks"]
    assert "never zero" not in got["header"] and "Keeps the border" in got["header"]
    assert got["cells"] == got["code_labels"] == got["proposals"] == []
    assert review.reduced(a, [{**ds[0], "field": "label"}]) is None  # the name disputed


@needs_kickass
def test_partial_acceptance_from_the_store(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from rc64.ai import answers, review

    r, ws = _ws(tmp_path)
    draw = f"r:{_a(r, 'draw')}"
    a = draw_answer(r)
    store = answers.Store(answers.store_path(ws.root))
    k = routine_packet.key(Facts.load(ws), draw, routine_packet.build(ws, Facts.load(ws), draw))
    store.put(answers.make("routine", draw, "p", a, outcome="disagree", tier="hard",
                           model="m", effort="high", actions=[]), "p")  # fmt: skip
    conflict = {"field": "blocks", "claim": f"{a['blocks'][0]['at']}: {a['blocks'][0]['text']}",
                "why": "it draws the score", "cites": [draw]}  # fmt: skip
    verdict = {"verdict": "disagree", "conflicts": [conflict]}
    store.put(answers.make("routine-verify", draw, "pv", verdict, outcome="accepted",
                           actions=[]), "pv")  # fmt: skip
    assert k  # (the packet exists)
    d = review.derive(ws, Facts.load(ws), store.records(), draw)
    assert d["needs_second"] and d["partial"] is None and "rule 2" in d["decision"]
    store.put(answers.make("routine-second", draw, "ps", {"routine": draw, "label":
                           "draw_start_prompt", "purpose": "Draws the prompt.", "why": "w"},
                           outcome="accepted", actions=[]), "ps")  # fmt: skip
    assert main(["ai", "routines", "review", "-w", str(ws.root)]) == 0
    assert "rules 1-3 hold" in capsys.readouterr().out
    # stored with its action, so a replay writes the partial where the live run did
    assert store.records()[-1]["actions"] == [["ai", "routines", "review"]]
    rec = ws.semantics()[draw]
    assert rec["label"] == "draw_start_prompt" and rec["ai"]["partial"]
    assert not rec.get("blocks")  # the disputed block is gone
    rej = [it for it in rec["review"] if it["kind"] == "REJECTED"]
    assert rej and rej[0]["at"] == a["blocks"][0]["at"].upper() and rej[0]["evidence"] == [draw]
    rows = {x["subject"]: x for x in routine_queue.state(Facts.load(ws), ws.semantics(), ws.root)}
    assert not rows[draw]["done"]  # still offered for a better answer
    assert "REJECTED" in (ws.root / "docs" / "REVIEW.md").read_text()
    assert "## this routine's review items" in routine_packet.build(ws, Facts.load(ws), draw)
    assert main(["analyze", str(ws.root)]) == 0  # (draft labels reach the source)
    assert main(["build", str(ws.root)]) == 0 and main(["verify", str(ws.root)]) == 0
    src = "\n".join(p.read_text() for p in ws.root.rglob("*.asm"))
    assert '// REJECTED: "' in src and "draw_start_prompt" in src
    assert main(["ai", "routines", "review", draw, "-w", str(ws.root), "--resolve",
                 rej[0]["id"], "--why", "checked: it is the score"]) == 0  # fmt: skip
    rec = ws.semantics()[draw]
    assert all(it["id"] != rej[0]["id"] for it in rec.get("review") or [])
    assert rec["review_resolved"][-1]["resolution"] == "checked: it is the score"
    assert store.records()[-1]["actions"][0][3:5] == [draw, "--resolve"]


def test_replayed_review_sees_the_store_up_to_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from rc64.ai import review

    store = tmp_path / "answers.jsonl"
    store.write_text("".join(json.dumps({"n": i}) + "\n" for i in range(5)))
    assert len(review._records(store)) == 5
    monkeypatch.setenv("RC64_AI_MODE", "replay")
    monkeypatch.setenv("RC64_AI_RECORD", "3")
    assert [r["n"] for r in review._records(store)] == [0, 1, 2]


@needs_kickass
def test_no_partial_when_the_name_is_disputed(tmp_path: Path) -> None:
    from rc64.ai import answers, review

    r, ws = _ws(tmp_path)
    draw = f"r:{_a(r, 'draw')}"
    store = answers.Store(answers.store_path(ws.root))
    store.put(answers.make("routine", draw, "p", draw_answer(r), outcome="disagree", tier="hard",
                           model="m", effort="high", actions=[]), "p")  # fmt: skip
    store.put(answers.make("routine-verify", draw, "pv", {"verdict": "disagree", "conflicts": [
        {"field": "label", "claim": "draw_start_prompt", "why": "it draws the score",
         "cites": [draw]}]}, outcome="accepted", actions=[]), "pv")  # fmt: skip
    got = review.run(ws, answers.store_path(ws.root))
    d = next(x for x in got if x["routine"] == draw)
    assert "rule 1" in d["decision"] and d["version"] is None
    rec = ws.semantics()[draw]
    assert "label" not in rec and rec["review"][0]["kind"] == "CANDIDATES"


def test_review_items_render() -> None:
    from rc64.render import prose

    sem = {"r:$1000": {"label": "draw_x", "header": "Draws x.", "blocks": {"$1004": "Block."},
                       "review": [
        {"kind": "CANDIDATES", "text": "paint_x (hard answer, refused)", "where": "name"},
        {"kind": "REJECTED", "text": "The count is never zero.", "where": "header",
         "reason": "it is zero at start", "evidence": ["ins:$1002"]},
        {"kind": "REJECTED", "text": "Restart the attack " * 8, "where": "block", "at": "$1004",
         "reason": "starts a sound", "evidence": ["ins:$1004"]}]}}  # fmt: skip
    p = prose.read(sem)
    head = p.headers[0x1000]
    assert head.splitlines()[-2] == "Review:" and "CANDIDATES" not in head
    assert "CANDIDATES: paint_x" in p.tried[0x1000]  # (the orig tree's)
    assert '- REJECTED: "The count is never zero." - it is zero at start (ins:$1002)' in head
    assert "Restart" not in head
    assert p.blocks[0x1004].startswith('REJECTED: "Restart') and p.blocks[0x1004].endswith("Block.")
    lines = prose.wrap(p.blocks[0x1004], prose.INDENT)
    assert len(lines) > 2 and all(len(x) <= prose.WIDTH for x in lines)
    assert lines[1].startswith("    //   ")  # continuation under the tag


def test_candidates_leave_out_superseded_names(tmp_path: Path) -> None:
    """A name an accepted answer gave and a later accepted answer replaced is history, not a
    review candidate; nor is a second naming of that answer. Refused names, the standing
    answer's second naming and the latest blind naming stay."""
    from types import SimpleNamespace

    from rc64.ai import answers, review, routine_checks

    root = tmp_path / "w"

    def rec(label: str, outcome: str, key: str) -> dict[str, Any]:
        r = answers.make("routine", "r:$1000", key, {"label": label}, outcome=outcome,
                         tier="low", model="m", effort="low", actions=[])  # fmt: skip
        return {**r, "key": key}

    recs = [rec("toggle_flag", "accepted", "k1"), rec("flip_bad", "refused", "k2"),
            rec("reverse_time", "accepted", "k3")]  # fmt: skip
    checks = [
        {"subject": "r:$1000", "kind": "second", "answer_key": "k1", "level": "close",
         "second": "toggle_flag_state"},
        {"subject": "r:$1000", "kind": "blind", "answer_key": "k1", "level": "close",
         "second": "toggle_and_set"},
        {"subject": "r:$1000", "kind": "second", "answer_key": "k3", "level": "close",
         "second": "reverse_flow"},
    ]  # fmt: skip
    path = routine_checks.checks_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(c) + "\n" for c in checks))

    ws: Any = SimpleNamespace(root=root)
    got = [c["text"] for c in review.candidates(ws, recs, "r:$1000", "reverse_time", {"k3"})]
    assert got == ["flip_bad (low answer, refused)", "reverse_flow (second naming, close)",
                   "toggle_and_set (blind naming, close)"]  # fmt: skip

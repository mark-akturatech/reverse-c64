"""Every branch target inside a routine is named (run-hardening 5a.2): the packet's list outside
its key, the live check, and the labels-only question for answers recorded before the rule."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_routines import draw_answer
from test_routines_run import _write, _ws

from conftest import needs_kickass
from rc64 import hooks
from rc64.ai import answers, code_labels, packet_files, routine_packet, routines
from rc64.cli import main
from rc64.facts import Facts

pytestmark = needs_kickass


def _with_targets(facts: Facts) -> str:
    return max((r.id for r in facts.of("routine")),
               key=lambda rid: len(code_labels.targets(facts, rid)))  # fmt: skip


def test_the_packet_lists_the_targets_outside_its_key(tmp_path: Path) -> None:
    _r, ws = _ws(tmp_path)
    facts = Facts.load(ws)
    rid = _with_targets(facts)
    want = code_labels.targets(facts, rid)
    assert want
    text = routine_packet.build(ws, facts, rid)
    assert code_labels.START in text and " ".join(want) in text
    keyed = routine_packet.keyed(text)
    assert code_labels.START not in keyed and code_labels.HOW not in keyed
    # (the key is the one a packet without the section has)
    cut = "\n".join(code_labels.section(facts, rid)) + "\n"
    assert routine_packet.keyed(text.replace(cut, "")) == keyed


def test_a_missing_or_empty_name_is_refused_live(tmp_path: Path) -> None:
    _r, ws = _ws(tmp_path)
    facts = Facts.load(ws)
    rid = _with_targets(facts)
    want = code_labels.targets(facts, rid)
    a = {"code_labels": [{"at": want[0], "name": "wait_for_fire"}]}
    left = code_labels.missing(a, facts, rid)
    assert bool(left) == (len(want) > 1) and all(f.code == "code_label_missing" for f in left)
    (none,) = code_labels.missing({"code_labels": []}, facts, rid)
    assert all(x in none.detail for x in want)
    rows = [{"at": want[0], "name": n} for n in ("loop", "skip_2", "check_0810", "next_voice")]
    assert [f.path for f in code_labels.plain(rows)] == [f"code_labels[{i}]" for i in range(3)]


def test_labels_question_names_what_an_answer_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    r, ws = _ws(tmp_path)
    monkeypatch.setenv(packet_files.SEALED_ENV, str(tmp_path / "sealed"))
    a = {**draw_answer(r), "code_labels": []}
    rid = a["routine"]
    facts = Facts.load(ws)
    want = code_labels.targets(facts, rid)
    assert want, "draw needs a branch target"
    assert "code_label_missing" in [f.code for f in code_labels.live(a, facts, ws, rid)]
    assert "code_label_missing" not in [f.code for f in routines.check(a, facts, ws, rid)]
    _write(ws, a, "1")  # (an answer recorded before the rule stands)
    cmd = ["ai", "routines", "labels", rid, str(ws.root)]
    assert main([*cmd[:3], "--list", str(ws.root), "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == [{"routine": rid, "targets": len(want)}]
    assert main([*cmd, "--json"]) == 0
    info = json.loads(capsys.readouterr().out)
    assert info["answer"] == "ask" and info["targets"] == want
    packet = Path(info["packet"]).read_text()
    assert a["label"] in packet and want[0] in packet
    afile = Path(info["answer_file"])
    afile.write_text(json.dumps({"routine": rid, "code_labels": []}))
    why = hooks.post_tool({"tool_input": {"file_path": str(afile)}})
    assert why is not None and "code_label_missing" in why["reason"]
    good = {"routine": rid, "code_labels": [{"at": x, "name": f"draw_step_{'abcdefgh'[i]}"}
                                            for i, x in enumerate(want)]}  # fmt: skip
    afile.write_text(json.dumps(good))
    assert hooks.post_tool({"tool_input": {"file_path": str(afile)}}) is None
    tok = json.dumps({"input": 1, "output": 2, "cache_read": 0})
    assert main([*cmd, "--answer", str(afile), "--tokens", tok]) == 0
    sem = ws.semantics()
    assert sem[f"l:{want[0]}"]["label"] == "draw_step_a"
    capsys.readouterr()
    # replayed on a fresh copy of the answered state, with no call
    other = tmp_path / "again"
    _r2, ws2 = _ws(other)
    _write(ws2, a, "1")
    monkeypatch.setenv("RC64_AI_ANSWERS", str(answers.store_path(ws.root)))
    monkeypatch.setenv("RC64_AI_MODE", "replay")
    (rec,) = answers.Store(answers.store_path(ws.root)).records()
    assert rec["actions"] == [["ai", "routines", "labels", rid, "--write"]]
    assert main([*rec["actions"][0], str(ws2.root)]) == 0
    assert ws2.semantics()[f"l:{want[0]}"]["label"] == "draw_step_a"

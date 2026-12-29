"""Recorded answers, the answer cache and replay, on the synthetic answers in
tests/data/ai_bench/."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from rc64.ai import answers
from rc64.cli import main

DATA = Path(__file__).resolve().parents[1] / "data" / "ai_bench"


def _packets() -> list[dict[str, str]]:
    return [json.loads(ln) for ln in (DATA / "packets.jsonl").read_text().splitlines()]


def _store(tmp_path: Path) -> Path:
    p = tmp_path / "answers.jsonl"
    shutil.copy(DATA / "answers.jsonl", p)
    return p


def test_key_is_stable_and_follows_every_part() -> None:
    k = answers.key("routine-analyst", "lda #$00\n", "v1")
    assert k == answers.key("routine-analyst", "lda #$00\n", "v1")
    assert k.startswith("sha256:") and len(k) == 71
    others = {
        answers.key("routine-analyst", "lda #$01\n", "v1"),
        answers.key("routine-analyst", "lda #$00", "v1"),  # no trailing newline
        answers.key("data-labeller", "lda #$00\n", "v1"),
        answers.key("routine-analyst", "lda #$00\n", "v2"),
    }
    assert k not in others and len(others) == 4


def test_recorded_keys_match_their_packets() -> None:
    recs = answers.Store(DATA / "answers.jsonl").records()
    for p, r in zip(_packets(), recs, strict=True):
        answers.check(r, p["packet"])


def test_last_record_for_a_key_wins(tmp_path: Path) -> None:
    s = answers.Store(tmp_path / "a.jsonl")
    p = _packets()[0]
    s.put(answers.make(p["task"], p["subject"], p["packet"], {"name": "one"}), p["packet"])
    s.put(answers.make(p["task"], p["subject"], p["packet"], {"name": "two"}), p["packet"])
    k = answers.key(p["task"], p["packet"])
    got = s.get(k)
    assert got is not None and got["answer"] == {"name": "two"}
    assert len(s.records()) == 2


def test_record_refuses_a_bad_record(tmp_path: Path) -> None:
    s = answers.Store(tmp_path / "a.jsonl")
    p = _packets()[0]
    rec = answers.make(p["task"], p["subject"], p["packet"], {})
    with pytest.raises(answers.AnswerError, match="not the packet's"):
        s.put(rec, "another packet")
    bad = {k: v for k, v in rec.items() if k != "outcome"}
    with pytest.raises(answers.AnswerError, match="missing field"):
        s.put(bad)
    with pytest.raises(answers.AnswerError, match="sha256"):
        s.put({**rec, "key": "sha256:xyz"})
    with pytest.raises(answers.AnswerError, match="actions"):
        s.put({**rec, "actions": [["set", 3]]})
    assert not (tmp_path / "a.jsonl").exists()


def test_batch_asks_only_about_the_changed_packet(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _store(tmp_path)
    ps = _packets()
    ps[1] = {**ps[1], "packet": ps[1]["packet"].replace("bpl", "bne")}
    batch = tmp_path / "batch.jsonl"
    batch.write_text("".join(json.dumps(p) + "\n" for p in ps))
    assert main(["ai", "lookup", "--store", str(store), "--batch", str(batch)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert [ln.split()[1] for ln in out[:3]] == ["hit", "ask", "hit"]
    assert out[-1].startswith("3 packets: 2 hit, 1 to ask")


def test_lookup_modes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _store(tmp_path)
    p = _packets()[0]
    pf = tmp_path / "p.txt"
    pf.write_text(p["packet"])
    base = ["ai", "lookup", "--store", str(store), "--task", p["task"], "--packet", str(pf)]
    base += ["--prompt-version", p["prompt_version"], "--subject", p["subject"]]
    assert main(base) == 0
    assert json.loads(capsys.readouterr().out)["answer"] == {"name": "clear_screen"}
    monkeypatch.setenv("RC64_AI_MODE", "refresh")
    assert main(base) == 10  # refresh: re-ask on purpose
    pf.write_text(p["packet"] + "changed\n")
    monkeypatch.setenv("RC64_AI_MODE", "replay")
    capsys.readouterr()
    assert main(base) == 11  # replay never leads to a call
    err = capsys.readouterr()
    assert "r:$0815" in err.err and err.out == ""
    monkeypatch.setenv("RC64_AI_MODE", "live")
    assert main(base) == 10


def test_record_through_the_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pf = tmp_path / "p.txt"
    pf.write_text("routine r:$1000\n  rts\n")
    monkeypatch.setenv("RC64_AI_ANSWERS", str(tmp_path / "s.jsonl"))
    args = ["ai", "record", "--task", "routine-analyst", "--subject", "r:$1000"]
    args += ["--packet", str(pf), "--answer", '{"name": "nothing"}', "--tier", "trivial"]
    args += ["--actions", '[["set", "label", "r:$1000", "do_nothing"]]']
    assert main(args) == 0
    (rec,) = answers.Store(tmp_path / "s.jsonl").records()
    assert rec["tier"] == "trivial" and rec["actions"][0][-1] == "do_nothing"
    assert main([*args[:-2], "--actions", '"set"']) == 1  # actions must be lists
    assert main(["ai", "key", "--task", "routine-analyst", "--packet", str(pf)]) == 0

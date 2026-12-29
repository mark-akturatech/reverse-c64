"""The call log, token usage from transcripts and the cost report, on a synthetic
Claude Code transcript in tests/data/ai_bench/claude/."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rc64.ai import calls, transcripts
from rc64.cli import main

DATA = Path(__file__).resolve().parents[1] / "data" / "ai_bench"
CONFIG = DATA / "claude"


def test_usage_counts_each_message_once() -> None:
    u = transcripts.usage(transcripts.find_agent("a0test", CONFIG / "projects"))
    assert u["messages"] == 2
    assert u["tokens"] == {"input": 5, "output": 150, "cache_read": 2500, "cache_creation": 500}
    assert u["models"] == {"claude-opus-5-5": 2} and u["efforts"] == {"high": 2}
    assert u["description"] == "name r:$0815" and u["agent_type"] == "routine-analyst"


def test_agent_found_through_the_config_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(CONFIG))
    assert transcripts.find_agent("agent-a0test").name == "agent-a0test.jsonl"
    with pytest.raises(transcripts.TranscriptError):
        transcripts.find_agent("nope")


def test_claude_p_result() -> None:
    u = transcripts.result_usage(DATA / "claude_p_result.json")
    assert u["tokens"] == {"input": 10, "output": 5, "cache_read": 7, "cache_creation": 0}


def test_cache_hit_costs_nothing() -> None:
    e = calls.entry("t", "r:$1000", tokens={"input": 9, "output": 9}, source="cache")
    assert set(e["tokens"].values()) == {0}
    with pytest.raises(ValueError):
        calls.entry("t", "r:$1000", source="maybe")


def test_log_and_report_two_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(CONFIG))
    log = tmp_path / "calls.jsonl"
    base = ["ai", "log", "--log", str(log), "--task", "routine-analyst"]
    assert main([*base, "--subject", "r:$0815", "--run", "r1", "--tier", "low", "--model",
                 "opus", "--agent", "a0test"]) == 0  # fmt: skip
    assert main([*base, "--subject", "r:$0820", "--run", "r1", "--source", "cache"]) == 0
    tok = '{"input": 1, "output": 2}'
    assert main([*base, "--subject", "r:$0820", "--run", "r2", "--tier", "hard", "--model",
                 "opus", "--tokens", tok, "--outcome", "refused"]) == 0  # fmt: skip
    rows = calls.read(log)
    assert rows[0]["tokens"]["output"] == 150  # filled from the transcript
    rep = calls.report(rows)
    assert set(rep) == {"r1", "r2"}
    assert rep["r1"]["by_source"] == {"live": 1, "cache": 1}
    assert rep["r1"]["live"]["low / opus / -"]["tokens"]["cache_read"] == 2500
    capsys.readouterr()
    assert main(["ai", "cost", "--log", str(log), "--run", "r2"]) == 0
    out = capsys.readouterr().out
    assert "run r2: 1 calls" in out and "run r1" not in out and "refused 1" in out
    assert main(["ai", "cost", "--log", str(tmp_path / "none.jsonl")]) == 0
    assert "no model calls logged" in capsys.readouterr().out


def test_tokens_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["ai", "tokens", "--result", str(DATA / "claude_p_result.json")]) == 0
    assert json.loads(capsys.readouterr().out)["tokens"]["input"] == 10
    assert main(["ai", "tokens"]) == 2


def test_kb_lookups_through_wrappers(tmp_path: Path) -> None:
    def use(cmd: str) -> str:
        return json.dumps({"message": {"content": [
            {"type": "tool_use", "name": "Bash", "input": {"command": cmd}}]}})  # fmt: skip

    f = tmp_path / "agent-a1.jsonl"
    f.write_text("\n".join([
        use("cd ws && uv run --project /r rc64 kb addr '$D016' | head"),
        use("r(){ uv run rc64 \"$@\"; }; r kb decode D016 18 2>&1; r show routine '$0810'"),
        use("$R kb topic sprite-multiplexing; $R kb snippet a/b"),
        use("grep kb notes.txt"),
    ]))  # fmt: skip
    assert transcripts.kb_lookups(f) == [
        "rc64 kb addr '$D016'",
        "rc64 kb decode D016 18",
        "rc64 kb topic sprite-multiplexing",
        "rc64 kb snippet a/b",
    ]

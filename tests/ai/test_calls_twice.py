"""An agent that corrected its answer is not counted twice."""

from pathlib import Path

from rc64.ai import calls


def test_a_later_line_of_the_same_agent_counts_only_what_came_after(tmp_path: Path) -> None:
    log = tmp_path / "calls.jsonl"
    for agent, out in (("a", 100), ("b", 7), ("a", 130)):
        tokens = {"input": 1, "output": out, "cache_read": 0, "cache_creation": 0}
        calls.append(log, calls.entry("t", "s", agent=agent, tokens=tokens))
    kept = log.read_bytes()
    assert [c["tokens"]["output"] for c in calls.read(log)] == [100, 7, 30]
    assert log.read_bytes() == kept

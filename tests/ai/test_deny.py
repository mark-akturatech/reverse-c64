"""The bench deny list: patterns, URLs in answers and transcripts, and
research's `denied_source`. No model or web call."""

from __future__ import annotations

import json
from pathlib import Path

from test_research import _ran, _ws, good

from conftest import needs_kickass
from rc64.ai import deny, research, research_packet

PATS = ["github.com/someone/reference-repo", "reference.example"]


def test_patterns_match_host_and_path() -> None:
    assert deny.denied("https://github.com/someone/reference-repo", PATS)
    assert deny.denied("https://www.GitHub.com/someone/reference-repo/blob/main/x.asm", PATS)
    assert deny.denied("http://github.com/someone/reference-repo.git", PATS)
    assert deny.denied("https://docs.reference.example/page", PATS)
    assert deny.denied("https://github.com/someone/reference-repository", PATS) is None
    assert deny.denied("https://github.com/someone/other", PATS) is None


def test_load_urls_and_transcript(tmp_path: Path) -> None:
    assert deny.load(tmp_path) == []
    p = deny.path(tmp_path)
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps({"deny": ["GitHub.com/Someone/Reference-Repo/"]}))
    assert deny.load(tmp_path) == ["github.com/someone/reference-repo"]
    assert deny.urls_in({"a": ["see https://x.org/a.", {"b": "http://y.net/p?q=1"}]}) == [
        "https://x.org/a",
        "http://y.net/p?q=1",
    ]
    t = tmp_path / "agent-1.jsonl"
    use = {"type": "tool_use", "name": "WebFetch", "input": {"url": "https://reference.example"}}
    t.write_text(json.dumps({"type": "assistant", "message": {"content": [use]}}) + "\nnot json\n")
    assert deny.fetched(t) == ["https://reference.example"]


@needs_kickass
def test_research_refuses_a_denied_source(tmp_path: Path) -> None:
    ws = _ws(_ran(), tmp_path, "w")
    a = good()
    ov = research_packet.overview(ws)
    assert research.check(a, ov, PATS) == []
    a["sources"][0]["url"] = "https://github.com/someone/reference-repo/blob/main/README.md"
    assert {f.code for f in research.check(a, ov, PATS)} == {"denied_source"}

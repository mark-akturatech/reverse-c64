"""The research carry: a moved brief keeps its research while the
identification (basis, title, author, publisher, year, strings cited) stands. No model or web
call is made."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from test_overview import answer as overview_answer
from test_research import _ran, _ws, good

from conftest import needs_kickass
from rc64.ai import answers, overview_write, research_carry, research_packet
from rc64.cli import main
from rc64.store.workspace import Workspace

pytestmark = needs_kickass


def _reword(ws: Workspace, title: str = "Press Fire") -> None:
    """The overview written again with another summary (and, when asked, another title)."""
    a = overview_answer(_ran())
    a["identification"].update(status="identified", title=title, author="Ann Coder",
                               year="1985", alternatives=[])  # fmt: skip
    a["sketch"]["summary"] = "A reworded summary of the same program, from the architect."
    overview_write.write(ws, a, "sha256:" + "b" * 64)


def _packet(ws: Workspace, capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    capsys.readouterr()
    assert main(["ai", "research", "packet", str(ws.root), "--json"]) == 0
    got: dict[str, Any] = json.loads(capsys.readouterr().out)
    return got


def _recorded(ws: Workspace, tmp: Path) -> answers.Store:
    (tmp / "good.json").write_text(json.dumps(good()))
    assert main(["ai", "research", "record", str(ws.root), "--answer", str(tmp / "good.json"),
                 "--tokens", '{"input": 100, "output": 20}']) == 0  # fmt: skip
    return answers.Store(ws.dir / "ai" / "answers.jsonl")


def test_identity_ignores_wording_and_fact_ids() -> None:
    brief = "\n".join([
        "Basis: identified (from the program's own text and screens).", "",
        "## Identification", "", "- title: Press Fire", "- author: Ann Coder",
        "- publisher: unknown", "- year: 1985", "- kind: game", "",
        "## The program's own strings the overview cites", "",
        "- text_value:$0900: 'PRESS FIRE'", "- text_value:$0A00: 'BY ANN'", "",
        "## The overview's picture of the program (to judge a match)", "", "- summary: one",
    ])  # fmt: skip
    moved = brief.replace("$0900", "$0910").replace("summary: one", "summary: two")
    assert research_carry.identity(brief) == research_carry.identity(moved)
    got = research_carry.identity(brief)
    assert got["basis"] == "identified" and got["title"] == "Press Fire"
    assert got["strings"] == ["'BY ANN'", "'PRESS FIRE'"]
    assert research_carry.identity(brief.replace("1985", "1986")) != got
    assert research_carry.identity(brief.replace("'BY ANN'", "'BY BOB'")) != got
    assert research_carry.identity(brief.replace("Basis: identified", "Basis: guess.")) != got


def test_reworded_overview_carries_the_research(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ws = _ws(_ran(), tmp_path, "w")
    store = _recorded(ws, tmp_path)
    first = store.records()[-1]["key"]
    _reword(ws)
    info = _packet(ws, capsys)
    assert info["answer"] == "hit" and info["key"] != first
    assert info["carried"]["from"] == first and info["carried"]["decision"] == "carry"
    last = store.records()[-1]
    assert last["source"] == "carried" and last["key"] == info["key"]
    assert last["answer"] == good()
    # write takes it from the store as any hit, and the search date stays the original's
    assert main(["ai", "research", "write", str(ws.root)]) == 0
    assert info["searched"] == "2026-12-12"
    # a second packet finds the carried record, nothing more is stored
    n = len(store.records())
    assert _packet(ws, capsys)["answer"] == "hit" and len(store.records()) == n


def test_new_title_asks(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ws = _ws(_ran(), tmp_path, "w")
    store = _recorded(ws, tmp_path)
    _reword(ws, title="Press Start")
    n = len(store.records())
    assert _packet(ws, capsys)["answer"] == "ask"
    assert len(store.records()) == n


def test_no_archived_brief_asks(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ws = _ws(_ran(), tmp_path, "w")
    store = _recorded(ws, tmp_path)
    for f in (ws.dir / "ai" / "packets").glob("*.txt.gz"):
        f.unlink()
    _reword(ws)
    n = len(store.records())
    assert _packet(ws, capsys)["answer"] == "ask"
    assert len(store.records()) == n


def test_record_archives_the_brief(tmp_path: Path) -> None:
    ws = _ws(_ran(), tmp_path, "w")
    store = _recorded(ws, tmp_path)
    k = store.records()[-1]["key"]
    from rc64.ai import packet_archive  # noqa: PLC0415

    assert packet_archive.load(ws.root, k) == research_packet.build(ws)

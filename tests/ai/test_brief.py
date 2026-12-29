"""The program brief: packet, checks, versions, and the routine key
leaving the brief out. On `digest_game` with a synthetic overview; no model is called."""

from __future__ import annotations

import copy
import shutil
from pathlib import Path
from typing import Any

import pytest
from test_overview import answer as overview_answer

from conftest import needs_kickass
from programs import Ran, run
from rc64.ai import brief, overview_write, plan, routine_packet
from rc64.facts import Facts
from rc64.store.workspace import Workspace


def _ws(tmp: Path) -> tuple[Ran, Workspace]:
    r = run("digest_game")
    dest = tmp / "w"
    shutil.copytree(r.ws.root, dest)
    ws = Workspace(dest)
    overview_write.write(ws, overview_answer(r), "sha256:" + "a" * 64, Facts.load(ws))
    return r, ws


def good(r: Ran) -> dict[str, Any]:
    start = f"r:${r.sym('start'):04X}"
    return {
        "lines": [
            {"section": "what", "text": "A small raster-split game that waits for fire.",
             "basis": "facts", "cites": ["overview"]},
            {"section": "vocabulary", "text": "Fire: the joystick button that starts play.",
             "basis": "facts", "cites": ["terminology"]},
            {"section": "structure", "text": "The main loop waits for the frame flag.",
             "basis": "facts", "cites": ["overview", start]},
        ],
        "note": "No research.",
    }  # fmt: skip


@needs_kickass
def test_packet_plan_and_a_good_answer(tmp_path: Path) -> None:
    r, ws = _ws(tmp_path)
    facts = Facts.load(ws)
    text = brief.packet(ws, facts)
    assert text == brief.packet(ws, facts) and "w/" not in text and "## program digest" in text
    rows = plan.build(ws, plan.load_tiers(), ["brief"], facts)
    assert [x["subject"] for x in rows] == ["program"] and rows[0]["agent"] == "program-brief"
    assert brief.check(good(r), ws, facts) == []


@needs_kickass
@pytest.mark.parametrize(
    ("code", "edit"),
    [
        ("unknown_cite", lambda a: a["lines"][0]["cites"].append("r:$FFF0")),
        ("unknown_cite", lambda a: a["lines"][0]["cites"].append("research:0")),
        ("no_cite", lambda a: a["lines"][0].update(cites=[])),
        ("lead_unsourced", lambda a: a["lines"][0].update(basis="lead")),
        ("term_unknown", lambda a: a["lines"][1].update(text="Trigger: the button")),
        ("markup", lambda a: a["lines"][0].update(text="a `b`")),
        ("schema", lambda a: a["lines"][0].update(section="other")),
    ],
)
def test_refusals(tmp_path: Path, code: str, edit: Any) -> None:
    r, ws = _ws(tmp_path)
    a = copy.deepcopy(good(r))
    edit(a)
    assert code in {f.code for f in brief.check(a, ws, Facts.load(ws))}


@needs_kickass
def test_versions_and_the_routine_key_leaves_the_brief_out(tmp_path: Path) -> None:
    r, ws = _ws(tmp_path)
    draw = f"r:${r.sym('draw'):04X}"

    def key() -> str:
        full = routine_packet.build(ws, Facts.load(ws), draw)
        return routine_packet.key(Facts.load(ws), draw, full)

    before = key()
    v1 = brief.write(ws, good(r), "sha256:" + "1" * 64, Facts.load(ws))
    assert v1["version"] == 1 and brief.brief_path(ws).is_file()
    full = routine_packet.build(ws, Facts.load(ws), draw)
    assert "## program brief (draft version 1" in full and "waits for the frame flag" in full
    assert key() == before  # a brief revision re-asks no routine
    a2 = good(r)
    a2["lines"][0]["text"] = "A small game."
    v2 = brief.write(ws, a2, "sha256:" + "2" * 64, Facts.load(ws))
    assert v2["version"] == 2 and v2["history"][0]["version"] == 1
    assert brief.write(ws, a2, "sha256:" + "2" * 64, Facts.load(ws))["version"] == 2
    assert routine_packet.brief_version(Facts.load(ws).semantics) == 2


def test_the_routine_key_leaves_the_overview_out_but_keeps_its_own_lines(tmp_path: Path) -> None:
    """The whole-program overview text is outside the routine and variable keys;
    the subsystem lines that name the routine stay inside."""
    r, ws = _ws(tmp_path)
    draw = f"r:${r.sym('draw'):04X}"

    def key() -> str:
        full = routine_packet.build(ws, Facts.load(ws), draw)
        return routine_packet.key(Facts.load(ws), draw, full)

    def set_overview(summary: str, routines: list[str]) -> None:
        sem = ws.semantics()
        sem.setdefault("_program", {})["overview"] = {
            "version": 1 if "overview" not in sem["_program"] else 2,
            "identification": {"status": "identified", "title": "Demo"},
            "sketch": {"summary": summary, "phases": [{"name": "play"}],
                       "subsystems": [{"name": "drawing", "claim": "draws", "routines": routines}]},
        }  # fmt: skip
        ws.write_json(ws.semantics_path, sem, "semantics")

    set_overview("A small game.", [])
    before = key()
    full = routine_packet.build(ws, Facts.load(ws), draw)
    assert "summary: A small game." in full
    set_overview("Another summary.", [])
    assert key() == before  # the overview's general text re-asks no routine
    set_overview("Another summary.", [draw])
    assert key() != before  # what the overview says about this routine is in its key

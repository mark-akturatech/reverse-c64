"""The routine library on two test programs that share routines
(`library_one`, `library_two`). Answers are synthetic: no model is called."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64.ai import library, routine_checks, routine_packet, routines, triage
from rc64.ai.library_match import Index, Shape, shapes
from rc64.cli import main
from rc64.facts import Facts
from rc64.store.workspace import Workspace


def _ws(name: str, tmp: Path) -> tuple[Ran, Workspace]:
    r = run(name)
    assert r.gate == "PASS"
    dest = tmp / name
    shutil.copytree(r.ws.root, dest)
    return r, Workspace(dest)


def _rid(r: Ran, sym: str) -> str:
    return f"r:${r.sym(sym):04X}"


NAMES = {
    "print": ("print_message", "Copies the zero-ended message to the top screen row."),
    "score": ("add_ten_to_score", "Adds ten to the BCD score and shows its two digits."),
    "volume": ("set_full_volume", "Turns the SID volume up and sets voice 1's envelope."),
    "tiny": ("black_border", "Makes the border black."),
}


def _named(r: Ran, ws: Workspace, **over: Any) -> Facts:
    """The facts with labels for the four shared routines, as a finished program has them."""
    facts = Facts.load(ws)
    sem: dict[str, Any] = {}
    for sym, (label, purpose) in NAMES.items():
        claims = [{"claim": f"{label} claim", "cites": [_rid(r, sym)]}]
        sem[_rid(r, sym)] = {"label": label, "purpose": purpose, "header": purpose,
                             "status": "draft", "ai": {"claims": claims}}  # fmt: skip
    for sym, rec in over.items():
        sem[_rid(r, sym)] = {**sem.get(_rid(r, sym), {}), **rec}
    return facts.with_semantics(sem)


@pytest.fixture
def pair(tmp_path: Path) -> tuple[Ran, Workspace, Ran, Workspace]:
    if shutil.which("kickass") is None:
        pytest.skip("KickAssembler not installed")
    r1, w1 = _ws("library_one", tmp_path)
    r2, w2 = _ws("library_two", tmp_path)
    return r1, w1, r2, w2


def _built(r1: Ran, w1: Workspace, **over: Any) -> dict[str, Any]:
    doc = library.empty()
    library.add(doc, w1, _named(r1, w1, **over))
    return doc


# ---- the document and what enters -------------------------------------------------------------


@needs_kickass
def test_entries_hold_shapes_and_names_only(pair: Any) -> None:
    r1, w1, _r2, _w2 = pair
    doc = _built(r1, w1)
    by = {e["source"]["routine"]: e for e in doc["entries"]}
    e = by[_rid(r1, "print")]
    assert e["label"] == "print_message" and e["authority"] == "inferred"
    assert e["claims"] == ["print_message claim"]  # (texts only: the cites are dropped)
    prg = r1.prg
    blob = json.dumps(doc)
    assert "$0400" not in blob and "lda" not in blob and "msg" not in blob
    assert prg.hex()[8:24] not in blob
    assert set(e) >= {"shape", "loose", "length", "windows", "callees", "basis", "votes"}


@needs_kickass
def test_add_twice_is_the_same_bytes(pair: Any) -> None:
    r1, w1, _r2, _w2 = pair
    doc = _built(r1, w1)
    once = library.dumps(doc)
    library.add(doc, w1, _named(r1, w1))
    assert library.dumps(doc) == once


@needs_kickass
def test_short_and_disputed_routines_stay_out(pair: Any, tmp_path: Path) -> None:
    r1, w1, _r2, _w2 = pair
    (w1.root / ".rc64" / "ai").mkdir(parents=True, exist_ok=True)
    rows = [{"kind": "second", "subject": _rid(r1, "volume"), "level": "same"},
            {"kind": "second", "subject": _rid(r1, "volume"), "level": "differ"}]  # fmt: skip
    (w1.root / ".rc64" / "ai" / "checks.jsonl").write_text(
        "".join(json.dumps(x) + "\n" for x in rows)
    )
    doc = library.empty()
    rep = library.add(doc, w1, _named(r1, w1, score={"ai": {"partial": True}}))
    assert rep["left_out"][_rid(r1, "tiny")] == "shorter than 4 instructions"
    assert rep["left_out"][_rid(r1, "volume")] == "second naming differs"
    assert rep["left_out"][_rid(r1, "score")] == "partial answer"
    assert {e["source"]["routine"] for e in doc["entries"]} == {_rid(r1, "print")}


@needs_kickass
def test_a_rename_keeps_history_and_a_lost_routine_is_retired(pair: Any) -> None:
    r1, w1, _r2, _w2 = pair
    doc = _built(r1, w1)
    rep = library.add(doc, w1, _named(r1, w1, print={"label": "show_message"},
                                      score={"label": None}))  # fmt: skip
    by = {e["source"]["routine"]: e for e in doc["entries"]}
    assert by[_rid(r1, "print")]["label"] == "show_message"
    assert by[_rid(r1, "print")]["history"][0]["label"] == "print_message"
    assert by[_rid(r1, "score")]["status"] == "retired"
    assert rep["changed"] and rep["retired"]


@needs_kickass
def test_entries_hold_todays_names_and_no_tool_name(pair: Any) -> None:
    r1, w1, _r2, _w2 = pair
    facts = Facts.load(w1)
    tool = {sym: facts.labels()[r1.sym(sym)] for sym in ("tiny", "msg", "total")}
    assert tool["tiny"].startswith("sub_") and tool["msg"] != "msg" and tool["total"] != "total"
    rec = {"header": "Copies the message.\nRequires:\n- " + tool["total"] + ": the score\n"
                     f"Notes:\n- {tool['tiny']} runs after it.\n- It reads {tool['msg']},\n"
                     "  one byte at a time.\n- It stops at zero.",
           "ai": {"claims": [{"claim": f"{tool['tiny']} is called next.", "cites": []},
                             {"claim": f"It reads {tool['msg']}.", "cites": []},
                             {"claim": "It reads dat_table_bf16.", "cites": []}]}}  # fmt: skip
    doc = library.empty()
    score = {"purpose": f"Adds ten to {tool['total']}."}
    rep = library.add(doc, w1, _named(r1, w1, print=rec, score=score))
    by = {e["source"]["routine"]: e for e in doc["entries"]}
    e = by[_rid(r1, "print")]
    assert e["header"] == ("Copies the message.\nNotes:\n- black_border runs after it.\n"
                           "- It stops at zero.")  # fmt: skip
    assert e["claims"] == ["black_border is called next."]  # (named since: today's name)
    assert e["left_out"] == {"purpose": 0, "header": 2, "claims": 2}
    assert by[_rid(r1, "score")]["purpose"] is None
    assert rep["text_left_out"] == {"purpose": 1, "header": 2, "claims": 2}
    blob = library.dumps(doc)
    assert not any(t in blob for t in (*tool.values(), "dat_table_bf16"))


@needs_kickass
def test_a_tool_name_is_no_label(pair: Any) -> None:
    r1, w1, _r2, _w2 = pair
    doc = library.empty()
    rep = library.add(doc, w1, _named(r1, w1, print={"label": "sub_1234"}))
    assert rep["left_out"][_rid(r1, "print")] == "label is a tool's name"


# ---- matching ---------------------------------------------------------------------------------


@needs_kickass
def test_grades_across_programs(pair: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    r1, w1, r2, w2 = pair
    doc = _built(r1, w1)
    path = w1.root.parent / "lib.json"
    library.save(path, doc)
    monkeypatch.delenv("RC64_LIBRARY")  # (the pin, as a bench copy has it)
    monkeypatch.setenv("XDG_DATA_HOME", str(w1.root.parent / "xdg"))
    library.pin(w2.root, str(path))
    facts = Facts.load(w2)
    got = {sym: library.leads(w2, facts, _rid(r2, sym)) for sym in
           ("print", "score", "volume", "tiny", "other")}  # fmt: skip
    assert [(x.grade, x.entry["label"]) for x in got["print"]] == [("exact", "print_message")]
    assert [x.grade for x in got["score"]] == ["near"] and 0.6 <= got["score"][0].share < 1
    assert got["volume"] == [] and got["tiny"] == [] and got["other"] == []
    # a program never gets its own entries
    assert library.leads(w1, Facts.load(w1), _rid(r1, "print")) == []


def test_callees_decide_exact_or_shape() -> None:
    e = {
        "id": "lib:aaaaaaaa:1000",
        "shape": "h",
        "loose": "l",
        "length": 6,
        "windows": ["w"],
        "callees": ["c1"],
        "status": "active",
        "label": "x",
        "source": {"program": "p1"},
    }
    idx = Index([e])
    same = Shape("r:$2000", "h", "l", 6, frozenset({"w"}), ("c1",))
    other = Shape("r:$2000", "h", "l", 6, frozenset({"w"}), ("c2",))
    assert idx.match(same, "p2")[0].grade == "exact"
    assert idx.match(other, "p2")[0].grade == "shape"
    assert idx.match(same, "p1") == []
    assert Index([{**e, "status": "retired"}]).match(same, "p2") == []


def test_off_and_resolution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lib = tmp_path / "lib.json"
    lib.write_text(library.dumps(library.empty()))
    ws_root = tmp_path / "ws"
    library.pin(ws_root, str(lib))
    assert library.resolve(ws_root) is None  # conftest: RC64_LIBRARY=off wins over the pin
    monkeypatch.delenv("RC64_LIBRARY")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    assert library.resolve(ws_root) == lib.resolve()
    assert library.resolve(tmp_path / "other") is None  # no pin, no default file
    library.pin(ws_root, "off")
    assert library.resolve(ws_root) is None


# ---- the packet, citations, name twice, triage --------------------------------------------------


def _answer(rid: str, cites: list[str]) -> dict[str, Any]:
    return {
        "routine": rid,
        "label": "print_text",
        "purpose": "Copies the text to the screen.",
        "header": "Copies the text to the screen.",
        "comments": [],
        "blocks": [],
        "code_labels": [],
        "cells": [],
        "open_questions": [],
        "proposals": [],
        "findings": [],
        "evidence": [{"claim": "Copies bytes to the screen until a zero.", "cites": cites}],
    }


@needs_kickass
def test_a_lead_reaches_packet_and_key_and_is_checked(
    pair: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    r1, w1, r2, w2 = pair
    rid, other = _rid(r2, "print"), _rid(r2, "other")
    facts = Facts.load(w2)
    before = {x: routine_packet.build(w2, facts, x) for x in (rid, other)}
    keys = {x: routine_packet.key(facts, x, before[x]) for x in (rid, other)}
    path = w1.root.parent / "lib.json"
    library.save(path, _built(r1, w1))
    monkeypatch.setenv("RC64_LIBRARY", str(path))
    facts = Facts.load(w2)
    full = routine_packet.build(w2, facts, rid)
    lid = library.leads(w2, facts, rid)[0].id
    assert f"[{lid}] exact" in full and "label: print_message" in full
    assert routine_packet.keyed(full) == routine_packet.keyed(before[rid])
    kt = routine_packet.key_text(facts, rid, full)
    assert "## library leads" in kt and lid in kt and "print_message" not in kt
    assert routine_packet.key(facts, rid, full) != keys[rid]
    # no lead: packet and key as before
    assert routine_packet.build(w2, facts, other) == before[other]
    assert routine_packet.key(facts, other, before[other]) == keys[other]
    # citations
    codes = {f.code for f in routines.check(_answer(rid, [lid]), facts, w2, rid)}
    assert "library_only_cite" in codes
    codes = {f.code for f in routines.check(_answer(rid, [lid, rid]), facts, w2, rid)}
    assert "library_only_cite" not in codes and "unknown_cite" not in codes
    bad = _answer(rid, [rid, "lib:00000000:1234"])
    assert "unknown_cite" in {f.code for f in routines.check(bad, facts, w2, rid)}
    # the second naming never sees the lead
    sealed = routine_checks.second_packet(w2, facts, rid)
    assert lid not in sealed and routine_packet.keyed(sealed) == routine_packet.keyed(full)


@needs_kickass
def test_triage_of_library_leads(pair: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    r1, w1, r2, w2 = pair
    rid = _rid(r2, "print")
    facts = Facts.load(w2)
    old = routine_packet.key_text(facts, rid, routine_packet.build(w2, facts, rid))
    path = w1.root.parent / "lib.json"
    library.save(path, _built(r1, w1))
    monkeypatch.setenv("RC64_LIBRARY", str(path))
    facts = Facts.load(w2)
    new = routine_packet.key_text(facts, rid, routine_packet.build(w2, facts, rid))
    ans = _answer(rid, [rid])
    t = triage.decide(old, new, ans)
    assert t.decision == triage.QUESTION
    assert [c.cls for c in t.changes if c.section == "library leads"] == ["cited"]
    back = triage.decide(new, old, ans)  # the lead withdrawn
    assert back.decision == triage.CARRY


# ---- votes and the commands -------------------------------------------------------------------


@needs_kickass
def test_a_later_program_votes_and_a_dispute_shows(pair: Any, capsys: Any) -> None:
    r1, w1, r2, w2 = pair
    doc = _built(r1, w1)
    sem2 = {_rid(r2, "print"): {"label": "wait_for_raster", "purpose": "Waits for a raster line.",
                                "status": "draft", "ai": {"claims": []}},
            _rid(r2, "score"): {"label": "add_ten_points", "purpose": "Adds ten to the BCD "
                                "score and shows its two digits.", "status": "draft"}}  # fmt: skip
    rep = library.add(doc, w2, Facts.load(w2).with_semantics(sem2))
    votes = {(v["entry"].split(":")[-1], v["vote"]) for v in rep["votes"]}
    assert (f"{r1.sym('print'):04X}", "dispute") in votes
    assert (f"{r1.sym('score'):04X}", "agree") in votes
    e = next(x for x in doc["entries"] if x["source"]["routine"] == _rid(r1, "print"))
    found = Index(doc["entries"]).match(shapes(Facts.load(w2))[_rid(r2, "print")], "other")
    lead = next(x for x in found if x.id == e["id"])
    assert found[-1].id == e["id"]  # (a disputed entry comes last)
    text = "\n".join(library.packet_lines([lead]))
    assert "DISPUTED" in text and "wait_for_raster (dispute)" in text
    assert e["votes"][0]["label"] == "wait_for_raster"


@needs_kickass
def test_commands(pair: Any, capsys: Any, tmp_path: Path) -> None:
    r1, w1, r2, w2 = pair
    lib = tmp_path / "cli-lib.json"
    # (no labels in a fresh workspace: nothing enters, the report says why)
    assert main(["ai", "library", "add", str(w1.root), "--library", str(lib)]) == 0
    assert "no label" in capsys.readouterr().out
    library.save(lib, _built(r1, w1))
    assert main(["ai", "library", "match", str(w2.root), "--library", str(lib)]) == 0
    out = capsys.readouterr().out
    assert "exact print_message" in out and "near" in out
    assert main(["ai", "library", "show", "--library", str(lib)]) == 0
    assert "print_message" in capsys.readouterr().out
    lid = next(e["id"] for e in library.load(lib)["entries"] if e["label"] == "print_message")
    assert main(["ai", "library", "retire", lid, "--why", "wrong", "--library", str(lib)]) == 0
    assert main(["ai", "library", "match", str(w2.root), "--library", str(lib)]) == 0
    assert "print_message" not in capsys.readouterr().out.split("wrong")[-1]
    assert main(["ai", "library", "use", "off", str(w2.root)]) == 0

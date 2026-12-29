"""Technique matching in `rc64 kb digest`, the routine packet and the explainer check,
on test programs with known techniques (`tests/data/programs/tech_*.asm`)
against the shipped technique table. No model is called."""

from __future__ import annotations

import json
from typing import Any

import pytest

from programs import Ran, run
from rc64 import kbdata
from rc64.ai import routine_kbcheck, routine_packet
from rc64.ai.kbctx import digest as dg
from rc64.ai.kbctx import match
from rc64.cli import main
from rc64.facts import Facts
from rc64.kb.store import KB


def _kb() -> KB:
    return KB(kbdata.kb_root())


def _digest(name: str, label: str = "start") -> tuple[Ran, Facts, str, dg.Digest]:
    r = run(name)
    assert r.gate == "PASS"
    facts = Facts.load(r.ws)
    rid = f"r:${r.sym(label):04X}"
    return r, facts, rid, dg.digest(facts, _kb(), rid)


def _strong(got: dg.Digest) -> list[str]:
    assert got.matched is not None
    return [t.topic for t in got.matched.topics if t.grade == "strong"]


@pytest.mark.parametrize(
    ("name", "label", "topic"),
    [
        ("tech_raster_irq", "start", "raster-irq"),
        ("tech_scroll", "start", "smooth-scrolling"),
        ("tech_keyboard", "start", "keyboard-matrix"),
    ],
)
def test_the_known_technique_is_a_strong_match_at_the_top(
    name: str, label: str, topic: str
) -> None:
    _r, _f, _rid, got = _digest(name, label)
    assert got.matched is not None
    top = got.matched.topics[0].strength
    tq = next(t for t in got.matched.topics if t.topic == topic)
    assert tq.grade == "strong" and tq.strength == top
    # every candidate gives its reasons and a way to open it
    assert all(c.has for c in tq.candidates)
    text = got.techniques_text()
    assert f"rc64 kb topic {topic}" in text and "likely technique" in text


def test_a_handler_alone_is_only_a_link() -> None:
    _r, _f, _rid, got = _digest("tech_raster_irq", "irq")
    assert got.matched is not None
    raster = next(t for t in got.matched.topics if t.topic == "raster-irq")
    assert raster.grade == "weak"  # INC $D019 / JMP $EA31: one piece of evidence each
    assert "raster-irq" not in _strong(got)


def test_no_match_triggers_the_lookup_rule() -> None:
    _r, _f, _rid, got = _digest("tech_copy")
    assert got.matched is not None and not got.matched.topics and not got.matched.signals
    assert match.LOOKUP.strip() in got.techniques_text()
    assert got.match_entries() == {}


def test_rare_features_weigh_more_and_strength_is_computed() -> None:
    t = match.load(kbdata.kb_root())
    assert t is not None
    assert t.weight("W:D01A=$01") > t.weight("R:D012")  # rarer among the snippets
    one = match.candidates(t, {"R:D012"})
    assert all(c.grade == "weak" for c in one)  # one common feature is never strong
    _r, _f, _rid, got = _digest("tech_raster_irq")
    again = dg.digest(Facts.load(run("tech_raster_irq").ws), _kb(), _rid)
    assert got.to_json()["techniques"] == again.to_json()["techniques"]  # deterministic


def test_deduplicated_ordered_and_not_capped() -> None:
    _r, _f, _rid, got = _digest("tech_raster_irq")
    assert got.matched is not None
    topics = [t.topic for t in got.matched.topics]
    assert len(topics) == len(set(topics))
    st = [(t.strength, t.mass) for t in got.matched.topics]
    assert st == sorted(st, reverse=True)
    refs = [(c.kind, c.ref) for t in got.matched.topics for c in t.candidates]
    assert len(refs) == len(set(refs))
    t = match.load(kbdata.kb_root())
    assert t is not None
    every = match.candidates(t, set(got.matched.features))
    grouped = {c.ref for c in every if c.kind == "snippet" or c.ref.startswith("topic:")}
    assert grouped == {r for _k, r in refs}  # every relevant candidate is shown


def test_the_cli_prints_and_jsons_the_techniques(capsys: pytest.CaptureFixture[str]) -> None:
    r = run("tech_scroll")
    rid = f"r:${r.sym('start'):04X}"
    assert main(["kb", "digest", "--routine", rid, "-w", str(r.ws.root)]) == 0
    assert "strong 1.00 smooth-scrolling" in capsys.readouterr().out
    assert main(["kb", "digest", "--routine", rid, "-w", str(r.ws.root), "--json"]) == 0
    got = json.loads(capsys.readouterr().out)["techniques"]
    assert got["topics"][0]["grade"] == "strong" and "S:D016.XSCROLL" in got["features"]


def test_the_packet_keys_strong_matches_not_their_text(monkeypatch: pytest.MonkeyPatch) -> None:
    r, facts, rid, got = _digest("tech_raster_irq")
    text = routine_packet.build(r.ws, facts, rid)
    assert routine_packet.TECH_START in text and "likely technique" in text
    keyed = routine_packet.keyed(text)
    assert routine_packet.TECH_START not in keyed and "## KB digest" in keyed
    key_text = routine_packet.key_text(facts, rid, text)
    entries = json.loads(key_text.split("## kb entries\n", 1)[1])["matches"]
    assert entries["kb:topic:raster-irq"] == "strong"
    assert all(g == "strong" for g in entries.values())  # weak links do not move the key
    assert all(k in json.loads(key_text.split("## kb entries\n", 1)[1]) for k in entries)
    # a routine with no match keeps the key it had without the technique table
    rc, fc, rid_c, _g = _digest("tech_copy")
    with_table = routine_packet.key(fc, rid_c, routine_packet.build(rc.ws, fc, rid_c))
    monkeypatch.setattr(match, "load", lambda _root: None)
    without = routine_packet.key(fc, rid_c, routine_packet.build(rc.ws, fc, rid_c))
    assert with_table == without


def _answer(r: Ran, rid: str, purpose: str, cites: list[str]) -> dict[str, Any]:
    return {
        "routine": rid, "label": "setup_display", "purpose": purpose, "header": "",
        "comments": [], "blocks": [], "labels": [], "cells": [], "proposals": [],
        "evidence": [{"claim": "technique", "cites": [rid, *cites]}], "open_questions": [],
        "findings": [],
    }  # fmt: skip


def _codes(r: Ran, rid: str, ans: dict[str, Any]) -> list[tuple[str, str]]:
    facts = Facts.load(r.ws)
    got = routine_kbcheck.check(facts, rid, ans, dg.digest(facts, _kb(), rid))
    return [(c, p) for c, p, _d in got]


def test_an_explainer_may_state_a_strong_match() -> None:
    r, _f, rid, _g = _digest("tech_scroll")
    text = ("Smooth scrolling: the fine scroll stepped each frame, the row shifted on the wrap "
            "(kb:topic:smooth-scrolling).")  # fmt: skip
    assert _codes(r, rid, _answer(r, rid, text, ["kb:topic:smooth-scrolling"])) == []


def test_an_explainer_of_a_weak_match_must_hedge() -> None:
    r, _f, rid, got = _digest("tech_raster_irq", "irq")
    assert got.matched is not None
    weak = next(t for t in got.matched.topics if t.topic == "smooth-scrolling")
    assert weak.grade == "weak" and not got.concepts
    stated = "Smooth scrolling: the handler moves the screen (kb:topic:smooth-scrolling)."
    codes = _codes(r, rid, _answer(r, rid, stated, ["kb:topic:smooth-scrolling"]))
    assert ("technique_unsupported", "purpose") in codes
    hedged = "Looks like part of smooth scrolling (kb:topic:smooth-scrolling)."
    assert _codes(r, rid, _answer(r, rid, hedged, ["kb:topic:smooth-scrolling"])) == []
    assert _codes(r, rid, _answer(r, rid, f"??? {stated}", ["kb:topic:smooth-scrolling"])) == []


def test_old_kb_without_a_table_keeps_the_old_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(match, "load", lambda _root: None)
    r, _f, rid, _g = _digest("tech_raster_irq", "irq")
    stated = "Smooth scrolling: the handler moves the screen (kb:topic:smooth-scrolling)."
    assert _codes(r, rid, _answer(r, rid, stated, ["kb:topic:smooth-scrolling"])) == []


def test_digest_accesses_also_match() -> None:
    items: list[dict[str, Any]] = [
        {"address": "$DC0D", "values": ["$7F"], "access": "write"},
        {"address": "$D01A", "values": ["$01"], "access": "write"},
        {"address": "$0314", "access": "write"},
        {"address": "$0315", "access": "write"},
    ]
    got = dg.digest_accesses(_kb(), dg.accesses_from_json(items))
    assert got.matched is not None
    assert "irq-handling" in [t.topic for t in got.matched.topics]

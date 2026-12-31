"""A name is no meaning (rename-reach): a rename alone never asks a model again, a changed meaning
still does; an earlier naming's words show today's names; a settled name stays."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_routines import draw_answer
from test_triage import ANSWER, CALLEE, _decide, _p
from test_write_stored import _copy, _record

from conftest import needs_kickass
from programs import run
from rc64.ai import answers, carry, name_memory, routine_packet, settled, triage, triage_drafts
from rc64.cli import main
from rc64.facts import Facts
from rc64.semantics.shown import Names, packet_text

SAID = "Draws the thing on the screen."


def _callee(label: str, purpose: str, *more: str) -> str:
    return CALLEE.format(label=label, purpose=purpose, areg="the colour") + "".join(
        f"\n    {x}" for x in more)  # fmt: skip


def test_a_rename_alone_carries_whoever_gave_it_and_wherever_it_shows() -> None:
    """The callee's new name is in the listing at a site the answer cites, too."""
    cites = {**ANSWER, "evidence": [{"claim": "It draws.", "cites": ["ins:$1005"]}]}
    new = _p(callee=_callee("put_object", SAID)).replace("jsr draw_thing", "jsr put_object")
    t = triage.decide(_p(), new, cites)
    assert t.decision == "carry", t.diff()
    assert [c.why for c in t.changes] == ["r:$2000: renamed draw_thing -> put_object"]


def test_renamed_and_reworded_is_one_question_a_changed_meaning_a_re_ask() -> None:
    t = _decide(callee=_callee("put_object", "Draws the thing on the screen in one colour."))
    assert t.decision == "question" and "+ put_object" in t.diff()
    assert _decide(callee=_callee("play_tune", "Plays a tune on the SID.")).decision == "reask"
    # the header now changes a register it kept, or needs one it did not: another contract
    kept = _p(callee=_callee("draw_thing", SAID, "Preserves:", "- X"))
    lost = _p(callee=_callee("draw_thing", SAID, "- X"))
    assert triage.decide(kept, lost, ANSWER).decision == "reask"
    needs = _callee("draw_thing", SAID, "Requires:", "- X: the column")
    assert _decide(callee=needs).decision == "reask"
    # it only says more than it did
    assert _decide(callee=_callee("draw_thing", SAID, "- X")).decision == "question"


def test_another_act_on_the_same_thing_is_a_changed_meaning() -> None:
    old, new = ("raise_shield", "Sets the shield flag."), ("drop_it", "Clears the shield flag.")
    assert triage_drafts.judge(old, new).how == triage_drafts.CHANGED


def _cell(reader: str, said: str = "") -> str:
    text = f' "{said}"' if said else ""
    return ("# rc64 variable packet (variables/1): cell:$0030 (1 cell: $0030)\n\n"
            "## cell $0030  tool name zp_30  class mainline  write class steady\n"
            ";     $0030 zp_30  profile  steady  readers 2 writers 1\n"
            f"readers: r:$1000 {reader}{text}; r:$2000 other_one \"Does it.\"\nsites (2):\n"
            f"  in r:$1000 {reader}\n  > 1002  A5 30     lda zp_30\n"
            "  in r:$2000 other_one\n  > 2002  A5 30     lda zp_30\n")  # fmt: skip


def test_an_accessor_renamed_asks_only_an_answer_that_rests_on_it() -> None:
    def v(cite: str) -> dict[str, Any]:
        return {"cells": [{"cell": "$0030", "label": "x", "purpose": "It.", "cites": [cite]}]}

    old = _cell("draw_thing", "Draws the thing on the screen.")
    same = _cell("put_object", "Draws the thing on the screen.")
    more = _cell("put_object", "Draws the thing on the left screen.")
    assert triage.decide(old, same, v("ins:$1002")).decision == "carry"
    assert triage.decide(old, more, v("ins:$1002")).decision == "question"
    assert triage.decide(old, more, v("ins:$2002")).decision == "carry"
    assert triage.decide(old, _cell("play_tune", "Plays."), v("ins:$2002")).decision == "reask"
    # the packet shows the name alone: a question, never a re-ask for a name
    assert triage.decide(_cell("a_b"), _cell("c_d"), v("ins:$1002")).decision == "question"


def test_numbers_are_part_of_what_a_purpose_says() -> None:
    a, b = ("a_one", "Writes slot 4."), ("b_two", "Writes slot 5.")
    assert triage_drafts.judge(a, b).how != triage_drafts.WORDING


def _rec(task: str, subject: str, answer: dict[str, Any], n: int) -> dict[str, Any]:
    return answers.make(task, subject, f"p{n}", answer, prompt_version="v", source="live")


@needs_kickass
def test_names_of_an_earlier_naming_are_found_in_the_store(tmp_path: Path) -> None:
    ws, draw = _copy(tmp_path)
    a = draw_answer(run("digest_game"))
    first, *rest = a["evidence"]
    a["evidence"] = [{**first, "claim": first["claim"] + " cnt__old_name, flag__twice."}, *rest]
    store = answers.Store(answers.store_path(ws.root))

    def cells(at: str, name: str) -> dict[str, Any]:
        return {"cells": [{"cell": at, "label": name, "purpose": "."}]}

    store.put(_rec("variables", "cell:$0040", cells("$0040", "cnt__old_name"), 1))
    store.put(_rec("variables", "cell:$0041", cells("$0041", "flag__twice"), 2))
    store.put(_rec("routine", draw, a, 3))
    store.put(_rec("variables", "cell:$0042", cells("$0042", "flag__twice"), 4))
    facts = Facts.load(ws)
    # (the name later given to another cell is not what this answer meant)
    assert name_memory.called(ws.root, facts, a) == {
        "v:$0040": "cnt__old_name", "v:$0041": "flag__twice"}  # fmt: skip
    # an answer the store does not hold: a name given to two cells says neither... but the last
    other = {**a, "purpose": "Another."}
    assert name_memory.called(ws.root, facts, other)["v:$0042"] == "flag__twice"

    _record(tmp_path, "routines", draw, str(ws.root), a)
    assert main(["ai", "routines", "write", draw, str(ws.root)]) == 0
    assert ws.semantics()[draw]["ai"]["cell_names"]["v:$0040"] == "cnt__old_name"


@needs_kickass
def test_the_listing_the_agent_reads_shows_todays_names_and_the_key_does_not_move(
    tmp_path: Path,
) -> None:
    ws, draw = _copy(tmp_path)
    assert main(["analyze", str(ws.root)]) == 0
    facts = Facts.load(ws)
    plain = routine_packet.build(ws, facts, draw)
    listing = plain.split(routine_packet.LISTING, 1)[1]
    own = {r.data["name"] for r in facts.of("label")}
    tool = next(w for w in routine_packet.WORD.findall(listing)
                if w in own and w.startswith(("zp_", "dat_")))  # fmt: skip
    at = next(r.data["addr"] for r in facts.of("label") if r.data["name"] == tool)
    assert main(["set", "label", f"v:{at}", "temp__named_since", "-w", str(ws.root)]) == 0
    assert main(["analyze", str(ws.root)]) == 0
    facts = Facts.load(ws)
    again = routine_packet.build(ws, facts, draw)
    assert again.split(routine_packet.LISTING, 1)[1] == listing
    shown = packet_text(lambda: routine_packet.build(ws, facts, draw))
    code = shown.split("## listing and context", 1)[1]
    assert "temp__named_since" in code and tool not in routine_packet.WORD.findall(code)
    mine = next(r.data for r in facts.of("label") if r.data["addr"] == draw[2:])
    assert mine["name"] in code  # (the routine's own name stays the tools')


@needs_kickass
@pytest.mark.parametrize(("reasons", "why", "kept"), [
    (["asked again: what the answer was asked for changed"], "a comment is wrong", True),
    (["asked again: what the answer was asked for changed"], "draw_it says too little", False),
    (["callees: r:$2000: a -> b (differ)"], "a comment is wrong", False),
])  # fmt: skip
def test_a_settled_name_stays_unless_something_new_was_behind_the_re_ask(
    tmp_path: Path, reasons: list[str], why: str, kept: bool
) -> None:
    ws, draw = _copy(tmp_path)
    w = str(ws.root)
    a = draw_answer(run("digest_game"))
    sem = ws.semantics()
    sem[draw] = {"label": "draw_it", "purpose": "Draws.", "module": "screen", "status": "draft",
                 "ai": {"version": 1, "key": "k", "answer": "d", "history": []}}  # fmt: skip
    assert settled.label(sem, draw) is None  # (no whole-program pass yet)
    sem["_program"] = {**(sem.get("_program") or {}), "architecture": {"version": 1}}
    ws.semantics_path.write_text(json.dumps(sem))
    assert main(["analyze", w]) == 0
    assert main(["ai", "routines", "requeue", draw, w, "--why", why]) == 0
    facts = Facts.load(ws)
    shown = packet_text(lambda: routine_packet.build(ws, facts, draw))
    assert ("settled `draw_it`" in shown) == ("draw_it" not in why)
    text = routine_packet.key_text(facts, draw, routine_packet.build(ws, facts, draw))
    assert "is settled" not in text
    store = answers.Store(answers.store_path(ws.root))
    got = {"from": "k", "reasons": reasons}
    store.put(carry.reask_record("routine", draw, text, got, None), text)
    _record(tmp_path, "routines", draw, w, a)
    assert main(["ai", "routines", "write", draw, w]) == 0
    rec = ws.semantics()[draw]
    assert rec["label"] == ("draw_it" if kept else a["label"])
    assert rec["purpose"] == a["purpose"]


def test_a_table_that_became_part_of_another_is_said_as_the_place_in_it() -> None:
    def rec(**data: Any) -> SimpleNamespace:
        return SimpleNamespace(data=data)

    rows = {
        "label": [rec(addr="$1000", name="data__whole_list", tier="human")],
        "object": [rec(**{"class": "data", "start": "$1000", "end": "$1020"})],
        "semantic_status": [rec(key="d:$1009", status="absorbed")],
    }
    sem = {"d:$1000": {"label": "data__whole_list"}, "d:$1009": {"label": "data__step_list"}}
    facts = SimpleNamespace(of=lambda kind: rows.get(kind, []), semantics=sem)
    assert Names.of(facts).text("see data__step_list") == "see data__whole_list+9"

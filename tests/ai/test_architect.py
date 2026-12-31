"""The architect: packet, checks, the write, the reconciliation
set, the triage of renames and the overview's KB layer. On `digest_game` with a synthetic
overview; no model is called."""

from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_overview import answer as overview_answer

from conftest import needs_kickass
from programs import Ran, run
from rc64.ai import (
    architect,
    architect_packet,
    overview_packet,
    overview_write,
    plan,
    program_triage,
    reconcile,
    routine_checks,
    routine_packet,
    triage,
)
from rc64.facts import Facts
from rc64.semantics import setter, shown
from rc64.semantics.shown import names_of
from rc64.store.workspace import Workspace


def _a(r: Ran, name: str) -> str:
    return f"${r.sym(name):04X}"


def _ws(tmp: Path) -> tuple[Ran, Workspace]:
    r = run("digest_game")
    dest = tmp / "w"
    shutil.copytree(r.ws.root, dest)
    ws = Workspace(dest)
    overview_write.write(ws, overview_answer(r), "sha256:" + "a" * 64, Facts.load(ws))
    setter.apply_many(ws, [("label", f"r:{_a(r, 'h0')}", "set_state_one", None),
                           ("purpose", f"r:{_a(r, 'h0')}", "Sets the state to one.", None),
                           ("label", f"r:{_a(r, 'draw')}", "draw_prompt", None)])  # fmt: skip
    return r, ws


def good(r: Ran, ws: Workspace) -> dict[str, Any]:
    facts = Facts.load(ws)
    rids = [x.id for x in facts.of("routine")]
    sm = facts.of("state_machine")[0].id
    disp = [f"r:{_a(r, n)}" for n in ("top", "bottom")]
    flow = [x for x in rids if x not in disp]
    return {
        "modules": [
            {"name": "game_flow", "title": "Main loop and game flow", "purpose": "The loop.",
             "reasons": ["The main loop and its state steps share the state cell."],
             "routines": flow, "cites": [f"r:{_a(r, 'start')}"]},
            {"name": "display", "title": "Raster split", "purpose": "The two handlers.",
             "reasons": ["Both run from the raster interrupt."], "routines": disp,
             "cites": [f"irq_handler:{_a(r, 'top')}"]},
        ],
        "main_loop": {"routine": f"r:{_a(r, 'start')}", "claim": "Waits for the frame flag.",
                      "cites": [f"r:{_a(r, 'start')}"]},
        "state_machines": [{"machine": sm, "name": "play_step", "claim": "Two states.",
                            "cites": [sm],
                            "states": [{"value": 0, "name": "STATE_ONE", "claim": "Sets one."},
                                       {"value": 1, "name": "STATE_ZERO", "claim": "Sets 0."}]}],
        "irq_map": [{"phase": "Play", "handlers": disp, "claim": "The split.",
                     "cites": [f"irq_handler:{_a(r, 'top')}"]}],
        "terms": [{"term": "Prompt", "definition": "The start text.", "not": ["banner"],
                   "cites": ["overview"]}],
        "renames": [{"subject": f"r:{_a(r, 'h0')}", "label": "enter_state_one",
                     "why": "One verb for state changes.", "cites": [sm]}],
        "resolve": [],
        "open_questions": [],
    }  # fmt: skip


@needs_kickass
def test_packet_plan_and_a_good_answer(tmp_path: Path) -> None:
    r, ws = _ws(tmp_path)
    facts = Facts.load(ws)
    text = architect_packet.build(ws, facts)
    assert text == architect_packet.build(ws, facts) and "w/" not in text
    secs = ("## routines: 7", "## state machines: 1", "## dispatch tables: 1",
            "## KB layer per subsystem", "## words in question", "## architect queue")  # fmt: skip
    for sec in secs:
        assert sec in text
    assert "set_state_one" in text and "state 1: " in text
    rows = plan.build(ws, plan.load_tiers(), ["architect"], facts)
    assert [x["subject"] for x in rows] == ["program"]
    assert rows[0]["agent"] == "program-architect" and rows[0]["agent_model"] == "opus"
    assert architect.check(good(r, ws), ws, facts) == []


def _edit_routine_out(a: dict[str, Any]) -> None:
    a["modules"][0]["routines"].pop()


@needs_kickass
@pytest.mark.parametrize(
    ("code", "edit"),
    [
        ("module_missing", _edit_routine_out),
        ("module_count", lambda a: a["modules"].append(
            {**copy.deepcopy(a["modules"][1]), "name": "third", "routines": []})),
        ("module_twice",
         lambda a: a["modules"][1]["routines"].append(a["modules"][0]["routines"][0])),
        ("module_name", lambda a: a["modules"][1].update(name="Display")),
        ("module_reserved", lambda a: a["modules"][1].update(name="variables")),
        ("no_reason", lambda a: a["modules"][1].update(reasons=[])),
        ("state_value", lambda a: a["state_machines"][0]["states"][1].update(value=3)),
        ("state_name", lambda a: a["state_machines"][0]["states"][1].update(name="zero")),
        ("unknown_machine", lambda a: a["state_machines"][0].update(machine="state_machine:x")),
        ("unknown_routine", lambda a: a["irq_map"][0]["handlers"].append("r:$FFF0")),
        ("banned_synonym", lambda a: a["renames"][0].update(label="show_banner")),
        ("rename_refused", lambda a: a["renames"][0].update(label="Bad Name")),
        ("unknown_item", lambda a: a["resolve"].append(
            {"item": "r:$0800|blind|x", "label": None, "why": "-", "cites": ["overview"]})),
        ("unknown_cite", lambda a: a["modules"][0]["cites"].append("r:$FFF0")),
        ("term_bad", lambda a: a["terms"][0]["not"].append("Prompt")),
    ],
)  # fmt: skip
def test_each_check_refuses(tmp_path: Path, code: str, edit: Any) -> None:
    r, ws = _ws(tmp_path)
    a = good(r, ws)
    edit(a)
    found = architect.check(a, ws, Facts.load(ws))
    assert code in {f.code for f in found}, [f.text() for f in found]


@needs_kickass
def test_write_records_modules_renames_terms_and_docs(tmp_path: Path) -> None:
    r, ws = _ws(tmp_path)
    h0 = f"r:{_a(r, 'h0')}"
    rec = architect.write(ws, good(r, ws), "sha256:" + "b" * 64, Facts.load(ws))
    sem = ws.semantics()
    assert (
        rec["version"] == 1 and sem["_program"]["architecture"]["modules"][1]["name"] == "display"
    )
    assert sem[f"r:{_a(r, 'top')}"]["module"] == "display"
    assert sem[h0]["label"] == "enter_state_one"
    assert sem[h0]["name_history"][-1]["label"] == "set_state_one"
    terms = (ws.root / "TERMINOLOGY.md").read_text()
    assert "`Prompt`: The start text. Not: banner." in terms and "`Fire`" in terms
    md = (ws.root / "docs" / "ARCHITECTURE.md").read_text()
    assert "STATE_ONE" in md and "Raster split" in md
    # prose under the replaced name shows the new one
    assert names_of(Facts.load(ws)).text("calls set_state_one") == "calls enter_state_one"
    # a carried answer (written once already) still passes the checks
    assert architect.check(good(r, ws), ws, Facts.load(ws)) == []
    # the same key again: no new version
    assert architect.write(ws, good(r, ws), "sha256:" + "b" * 64, Facts.load(ws))["version"] == 1
    # an overview written later keeps the architect's terms
    overview_write.write(ws, overview_answer(r), "sha256:" + "c" * 64, Facts.load(ws))
    assert "`Prompt`" in (ws.root / "TERMINOLOGY.md").read_text()
    # the architect's own terms are its answer, not its packet's input
    assert "Prompt" not in "\n".join(
        architect_packet.terminology_lines(ws, Facts.load(ws).semantics)
    )
    # an earlier answer written again keeps the rename; the same answer again restores one
    sem = ws.semantics()
    assert shown.standing(sem, [("label", h0, "set_state_one", None)]) == [
        ("label", h0, "enter_state_one", None)
    ]
    assert shown.stands(sem[h0], "set_state_one") and not shown.stands(sem[h0], "other")
    setter.apply_many(ws, [("label", h0, "set_state_one", None)], Facts.load(ws))
    architect.write(ws, good(r, ws), "sha256:" + "b" * 64, Facts.load(ws))
    assert ws.semantics()[h0]["label"] == "enter_state_one"
    # the triage reads a retired name as today's (revision rule 4)
    names = shown.retired(ws.semantics())
    assert shown.unretire("jsr set_state_one", names) == "jsr enter_state_one"
    # a write checks a carried answer as it reads today: a word banned since in a retired
    # name is no fault of the answer
    old_ans = {"code_labels": [{"at": h0, "label": "set_state_one"}]}
    assert shown.as_today(old_ans, ws.semantics()) == {
        "code_labels": [{"at": h0, "label": "enter_state_one"}]
    }
    assert old_ans["code_labels"][0]["label"] == "set_state_one"  # (stored as answered)
    today = shown.today_in(ws.root)  # (with the tool names that have names today)
    assert today["set_state_one"] == "enter_state_one"
    assert set(names_of(Facts.load(ws)).renames) <= set(today)


@needs_kickass
def test_reconcile_items_once_and_resolved_left_out(tmp_path: Path) -> None:
    r, ws = _ws(tmp_path)
    row = {
        "subject": f"r:{_a(r, 'draw')}",
        "kind": "blind",
        "answer_key": "sha256:k",
        "first": "draw_prompt",
        "second": "paint_text",
        "level": "differ",
        "shared": [],
    }
    # (a check of an earlier answer: the routine was asked again since)
    routine_checks.to_architect(ws.root, {**row, "answer_key": "sha256:old"})
    for _ in range(3):
        routine_checks.to_architect(ws.root, row)
    its = reconcile.items(ws, ws.semantics())
    assert len(its) == 1
    a = good(r, ws)
    a["resolve"] = [{"item": its[0]["item"], "label": "draw_start_prompt", "why": "Both agree.",
                     "cites": [f"r:{_a(r, 'draw')}"]}]  # fmt: skip
    facts = Facts.load(ws)
    assert architect.check(a, ws, facts) == []
    before = architect_packet.build(ws, facts)
    architect.write(ws, a, "sha256:" + "d" * 64, facts)
    assert reconcile.items(ws, ws.semantics()) == []
    assert ws.semantics()[f"r:{_a(r, 'draw')}"]["label"] == "draw_start_prompt"
    after = architect_packet.build(ws, Facts.load(ws))
    # its own renames and settled items do not move the answer
    t = program_triage.decide("architect", before, after, a)
    assert t.decision == triage.CARRY, t.summary()
    assert json.dumps(reconcile.gather(ws, Facts.load(ws))["items"]) == "[]"


def test_pure_rename_of_a_callee_is_wording() -> None:
    old = ["## callees now", "set_state_one r:$2000 (draft)", "    Sets the state to one."]
    new = ["## callees now", "enter_state_one r:$2000 (draft)", "    Sets the state to one."]
    got = triage._callees(old, new)
    assert [c.cls for c in got] == ["wording"]
    new2 = ["## callees now", "enter_state_one r:$2000 (draft)", "    Clears the state."]
    assert [c.cls for c in triage._callees(old, new2)] == ["callee"]


@needs_kickass
def test_callee_line_has_no_version_and_overview_key_ignores_grouping(tmp_path: Path) -> None:
    r, ws = _ws(tmp_path)
    facts = Facts.load(ws)
    lines, _ = routine_packet.callee_lines(facts, facts.semantics, f"r:{_a(r, 'start')}")
    assert any(ln.startswith("draw_prompt r:") and ln.endswith("(draft)") for ln in lines)
    k0 = overview_packet.keyed(overview_packet.build(ws, facts))
    assert "## kb entries" in k0 and "KB layer per subsystem" not in k0
    architect.write(ws, good(r, ws), "sha256:" + "e" * 64, facts)
    full = overview_packet.build(ws, Facts.load(ws))
    assert "game_flow (" in full  # (grouped by the architect's modules now)
    assert overview_packet.keyed(full) == k0
    ov = ws.semantics()["_program"]["overview"]
    assert [g["name"] for g in ov["kb_layer"]] == ["Display"]


@needs_kickass
def test_hook_checks_the_answer_and_batch_status(tmp_path: Path) -> None:
    from rc64 import hooks  # noqa: PLC0415
    from rc64.ai import batch  # noqa: PLC0415

    r, ws = _ws(tmp_path)
    p = ws.dir / "ai" / "architect" / "answer.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    a = good(r, ws)
    _edit_routine_out(a)
    p.write_text(json.dumps(a))
    got = hooks.post_tool({"tool_input": {"file_path": str(p)}})
    assert got is not None and "module_missing" in got["reason"]
    p.write_text(json.dumps(good(r, ws)))
    assert hooks.post_tool({"tool_input": {"file_path": str(p)}}) is None
    st = batch.integrate_status(ws)
    assert [x["subject"] for x in st["left"]] == ["program"] and not st["fixpoint"]
    assert "/re-integrate" in batch.prompt(ws, ["program"], "run-1", None, None, "integrate")

    # a session that writes the overview once more and settles nothing is no progress (the first
    # one moves the architect's packet, the next one nothing)
    path, seen = ws.dir / "semantics.json", []

    def session(*_a: Any, **_k: Any) -> Any:
        seen.append(1)
        sem = json.loads(path.read_text())
        sem.setdefault("_program", {})["overview"] = {"version": len(seen)}
        path.write_text(json.dumps(sem))
        return SimpleNamespace(stdout=json.dumps({"result": "done"}), stderr="", returncode=0)

    assert batch.run(ws, batch.Options(pass_="integrate"), session) == (1, batch.STUCK)
    assert len(seen) == 2
    owes = {"left": [1], "owed": ["", "routinesr:$8055"]}
    assert batch._same(owes, dict(owes)) and not batch._same(owes, {**owes, "owed": [""]})


def test_sticky_identification_ignores_names_in_picture_lines() -> None:
    old = "## pictures\nVIEW run_picture:a:0 text sha256 00ff  ran since the last: sub_1000\n"
    new = "## pictures\nVIEW run_picture:a:0 text sha256 00ff  ran since the last: draw_map\n"
    prev = {"identification": {"status": "guess", "title": "T"}}
    got, why = program_triage.sticky(prev, {"identification": {"status": "unidentified"}},
                                     old, new)  # fmt: skip
    assert why and got["identification"]["title"] == "T"
    moved = new.replace("00ff", "11aa")
    assert program_triage.sticky(prev, {"identification": {"status": "unidentified"}},
                                 old, moved)[1] is None  # fmt: skip


def test_own_renames_drops_settled_words_both_sides() -> None:
    a = {"renames": [{"subject": "v:$1000", "label": "cnt__score"}], "resolve": []}
    old = (
        "## named\nv:$1000 cnt__left_score: x\n## words in question: 1 (style)\n"
        "unknown_word 'left'\n"
    )
    new = "## named\nv:$1000 cnt__score: x\n## words in question: 0 (style)\n"
    o, n = program_triage.own_renames(old, a, new)
    assert o == n


def test_words_the_answer_itself_banned_are_no_change() -> None:
    a: dict[str, Any] = {"modules": [], "renames": [], "resolve": [],
                         "terms": [{"term": "Barrier", "not": ["obstacle"]}]}  # fmt: skip
    head = "## words in question: 1 (style)\n"
    old = head + "banned_synonym 'attack': 2 use(s): d:$2000, d:$2010\n"
    new = (
        head + "banned_synonym 'attack': 1 use(s): d:$2000\n"
        "banned_synonym 'obstacles': 1 use(s): v:$1000\n"
    )
    assert program_triage.decide("architect", old, new, a).decision == triage.CARRY
    # a new use of a word another term bans is still a question
    more = new + "banned_synonym 'pieces': 1 use(s): d:$2020\n"
    t = program_triage.decide("architect", old, more, a)
    assert "pieces" in t.diff() and "obstacles" not in t.diff()


def test_architect_purposes_reworded_is_a_question() -> None:
    a: dict[str, Any] = {"modules": [], "renames": [], "resolve": []}
    old = "## routines: 1\nr:$1000 draw_score (draft)  ins 5\n    Draws the score.\n"
    new = "## routines: 1\nr:$1000 draw_score (draft)  ins 5\n    Draws the score digits.\n"
    t = program_triage.decide("architect", old, new, a)
    assert t.decision == triage.QUESTION, t.summary()
    renamed = new.replace("draw_score (draft)", "show_score (draft)")
    assert program_triage.decide("architect", old, renamed, a).decision == triage.REASK


def test_an_item_an_earlier_answer_settled_stays_settled_in_a_fresh_workspace(
    tmp_path: Path,
) -> None:
    """An answer lists only the items open when it was asked: the latest one alone written into
    a fresh workspace opened the older items again, so every replay asked the architect again."""
    r, ws = _ws(tmp_path)
    facts = Facts.load(ws)
    last = good(r, ws)
    keep = {"label": None, "why": "fits", "cites": ["overview"]}
    old = {"item": "r:$0800|blind|sha256:1", **keep}
    records = [
        {"task": "architect", "outcome": "accepted", "key": "a", "answer": {"resolve": [old]}},
        {"task": "architect", "outcome": "refused", "key": "x",
         "answer": {"resolve": [{"item": "other", **keep}]}},
        {"task": "architect", "outcome": "accepted", "key": "b", "answer": last},
    ]  # fmt: skip
    before = architect.settled_before(records, "b")
    assert before == [old]
    rec = architect.write(ws, last, "b", facts, before)
    assert old["item"] in {x["item"] for x in rec["resolved"]}
    assert len(rec["resolved"]) == 1 + len(last["resolve"])

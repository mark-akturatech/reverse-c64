"""The final rewrite: the contexts and what each has to settle, the packet, the
checks, the write with its overlay and byte gate, the record's ladder, the prose pages' context and
the triage. On `digest_game` with a synthetic architecture; no model is called."""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from test_architect import _a, _ws, good

from conftest import needs_kickass
from programs import Ran
from rc64 import cli, cli_rewrite, hooks
from rc64.ai import (
    answers,
    architect,
    architect_packet,
    batch,
    docs_packet,
    plan,
    program_triage,
    rewrite,
    rewrite_docs,
    rewrite_packet,
    rewrite_write,
    routine_packet,
    triage,
)
from rc64.ai.rewrite_select import settle
from rc64.facts import Facts
from rc64.semantics import rewritten, setter
from rc64.semantics.lock import write as write_semantics
from rc64.store.workspace import Workspace
from rc64.style import tool_names

NAMES = {"start": "start_game", "step": "step_state", "h1": "enter_state_zero",
         "top": "show_bitmap", "bottom": "show_text"}  # fmt: skip


@pytest.fixture
def ran(tmp_path: Path) -> tuple[Ran, Workspace]:
    r, ws = _ws(tmp_path)
    architect.write(ws, good(r, ws), "sha256:" + "b" * 64, Facts.load(ws))
    setter.apply_many(ws, [("label", f"r:{_a(r, n)}", v, None) for n, v in NAMES.items()])
    assert cli.main(["analyze", str(ws.root)]) == 0  # (the names into the facts, as the passes do)
    return r, ws


def _edit(k: str, field: str, value: str | None, cite: str, at: str | None = None) -> Any:
    return {"subject": k, "field": field, "at": at, "value": value, "why": "The code says so.",
            "cites": [cite]}  # fmt: skip


def flow(r: Ran) -> dict[str, Any]:
    """A good answer for `game_flow`."""
    d = {n: f"d:{_a(r, n)}" for n in ("colours", "title", "state", "vec", "lo", "hi")}
    top = f"ins:{_a(r, 'draw')}"
    step = f"ins:{_a(r, 'step')}"
    return {
        "context": "game_flow",
        "edits": [
            _edit(d["colours"], "label", "data__state_color_list", top),
            _edit(d["title"], "label", "txt__start_prompt", top),
            _edit(d["state"], "label", "idx__state", step),
            _edit(d["state"], "purpose", "The state the main loop is in.", step),
            _edit(d["vec"], "label", "ptr__state_fn_lo", step),
            _edit(d["lo"], "label", "data__state_fn_lo_list", step),
            _edit(d["hi"], "label", "data__state_fn_hi_list", step),
            _edit(f"r:{_a(r, 'step')}", "purpose", "Runs the current state's routine.", step),
        ],
        "uses": [],
        "moves": [],
        "file_header": {"title": "The game", "purpose": "The main loop and its two states."},
        "keep": [{"subject": k, "question": "What are these for?", "candidates": [],
                  "cites": [k]} for k in ("d:$0FF8", "u:$0869")],
        "settled": [],
    }  # fmt: skip


def codes(ws: Workspace, a: Any, ctx: str = "game_flow") -> set[str]:
    return {f.code for f in rewrite.check(a, cli_rewrite.scene(ws), ctx)}


@needs_kickass
def test_contexts_settle_and_packet(ran: tuple[Ran, Workspace]) -> None:
    r, ws = ran
    s = cli_rewrite.scene(ws)
    assert cli_rewrite.contexts(s) == ["game_flow", "display", "shared"] and not s.partial
    st = settle(s, "game_flow")
    assert [x for x, _ in st[f"d:{_a(r, 'state')}"]] == ["tool_name"]
    text = rewrite_packet.build(s, "game_flow")
    assert text == rewrite_packet.build(cli_rewrite.scene(ws), "game_flow")
    for want in ("## settle: ", "## directory", "### src/game_flow.asm", f"ins:{_a(r, 'step')}"):
        assert want in text
    assert str(ws.root) not in text
    rows = plan.build(ws, plan.load_tiers(), ["rewrite"], s.facts)
    assert {x["subject"] for x in rows} == {f"rewrite:{c}" for c in s.contexts}
    assert {x["agent"] for x in rows} == {"module-rewriter"}


def _set(i: int, **kw: Any) -> Callable[[dict[str, Any]], None]:
    return lambda a: a["edits"][i].update(kw)


@needs_kickass
@pytest.mark.parametrize(
    ("code", "edit"),
    [
        ("schema", lambda a: a.pop("keep")),
        ("wrong_subject", lambda a: a.update(context="display")),
        ("no_cite", _set(0, cites=[])),
        ("unknown_cite", _set(0, cites=["ins:$FFFF"])),
        ("outside", _set(0, subject="d:$2000")),
        ("twice", lambda a: a["edits"].append(copy.deepcopy(a["edits"][0]))),
        ("no_value", _set(0, value=None)),
        ("tool_name", _set(0, value="dat_0867")),
        ("wording", _set(0, value="data__state_colour_list")),
        ("wording", _set(3, value="The state, as the packet says.")),
        ("unanswered", lambda a: a["keep"].clear()),
        ("unanswered", lambda a: a["edits"].pop(0)),
        ("outside", lambda a: a["settled"].append({"subject": "d:$2000", "why": "Right."})),
        ("tool_name", lambda a: a["settled"].append({"subject": "d:$0FF8", "why": "Right."})),
        ("duplicate_name", _set(0, value="show_bitmap")),
        ("module_unknown", lambda a: a["moves"].append(
            {"subject": "MOVE", "to": "nowhere", "why": "x", "cites": ["overview"]})),
        ("unknown_routine", lambda a: a["uses"].append(
            {"cell": "STATE", "label": "tmp__x", "purpose": "A value.", "routines": ["r:$FFF0"],
             "why": "x", "cites": ["overview"]})),
    ],
)  # fmt: skip
def test_checks_refuse(ran: tuple[Ran, Workspace], code: str, edit: Any) -> None:
    r, ws = ran
    a = flow(r)
    edit(a)
    text = (
        json.dumps(a).replace("MOVE", f"r:{_a(r, 'step')}").replace("STATE", f"d:{_a(r, 'state')}")
    )
    assert code in codes(ws, json.loads(text))


@needs_kickass
def test_write_keeps_the_bytes_and_moves_no_earlier_packet(ran: tuple[Ran, Workspace]) -> None:
    r, ws = ran
    assert [f.text() for f in rewrite.check(flow(r), cli_rewrite.scene(ws), "game_flow")] == []

    def packets() -> list[str]:
        f = rewritten.base_facts(Facts.load(ws))
        s = cli_rewrite.scene(ws)
        return [architect_packet.build(ws, f), docs_packet.build(ws, f, "workings"),
                routine_packet.build(ws, f, f"r:{_a(r, 'step')}"),
                *(rewrite_packet.build(s, c) for c in s.contexts)]  # fmt: skip

    before, sem0 = packets(), copy.deepcopy(ws.semantics())
    store = answers.Store(ws.root / "store.jsonl")
    rec = rewrite_write.write(cli_rewrite.scene(ws), "game_flow", flow(r), "sha256:k", store)
    assert [k["subject"] for k in rec["keep"]] == ["d:$0FF8", "u:$0869"]
    sem = ws.semantics()
    state = sem[f"d:{_a(r, 'state')}"]
    assert state["label"] == "idx__state" and state["status"] == "final"
    assert state["ai"]["rewrite"]["before"]["label"] is None
    assert packets() == before
    back = rewritten.base(sem)
    assert back.get(f"d:{_a(r, 'state')}") is None
    for k in (k for k in sem0 if ":" in k):
        a0, b0 = ({f: v for f, v in x[k].items() if f != "written_for"} for x in (sem0, back))
        assert a0 == b0, k
    # written again with another name: what stood before is still what the earlier passes left
    a = flow(r)
    a["edits"][0]["value"] = "data__border_color_list"
    rewrite_write.write(cli_rewrite.scene(ws), "game_flow", a, "sha256:l", store)
    assert ws.semantics()[f"d:{_a(r, 'colours')}"]["label"] == "data__border_color_list"
    assert packets() == before


@needs_kickass
def test_a_refused_write_leaves_everything(ran: tuple[Ran, Workspace],
                                           monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    r, ws = ran
    was = ws.semantics()
    monkeypatch.setattr(rewrite_write, "assembled", lambda ws, f: ["the bytes differ: 1 place(s)"])
    with pytest.raises(rewrite_write.RewriteError):
        rewrite_write.write(cli_rewrite.scene(ws), "game_flow", flow(r), "sha256:k",
                            answers.Store(ws.root / "store.jsonl"))  # fmt: skip
    assert ws.semantics() == was


@needs_kickass
def test_a_record_an_earlier_pass_writes_again_is_that_passes(ran: tuple[Ran, Workspace]) -> None:
    r, ws = ran
    rewrite_write.write(cli_rewrite.scene(ws), "game_flow", flow(r), "sha256:k",
                        answers.Store(ws.root / "store.jsonl"))  # fmt: skip
    k = f"d:{_a(r, 'state')}"
    rec = ws.semantics()[k]
    assert rewritten.base_record({**rec, "ai": {"pass": "variables", "key": "x"}}) == {
        **rec, "ai": {"pass": "variables", "key": "x"}}  # fmt: skip
    setter.apply_many(ws, [("label", k, "idx__play_state", None)])  # (by hand: it stands)
    assert rewritten.base(ws.semantics())[k]["label"] == "idx__play_state"


@needs_kickass
def test_the_command_records_reopens_and_writes(
    ran: tuple[Ran, Workspace],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    r, ws = ran
    monkeypatch.setenv("RC64_AI_ANSWERS", str(tmp_path / "store.jsonl"))
    f = tmp_path / "a.json"
    f.write_text(json.dumps(flow(r)))
    root = str(ws.root)

    def go(*args: str) -> int:
        return cli.main(["ai", "rewrite", *args])

    assert go("queue", root) == 0 and go("estimate", root) == 0
    assert go("check", "game_flow", str(f), root) == 0
    assert go("record", "game_flow", str(f), root) == 0
    assert go("record", "game_flow", str(f), root) == 1  # (done)
    assert go("record", "game_flow", str(f), root, "--reopen", "a wrong header") == 0
    assert go("write", "game_flow", "--workspace", root) == 0
    capsys.readouterr()
    assert go("status", root, "--json") == 0
    assert "game_flow" in capsys.readouterr().out
    assert rewrite_write.current(ws.semantics(), "game_flow") is not None


@needs_kickass
def test_the_built_source_has_the_names_and_the_scan_says_what_is_left(
        ran: tuple[Ran, Workspace]) -> None:  # fmt: skip
    r, ws = ran
    rewrite_write.write(cli_rewrite.scene(ws), "game_flow", flow(r), "sha256:k",
                        answers.Store(ws.root / "store.jsonl"))  # fmt: skip
    assert cli.main(["analyze", str(ws.root)]) == 0
    assert cli.main(["build", str(ws.root)]) == 0
    src = (ws.root / "src" / "game_flow.asm").read_text()
    assert "ldx idx__state" in src and "// The game" in src and "data__state_color_list" in src
    hits = tool_names.scan(ws.root, Facts.load(ws))
    by = {(h.subject, h.cls) for h in hits}
    assert ("d:$0FF8", "accounted") in by and (f"d:{_a(r, 'state')}", "failure") not in by
    assert ("d:$2000", "failure") in by  # (`shared` was not asked: the whole program was)


# ---- the prose pages -----------------------------------------------------------------------------


def _doc(ws: Workspace, cite: str) -> None:
    sem = ws.semantics()
    sem["_program"]["docs"] = {"workings": {
        "key": "sha256:d", "version": 1, "sections": [
            {"title": "The loop", "intro": None, "claims": [
                {"id": "workings-1", "text": "The loop waits for the frame.", "cites": [cite],
                 "label": "Code", "test": None}]}],
        "open_questions": [{"question": "What else?", "cites": [cite]}]}}  # fmt: skip
    write_semantics(ws, sem)


@needs_kickass
def test_the_docs_context_edits_pages_and_keeps_what_they_said(ran: tuple[Ran, Workspace]) -> None:
    r, ws = ran
    cite = f"r:{_a(r, 'start')}"
    _doc(ws, cite)
    s = cli_rewrite.scene(ws)
    assert cli_rewrite.contexts(s)[-1] == "docs"
    final = cli_rewrite.final_facts(ws)
    text = rewrite_docs.build(s, final)
    assert "[workings-1] text: The loop waits" in text and "[question:workings:0]" in text

    def edit(k: str, f: str, v: str | None, c: str = cite) -> dict[str, Any]:
        return {"subject": k, "field": f, "value": v, "why": "So the code says.", "cites": [c]}

    a = {"context": "docs", "edits": [edit("workings-1", "text", "The main loop waits a frame."),
                                      edit("question:workings:0", "question", None)]}  # fmt: skip
    assert rewrite_docs.check(a, final) == []
    for code, bad in (("outside", edit("workings-9", "text", "x")),
                      ("unknown_cite", edit("workings-1", "text", "x", "ins:$FFFF")),
                      ("wording", edit("workings-1", "text", "As rc64 found.")),
                      ("no_value", edit("section:workings:0", "title", None))):  # fmt: skip
        got = rewrite_docs.check({"context": "docs", "edits": [bad]}, final)
        assert [x.code for x in got] == [code]
    before = ws.semantics()["_program"]["docs"]
    rewrite_docs.write(ws, a, "sha256:k")
    page = (ws.root / "docs" / "WORKINGS.md").read_text()
    assert "The main loop waits a frame." in page and "What else?" not in page
    assert rewritten.base(ws.semantics())["_program"]["docs"] == before
    # pages written after the rewrite use its names already: nothing to correct
    sem = ws.semantics()
    for rec in sem["_program"]["docs"].values():
        rec[rewritten.FINAL] = True
    write_semantics(ws, sem)
    assert "docs" not in cli_rewrite.contexts(cli_rewrite.scene(ws))


# ---- the triage ----------------------------------------------------------------------------------


def test_lines_in_another_order_and_a_settled_fix_round_carry() -> None:
    ans = {"claims": [{"cites": ["r:$0800"]}]}
    old = "# p\n## findings: a (2)\n[1] r:$0800 x\n[2] r:$0900 y\n## fix round\nrefuted: 1\n"
    new = "# p\n## findings: a (2)\n[2] r:$0900 y\n[1] r:$0800 x\n"
    t = program_triage.decide("doc-workings", old, new, ans)
    assert t.decision == triage.CARRY
    assert "the same lines in another order" in " ".join(t.reasons)
    # a new round, or another finding, is asked
    assert program_triage.decide("doc-workings", new, old, ans).decision == triage.REASK
    more = new + "[3] r:$0A00 z\n"
    assert program_triage.decide("doc-workings", new, more, ans).decision == triage.REASK


def test_a_value_spelled_another_way_is_no_other_line() -> None:
    head = "# rc64 rewrite packet\n\n## source: context `flow`\n"
    old = head + ("$1000         lda #$05                 // the first message\n"
                  "//--------------------------------------------------\n"
                  "$1002         .byte $01,$02            // two\n")  # fmt: skip
    new = head + ("$1000         lda #MSG_START  // the first message\n"
                  "$1002         .byte A_ONE,$02          // two\n")  # fmt: skip
    ans = {"edits": [{"subject": "r:$1000", "field": "header", "cites": ["ins:$1000"]}]}
    t = program_triage.decide("rewrite-flow", old, new, ans)
    assert (t.decision, t.changes) == (triage.CARRY, [])
    said = new.replace("the first message", "the last message")
    assert program_triage.decide("rewrite-flow", old, said, ans).decision == triage.QUESTION


def test_the_docs_packet_lists_by_address() -> None:
    rows = [{"subject": s, "n": n} for n, s in enumerate(("r:$1000", "d:$0900", "r:$1000", "x"))]
    assert [r["n"] for r in docs_packet.in_order(rows)] == [1, 0, 2, 3]


@needs_kickass
def test_the_hook_and_the_batch_know_the_contexts(ran: tuple[Ran, Workspace]) -> None:
    r, ws = ran
    f = cli_rewrite.answer_dir(ws, "game_flow") / "answer.json"
    f.parent.mkdir(parents=True)
    f.write_text(json.dumps(flow(r)))
    assert hooks._findings_answer(f) == []
    f.write_text(json.dumps({**flow(r), "keep": []}))
    assert "unanswered" in " ".join(hooks._findings_answer(f) or [])
    left = cli_rewrite.rewrite_status(ws)["left"]
    assert [x["subject"].split(":")[1] for x in left] == ["game_flow", "display", "shared"]
    assert "/re-rewrite" in batch.prompt(ws, [], "r1", None, pass_="rewrite")

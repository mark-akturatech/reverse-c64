"""The bug hunt: each kind of static signal firing and dropped, the packet, the
answer's checks, the status of a bug from its runs, the findings view, the triage, the hook, the
batch status, and the questions one page of the docs answers for another. Facts, answers and step
results are synthetic: no model is called and VICE never starts here."""

from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import run
from rc64.ai import (
    answers,
    bug_facts,
    bug_packet,
    bug_signals,
    bugs,
    claim_tests,
    docs,
    docs_md,
    docs_packet,
    docs_write,
    findings,
    poke_tests,
    pokes,
    program_triage,
    triage,
)
from rc64.ai.routine_write import findings_path
from rc64.facts import Facts
from rc64.load.image import Image
from rc64.semantics.lock import write as write_semantics
from rc64.store.records import Record
from rc64.store.workspace import Workspace

KEY = "sha256:" + "7" * 64
NEXT = "sha256:" + "6" * 64
SCRIPTS = {"idle": {"events": [], "frames": 500, "source": "idle"}}
FACTORS = bug_signals.factors()

# ---- signals, on facts written by hand ----------------------------------------------------------

Rows = list[tuple[str, str, dict[str, Any]]]


def _code(*lines: tuple[str, str], at: int = 0x1000, state: Any = None, **flags: Any) -> Rows:
    """One routine of three-byte instructions (`mnemonic`, `$operand` or ``), in one block."""
    sites = [f"${at + 3 * i:04X}" for i in range(len(lines))]
    out: Rows = [
        (f"ins:{s}", "ins", {"addr": s, "mn": mn, "len": 3, "op": int(op[1:], 16) if op else None})
        for s, (mn, op) in zip(sites, lines, strict=True)
    ]
    end = f"${at + 3 * len(lines):04X}"
    out.append((f"r:{sites[0]}", "routine", {"ranges": [[sites[0], end]]}))
    out.append(
        (f"block:{sites[0]}", "block", {"start": sites[0], "end": end, "ins": sites, "succ": []})
    )
    out += [(f"state:{s}", "state", {"state": {**(state or {}), **flags}}) for s in sites]
    return out


def _object(start: str, end: str, cls: str = "data") -> tuple[str, str, dict[str, Any]]:
    return (f"object:{start}", "object", {"start": start, "end": end, "class": cls})


def _xref(site: str, base: str, kind: str = "read", **more: Any) -> tuple[str, str, dict[str, Any]]:
    d = {"site": site, "base": base, "kind": kind, "mode": "abs", "index": None, "bounded": True,
         "ranges": [[base, base]], **more}  # fmt: skip
    return (f"xref:{site}", "xref", d)


def _profile(cell: str, **more: Any) -> tuple[str, str, dict[str, Any]]:
    return (f"cell_profile:{cell}", "cell_profile", {"cell": cell, **more})


def _context(rid: str, **more: Any) -> tuple[str, str, dict[str, Any]]:
    return (f"routine_context:{rid}", "routine_context", more)


def _signals(*rows: Any, load: bytes = b"") -> tuple[list[bug_signals.Signal], dict[str, int]]:
    flat: Rows = []
    for r in rows:
        flat += r if isinstance(r, list) else [r]
    img = Image()
    img.put(0x1000, load or bytes(0x800))
    facts = Facts([Record(i, t, "derived", d) for i, t, d in flat], {}, img)
    return bug_signals.compute(facts, FACTORS)


def _kinds(*rows: Any) -> list[str]:
    return [s.kind for s in _signals(*rows)[0]]


def test_values() -> None:
    assert bug_facts.values("$05") == {5}
    assert bug_facts.values("{$01,$02}") == {1, 2}
    assert bug_facts.values("?") is None and bug_facts.values("{$01,?}") is None


def test_index_past_end() -> None:
    code = _code(("sta", "$1200"), ("rts", ""))
    table, after = _object("$1200", "$1208"), _object("$1208", "$1210")

    def store(ranges: list[list[str]], **more: Any) -> Any:
        return _xref("$1000", "$1200", "write", mode="abx", index="x", ranges=ranges, **more)

    past = store([["$1200", "$120A"]])
    used = _profile("$1208", readers=["r:$1000"])
    rows, _ = _signals(code, table, after, used, past)
    assert [(s.kind, s.cells, s.consequence) for s in rows] == [
        ("index_past_end", ["$1208"], "memory")
    ]
    # into bytes nothing else uses: the table is longer than drawn, no signal
    assert _kinds(code, table, after, past) == []
    # one field of an array of records steps over its neighbours: no signal
    recs = store([["$1200", "$1201"], ["$1204", "$1205"], ["$1208", "$1209"]])
    assert _kinds(code, table, after, used, recs) == []
    # an index nothing limits (or one only its byte limits) is an unknown fact, counted
    rows, miss = _signals(code, table, after, used, store([], bounded=False))
    assert not rows and miss["index_past_end"] == 1
    rows, miss = _signals(code, table, after, used, store([["$1200", "$1300"]]))
    assert not rows and miss["index_past_end"] == 1
    # an access nothing places at all (bounded, and no range left): no signal, no crash
    assert _signals(code, table, after, used, store([]))[0] == []
    known = bug_facts.Known(Facts([], {}, Image()))
    assert bug_signals._past(known, 0x1000, True, [], [], "x") is None


def test_a_screen_store_into_the_sprite_pointers() -> None:
    code = _code(("sta", "$0700"), ("rts", ""))
    screen = ("vic_layout_fact:1", "vic_layout_fact", {"screen": "$0400"})
    x = _xref("$1000", "$0700", "write", mode="abx", index="x", ranges=[["$0700", "$0800"]])
    known = ("index_range:$1000", "index_range", {"site": "$1000"})
    rows, _ = _signals(code, screen, x, known)
    assert [s.cells for s in rows] == [["$07F8"]] and rows[0].strength >= 60
    short = _xref("$1000", "$0700", "write", mode="abx", index="x", ranges=[["$0700", "$07E8"]])
    assert _kinds(code, screen, short, known) == []


def test_a_picture_drawn_past_the_screen_in_a_run() -> None:
    code = _code(("sta", "$FFFF"), ("rts", ""))
    walk = ("store_reach:$1000", "store_reach",
            {"site": "$1000", "reach": "every", "routines": ["r:$1000"]})  # fmt: skip

    def ran(cells: int, pointers: list[int]) -> Any:
        w = {"screen": [["$0400", 0, 0, 0, cells]], "sprite_pointer": pointers}
        return (
            "run_profile:r:$1000",
            "run_profile",
            {"routine": "r:$1000", "scripts": {"idle": {"ran": True}}, "writes": w},
        )

    rows, _ = _signals(code, walk, ran(1000, [0, 1]))
    assert [s.kind for s in rows] == ["index_past_end"] and rows[0].reach == "ran"
    assert _kinds(code, walk, ran(1000, [])) == []
    assert _kinds(code, walk, ran(40, [0])) == []  # (it was not filling the screen)
    aimed = _xref("$1003", "$07F8", "write")
    assert _kinds(code, walk, aimed, ran(1000, [0])) == []  # (it sets them on purpose)


def test_read_before_write() -> None:
    code = _code(("lda", "$1300"), ("rts", ""), state={"$1300": "$00"})
    init = _context("r:$1100", phase="init")
    p = _profile("$1300", stores={"$03": ["$1100"]}, writers=["r:$1100"])
    x = _xref("$1000", "$1300")
    assert _kinds(code, x, p, init) == ["read_before_write"]
    # a start value the file gives, no code initialises: how a variable gets one
    assert _kinds(code, x, p) == []
    # the state is not known: counted
    blind = _code(("lda", "$1300"), ("rts", ""), state={"$1300": "?"})
    rows, miss = _signals(blind, x, p, init)
    assert not rows and miss["read_before_write"] == 1


def test_counter_wrap() -> None:
    code = _code(("inc", "$1300"), ("lda", "$1301"), ("rts", ""))
    p = {"steps": {"+1": ["$1000"]}, "indexes": ["$1200"]}
    assert _kinds(code, _profile("$1300", **p)) == ["counter_wrap"]
    assert _kinds(code, _profile("$1300", **p, compares=["$1010"])) == []
    proven = ("cell_range:$1300", "cell_range", {"cell": "$1300"})
    assert _kinds(code, _profile("$1300", **p), proven) == []
    clock = {"steps": {"+1": ["$1000"]}, "readers": ["r:$1000"]}
    assert _kinds(code, _profile("$1300", **clock)) == []  # (never set: it runs free)
    tested = _code(("inc", "$1300"), ("bne", "$1000"), ("rts", ""))
    assert _kinds(tested, _profile("$1300", **p)) == []


def test_unhandled_state() -> None:
    code = _code(("lda", "$1300"), ("rts", ""))
    m = {"form": "compare", "variable": "$1300", "load": "$1000", "states": [{"value": 1}]}
    p = _profile("$1300", stores={"$01": ["$1100"], "$04": ["$1110"]})
    rows, _ = _signals(code, ("state_machine:1", "state_machine", m), p)
    assert [s.kind for s in rows] == ["unhandled_state"] and "$04" in rows[0].why
    assert _kinds(code, ("state_machine:1", "state_machine", {**m, "default": "$1003"}), p) == []
    table = {
        "form": "table",
        "table": "$1200",
        "sites": ["$1000"],
        "stride": 2,
        "index": {"variable": "$1300", "scale": 1},
        "bound": {"count": 2, "basis": "compare"},
        "states": [{"index": 0, "target": "$1000"}, {"index": 1, "target": "$1777"}],
    }
    rows, _ = _signals(code, ("state_machine:2", "state_machine", table))
    assert ["no code" in s.why for s in rows] == [True]


def test_stale_operand() -> None:
    code = _code(("lda", "$1234"), ("rts", ""), state={"$1001": "$34"})
    d = {"ins": "$1000", "cell": "$1001", "mn": "lda", "role": "operand_lo", "writers": ["$1100"]}
    patched = ("patched_ins:$1000", "patched_ins", d)
    load = bytes([0xAD, 0x34, 0x12])
    rows, _ = _signals(code, patched, _profile("$1001", stores={"$50": ["$1100"]}), load=load)
    assert [s.kind for s in rows] == ["stale_operand"]
    # the assembled operand is one of the values its writers give
    rows, _ = _signals(code, patched, _profile("$1001", stores={"$34": ["$1100"]}), load=load)
    assert rows == []


def test_shared_unguarded() -> None:
    cls = ("cell_class:$1300", "cell_class", {"cell": "$1300", "irq_write": ["$1700"],
           "mainline_write": ["$1006"], "mainline_read": ["$1000"]})  # fmt: skip
    body = (("lda", "$1300"), ("adc", "$1400"), ("sta", "$1300"))
    assert "shared_unguarded" in _kinds(_code(*body, I="0", C="0"), cls)
    assert _kinds(_code(*body, I="1", C="0"), cls) == []
    one = _code(("lda", "$1300"), ("rts", ""), ("inc", "$1300"), I="0")
    assert _kinds(one, cls) == []  # (one instruction: nothing comes between)


def test_assumed_flag() -> None:
    assert _kinds(_code(("cmp", "$1300"), ("adc", "$1301"), C="?")) == ["assumed_flag"]
    assert _kinds(_code(("clc", ""), ("adc", "$1301"), C="0")) == []
    irq = _context("r:$1000", side="irq")
    code = _code(("clc", ""), ("adc", "$1301"), C="0", D="?")
    assert _kinds(code, irq) == []  # (no SED in the program)


def test_strength_order_and_threshold() -> None:
    a = _code(("cmp", "$1300"), ("adc", "$1301"), C="?")
    b = _code(("inc", "$1300"), ("lda", "$1301"), at=0x1100)
    p = _profile("$1300", steps={"+1": ["$1100"]}, indexes=["$1200"])
    rows, _ = _signals(a, b, p)
    assert [s.id for s in rows] == [s.id for s in _signals(a, b, p)[0]]
    assert [s.strength for s in rows] == sorted((s.strength for s in rows), reverse=True)
    assert bug_signals.by_routine(rows, 101) == {}
    assert set(bug_signals.by_routine(rows, 1)) == {"r:$1000", "r:$1100"}


# ---- on a workspace -----------------------------------------------------------------------------


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Workspace:
    r = run("lives_game")
    assert r.gate == "PASS"
    shutil.copytree(r.ws.root, tmp_path / "numbatprog")
    monkeypatch.setattr(pokes, "scripts", lambda _ws: SCRIPTS)
    w = Workspace(tmp_path / "numbatprog")
    sem = w.semantics()
    sem.setdefault("_program", {})["overview"] = {"identification": {"title": "Lives"}}
    write_semantics(w, sem)
    return w


def _place(ws: Workspace) -> tuple[str, str, str]:
    """(a routine, an instruction of it, a cell no expectation of another test reads)"""
    f = Facts.load(ws)
    rid = f.of("routine")[0].id
    return rid, f"ins:{rid[2:]}", "$C100"


def _t(expect: dict[str, Any], forced: bool = False) -> dict[str, Any]:
    t: dict[str, Any] = {"script": "idle", "frames": 100, "watch": [], "expect": expect}
    return {**t, "overrides": [{"addr": "$C200", "value": "$01"}]} if forced else t


def _bug(ins: str, cell: str, items: list[str] | None = None, **more: Any) -> dict[str, Any]:
    return {"items": items or [], "verdict": "bug", "title": "Lives go below zero",
            "visible": "yes", "what": "The count shows 255.", "why": "Nothing stops it.",
            "where": [ins[4:]], "cites": [ins],
            "test": _t({"kind": "value", "cell": cell, "value": "$FF"}), **more}  # fmt: skip


def _answer(ws: Workspace, rid: str, *vs: dict[str, Any]) -> dict[str, Any]:
    """An answer that dismisses every item of the packet the given verdicts leave."""
    f = Facts.load(ws)
    want = {s.id for s in bug_packet.routines(ws, f, also=[rid])[rid]}
    want |= {r["id"] for r in bug_packet.earlier(ws, f).get(rid, [])}
    left = sorted(want - {x for v in vs for x in v["items"]})
    no = {"items": left, "verdict": "not_a_bug", "title": "Cannot happen", "visible": None,
          "what": "It stays in range.", "why": "The loop ends first.", "where": [],
          "cites": [f"ins:{rid[2:]}"]}  # fmt: skip
    return {"verdicts": [*vs, *([no] if left else [])], "settled": [], "open_questions": []}


def _log(ws: Workspace, row: dict[str, Any]) -> None:
    p = findings_path(ws.root)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")


def _result(verdict: str, forced: bool = False) -> dict[str, Any]:
    return {"verdict": verdict, "reason": f"it {verdict}", "forced": forced, "run": "frames",
            "key": KEY, "source_run": "live"}  # fmt: skip


@needs_kickass
def test_packet_and_checks(ws: Workspace) -> None:
    rid, ins, cell = _place(ws)
    f = Facts.load(ws)
    text = bug_packet.build(ws, f, rid)
    assert text == bug_packet.build(ws, Facts.load(ws), rid)
    assert "## signals" in text and "## input scripts" in text and str(ws.root) not in text
    good = _answer(ws, rid, _bug(ins, cell))
    assert bugs.check(good, ws, f, rid) == []

    def codes(**more: Any) -> set[str]:
        a = copy.deepcopy(good)
        a["verdicts"][0].update(more)
        a["verdicts"][0] = {k: v for k, v in a["verdicts"][0].items() if v != "gone"}
        return {x.code for x in bugs.check(a, ws, f, rid)}

    assert "untested" in codes(test="gone")
    assert codes(test="gone", untested="it takes a second player") == set()
    assert "unknown_item" in codes(items=["signal:counter_wrap:$0001"])
    assert "unknown_cite" in codes(cites=["nonsense:1"])
    assert "no_cite" in codes(cites=[])
    assert "tool_name" in codes(what="sub_1234 counts on.")
    assert "test" in codes(verdict="unsure")  # (only a bug carries a test)
    assert "schema" in codes(where=[])
    reads = {"kind": "value", "cell": "$C200", "value": "$01"}
    assert "test" in codes(forced=_t(reads, forced=True))  # (it cannot fail)
    assert "test" in codes(test=_t({"kind": "jam"}, forced=True))  # (natural with overrides)
    assert "test" in codes(forced=_t({"kind": "jam"}))  # (forced with none)
    still = _t({"kind": "steady", "cell": cell})
    assert "test" in codes(test=still)  # (wrong only in some state: which?)
    assert codes(test={**still, "given": [{"cell": "$C101", "value": "$01"}]}) == set()
    _log(ws, {"kind": "bug", "subject": rid, "key": "", "text": "lives wrap", "cites": [ins]})


@needs_kickass
def test_status_natural_first(ws: Workspace, monkeypatch: pytest.MonkeyPatch,
                              tmp_path: Path) -> None:  # fmt: skip
    rid, ins, cell = _place(ws)
    jam = _t({"kind": "jam"}, forced=True)
    a = _answer(ws, rid, _bug(ins, cell, forced=jam))
    bugs.write(ws, Facts.load(ws), rid, a, KEY, KEY)
    store = answers.Store(tmp_path / "store.jsonl")
    says = {"test": "confirmed", "forced": "confirmed"}
    ran: list[str] = []

    def result(
        _ws: Any, _store: Any, _cid: str, t: dict[str, Any], bug: bool = False
    ) -> dict[str, Any]:
        assert bug  # (a bug's run has to show the fault)
        how = "forced" if claim_tests.forced(t) else "test"
        ran.append(how)
        return _result(says[how], how == "forced")

    monkeypatch.setattr(claim_tests, "result", result)

    def status() -> str:
        ran.clear()
        # (each case starts from the answer as written)
        sem = ws.semantics()
        for v in sem["_program"]["bugs"]["routines"][rid]["verdicts"]:
            v.pop("test_result", None)
            v.pop("forced_result", None)
        write_semantics(ws, sem)
        bugs.test(ws, Facts.load(ws), store, rid)
        rec = bugs.current(ws.semantics(), rid)
        assert rec is not None
        return str(rec["verdicts"][0]["bug_status"])

    assert status() == "confirmed" and ran == ["test"]
    says["test"] = "unconfirmed"
    assert status() == "confirmed_forced" and ran == ["test", "forced"]
    says["test"] = "refuted"  # (the input need not reach the fault)
    assert status() == "confirmed_forced"
    says["forced"] = "unconfirmed"
    assert status() == "suspected"
    fix = ws.semantics()["_program"]["bugs"]["routines"][rid]["fix"]
    assert [r["test"]["expect"]["kind"] for r in fix["refuted"]] == ["value"]  # (the natural one)
    says["forced"] = "refuted"
    assert status() == "not_reproduced"
    sem = ws.semantics()
    row = sem["_program"]["bugs"]["routines"][rid]["fix"]["refuted"][-1]
    assert row["patched"] == ["$C200: a byte of data"]
    branch = next(i for i in Facts.load(ws).ins().values() if i["mode"] == "rel")
    at = int(branch["addr"][1:], 16)
    over = [{"addr": f"${at + 1:04X}", "value": "$FF"}]
    assert "the distance of the branch" in bugs.patched(Facts.load(ws), {"overrides": over})[0]
    # a refuted forced test opens one fix round
    f = Facts.load(ws)
    assert "## fix round" in bug_packet.build(ws, f, rid, KEY)
    assert "## fix round" not in bug_packet.build(ws, f, rid, NEXT)
    bugs.write(ws, f, rid, a, NEXT, KEY)
    bugs.test(ws, Facts.load(ws), store, rid)
    rec = bugs.current(ws.semantics(), rid)
    assert rec is not None and rec["round"] == 2
    assert rec["verdicts"][0]["bug_status"] == "not_reproduced"
    monkeypatch.setattr(
        claim_tests, "result", lambda *_a, **_k: pytest.fail("a run of a written test")
    )
    bugs.write(ws, Facts.load(ws), rid, a, NEXT, KEY)
    assert bugs.current(ws.semantics(), rid) == rec


@needs_kickass
def test_replay_needs_the_stored_run(ws: Workspace, monkeypatch: pytest.MonkeyPatch,
                                     tmp_path: Path) -> None:  # fmt: skip
    rid, ins, cell = _place(ws)
    bugs.write(ws, Facts.load(ws), rid, _answer(ws, rid, _bug(ins, cell)), KEY, KEY)
    monkeypatch.setenv("RC64_AI_MODE", "replay")
    with pytest.raises(poke_tests.TestMiss):
        bugs.test(ws, Facts.load(ws), answers.Store(tmp_path / "none.jsonl"), rid)


@needs_kickass
def test_findings_view(ws: Workspace) -> None:
    rid, ins, cell = _place(ws)

    def view() -> list[dict[str, Any]]:
        return [r for r in findings.current(ws.root, Facts.load(ws)) if r["kind"] == "bug"]

    bugs.write(ws, Facts.load(ws), rid, _answer(ws, rid, _bug(ins, cell)), KEY, KEY)
    assert [r["hunt"]["title"] for r in view()] == ["Lives go below zero"]
    lines = docs_packet.finding_lines(view(), ("bug",))
    assert any("suspected" in ln for ln in lines)
    # the bugs page needs no listing of a routine whose bugs were judged with it in hand
    _log(ws, {"kind": "bug", "subject": rid, "key": KEY, "text": "lives wrap", "cites": [ins]})
    assert f"## listing {rid}" not in docs_packet.build(ws, Facts.load(ws), "bugs")
    # a dismissed lead is no bug finding, and a re-answer takes the earlier bug out of the view
    bugs.write(ws, Facts.load(ws), rid, _answer(ws, rid), NEXT, NEXT)
    assert view() == []


@needs_kickass
def test_plan_and_batch_status(ws: Workspace) -> None:
    import argparse  # noqa: PLC0415

    from rc64 import cli_bugs_ai as cli  # noqa: PLC0415

    rid, ins, cell = _place(ws)
    ns = argparse.Namespace(workspace=str(ws.root), routine=rid, routines=rid)
    row = next(r for r in cli.plan_rows(ws, ns) if r["routine"] == rid)
    assert row["state"] == "ask" and row["tokens"] > 0
    assert [x["subject"] for x in cli.bugs_status(ws, {rid})["left"]] == [rid]
    c = cli._context(ns)
    bugs.write(ws, c["facts"], rid, _answer(ws, rid, _bug(ins, cell)), c["key"], c["base_key"])
    rows = cli.plan_rows(ws, ns)
    assert [(r["routine"], r["state"], r["tokens"], r["tests_left"]) for r in rows] == [
        (rid, "written", 0, 1)
    ]
    assert cli.bugs_status(ws, {rid})["fixpoint"]


@needs_kickass
def test_hook(ws: Workspace) -> None:
    from rc64 import hooks  # noqa: PLC0415

    rid, ins, cell = _place(ws)
    p = ws.dir / "ai" / "bugs" / rid[3:] / "answer.json"
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps(_answer(ws, rid, _bug(ins, cell, what="sub_1234 wraps."))))
    got = hooks.post_tool({"tool_input": {"file_path": str(p)}})
    assert got is not None and "tool_name" in json.dumps(got)
    p.write_text(json.dumps(_answer(ws, rid, _bug(ins, cell))))
    assert hooks.post_tool({"tool_input": {"file_path": str(p)}}) is None


def _ran(watches: dict[str, list[tuple[int, str]]], reason: str = "frames") -> poke_tests.Run:
    """A run whose watches held the given (frame, value)s."""
    rows = []
    for name, vs in watches.items():
        steps = [{"frame": f, "old": vs[i][1], "new": v, "pc": "$1000"}
                 for i, (f, v) in enumerate(vs[1:])]  # fmt: skip
        rows.append({"watch": name, "value": vs[-1][1], "frames": steps})
    v = {"timeline": rows, "stop": {"reason": reason}, "frames": 100, "executed": []}
    return poke_tests.Run("s", {"variants": [v]}, None, "live")


def test_a_run_has_to_show_the_fault() -> None:
    zero = _t({"kind": "at", "cell": "$C010", "value": "$00", "addr": "$1234"})
    still = _ran({"cC010": [(0, "$00")]}, "pc $1234")
    assert claim_tests.verdict(zero, still)[0] == "confirmed"
    assert claim_tests.empty(zero, still)  # (so from the start: it proves nothing)
    moved = _ran({"cC010": [(0, "$05"), (9, "$00")]}, "pc $1234")
    assert claim_tests.empty(zero, moved) is None
    # the state it is about, held together or not
    both = [{"cell": "$C020", "value": "$01"}, {"cell": "$C021", "value": "$02"}]
    steady = {**_t({"kind": "steady", "cell": "$C010"}), "given": both}
    apart = _ran({"cC010": [(0, "$00")], "cC020": [(0, "$01"), (5, "$09")],
                  "cC021": [(0, "$00"), (8, "$02")]})  # fmt: skip
    got = claim_tests.verdict(steady, apart)
    assert got[0] == "unconfirmed" and "never held together" in got[1]
    met = _ran({"cC010": [(0, "$00")], "cC020": [(0, "$01"), (9, "$09")],
                "cC021": [(0, "$00"), (8, "$02")]})  # fmt: skip
    assert claim_tests.verdict(steady, met)[0] == "confirmed"
    assert claim_tests.empty(steady, met) is None
    assert any("cC020 started $01; frame 9: $09" in w for w in claim_tests.watched(met))
    assert claim_tests.problems({**steady, "given": [{"cell": "x"}]}, {"idle"})
    assert "while `$C020` = `$01` and `$C021` = `$02`" in docs_write._test_words(steady)


def test_a_crash_in_the_test_is_no_refutation(monkeypatch: pytest.MonkeyPatch, ws: Workspace,
                                               tmp_path: Path) -> None:  # fmt: skip
    crashed = _ran({"cC010": [(0, "$00")]}, "jam")
    monkeypatch.setattr(claim_tests, "run", lambda *_a: crashed)
    t = _t({"kind": "value", "cell": "$C010", "value": "$01"})
    store = answers.Store(tmp_path / "s.jsonl")
    got = claim_tests.result(ws, store, "x", t, bug=True)
    assert got["verdict"] == "unconfirmed" and got["empty"] and "crashed" in got["reason"]
    # it got there, but not in the state it names
    away = _ran({"cC010": [(0, "$00"), (3, "$01")], "cC020": [(0, "$07")]})
    monkeypatch.setattr(claim_tests, "run", lambda *_a: away)
    got = claim_tests.result(ws, store, "x", {**t, "given": [{"cell": "$C020", "value": "$01"}]},
                             bug=True)  # fmt: skip
    assert got["verdict"] == "unconfirmed" and got["empty"]


def test_triage_of_a_moved_answer() -> None:
    old = ("# p\n## signals (1)\n[signal:a] strength 30: x [ins:$1000]\n## drafts: callers\n"
           "r:$1000 draw_map: Draws.\n")  # fmt: skip

    def decide(new: str) -> str:
        return program_triage.decide("bugs", old, new, {"verdicts": []}).decision

    assert decide(old.replace("draw_map", "draw_tile_map")) != triage.REASK
    more = old.replace("## drafts", "[signal:b] strength 20: y [ins:$1003]\n## drafts")
    assert decide(more) == triage.REASK
    # a new fix round asks; one the answer already met, in other words, does not
    told = old + "## fix round\nThe test shows $01, not $02.\n"
    assert decide(told) == triage.REASK
    t = program_triage.decide("bugs", told, told.replace("shows", "found"), {"verdicts": []})
    assert t.decision == triage.CARRY


# ---- one page of the docs answers another ------------------------------------------------------


@needs_kickass
def test_a_question_another_page_answers(ws: Workspace) -> None:
    rid, ins, cell = _place(ws)
    ask = "Does the count stop at zero?"
    working = {"sections": [{"title": "Lives", "intro": None, "claims": [
        {"text": "Whether the count stops is not known.", "kind": "structure", "cites": [ins]},
        {"text": "The count is probably kept for the panel.", "kind": "structure",
         "cites": [rid]}]}],
        "bugs": [], "open_questions": [{"question": ask, "cites": [ins]},
                                       {"question": "Who wrote it?", "cites": [ins]}]}  # fmt: skip
    rec = docs_write.write(ws, Facts.load(ws), "workings", working, KEY, KEY)
    doubt, weak = (f"claim:{c['id']}" for c in rec["sections"][0]["claims"])
    found = {"sections": [], "open_questions": [], "bugs": [
        {"finding": None, "verdict": "kept", "title": "Lives go below zero", "visible": "yes",
         "what": "The count shows 255.", "why": "Nothing stops it.", "where": [ins[4:]],
         "cites": [ins], "test": _t({"kind": "value", "cell": cell, "value": "$FF"})}]}  # fmt: skip
    b = docs_write.write(ws, Facts.load(ws), "bugs", found, KEY, KEY)
    by = f"claim:{b['bugs'][0]['id']}"
    f = Facts.load(ws)
    qid = bug_packet.question_id("workings", ask)
    packet = docs_packet.build(ws, f, "readme")
    assert f"[{qid}] WORKINGS.md: {ask}" in packet
    readme = {
        "sections": [
            {
                "title": "Lives",
                "intro": None,
                "claims": [{"text": "A small game.", "kind": "structure", "cites": [by]}],
            }
        ],
        "bugs": [],
        "open_questions": [],
        "settled": [
            {"open": qid, "by": by, "text": None},
            {"open": doubt, "by": by, "text": "The count does not stop at zero."},
        ],
    }
    assert docs.check(readme, ws, f, "readme") == []

    def codes(row: dict[str, Any]) -> set[str]:
        return {x.code for x in docs.check({**readme, "settled": [row]}, ws, f, "readme")}

    assert "unknown_cite" in codes({"open": "question:00000000", "by": by, "text": None})
    assert "schema" in codes({"open": doubt, "by": by, "text": None})
    assert "not_shown" in codes({"open": qid, "by": weak, "text": None})
    docs_write.write(ws, f, "readme", readme, KEY, KEY)
    page = docs_write.path_of(ws, "workings").read_text()
    assert ask not in page and "Who wrote it?" in page
    assert "is not known" not in page
    assert "The count does not stop at zero." in page and "BUGS.md" in page
    # the record keeps what was written
    kept = docs_write.current(ws.semantics(), "workings")
    assert kept is not None and len(kept["open_questions"]) == 2


@needs_kickass
def test_bugs_page_order(ws: Workspace) -> None:
    """What a player would see comes first, then what play itself showed, then the writer's
    order."""

    def bug(title: str, visible: str, forced: bool) -> dict[str, Any]:
        return {"id": title, "title": title, "verdict": "kept", "visible": visible, "what": "W.",
                "why": "Y.", "where": [], "cites": [],
                "result": _result("confirmed", forced)}  # fmt: skip

    rec: dict[str, Any] = {"bugs": [bug("hidden", "no", False), bug("Forced", "yes", True),
                    bug("first", "yes", False), bug("second", "yes", False)]}  # fmt: skip
    sh = docs_write.Shown(ws, Facts.load(ws))
    text = "\n".join(docs_md.bug_lines(rec, sh, docs_md.Notes(sh)))
    # what the page lists as suspected or as no bug is not asked again under "Still open"
    away = {"verdict": "unconfirmed", "reason": "not reached"}
    asked: dict[str, Any] = {"sections": [], "open_questions": [], "bugs": [
        {**bug("hidden", "no", False), "result": away},
        {**bug("innocent", "no", False), "verdict": "dismissed",
         "result": {**away, "verdict": "refuted"}}]}  # fmt: skip
    still = "\n".join(docs_write.still_open(asked, sh, ws))
    assert "hidden" not in still and "innocent" not in still
    at = [text.index(t) for t in ("first", "second", "Forced", "hidden")]
    assert at == sorted(at)

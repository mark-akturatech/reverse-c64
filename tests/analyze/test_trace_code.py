"""The analysis takes executed code from the trace records: code reached only
through an unresolved jump becomes a routine, a decode inside an executed instruction is
retracted and named, a proven routine no run executed is unchanged, and a simulated run gives
`inferred` entries only. The trace files are hand-made beside a small program."""

from __future__ import annotations

from conftest import needs_kickass
from programs import Ran, rerun, run
from rc64.analyze.util import parse_hex
from tracehelp import hand_trace, save_traces, with_traces

pytestmark = needs_kickass
RAN = ("start", "start+3", "start+4", "over", "odd+2", "odd+5", "odd+8")
HIDDEN = ("hidden", "again", "again+3", "again+4", "again+6")


def _traced(recorder: str, labels: tuple[str, ...] = RAN + HIDDEN) -> tuple[Ran, Ran]:
    base = run("trace_hidden")
    return base, with_traces(base, {"t": hand_trace(base, recorder, labels)})


def _ins(r: Ran, a: int) -> list[str]:
    return [i.authority for i in r.of("ins") if parse_hex(i.data["addr"]) == a]


def test_code_after_an_unresolved_jump_becomes_a_routine() -> None:
    base, r = _traced("vice")
    hidden = base.sym("hidden")
    assert [a for a in _ins(base, hidden) if a != "inferred"] == []
    assert not any(x.data["entry"] == f"${hidden:04X}" for x in base.of("routine"))
    assert r.gate == "PASS"
    assert _ins(r, hidden) == ["observed"] and _ins(r, base.sym("again") + 6) == ["observed"]
    (e,) = [x for x in r.of("entry") if x.data["addr"] == f"${hidden:04X}"]
    assert e.authority == "observed" and e.data["sources"] == ["trace_exec"]
    assert e.data["proven"] is True
    (rt,) = [x for x in r.of("routine") if x.data["entry"] == f"${hidden:04X}"]
    assert rt.authority == "observed"
    o = r.obj(hidden)
    assert o.data["class"] == "code" and o.authority == "observed"
    # one entry for the executed code no entry led into, not one per executed instruction
    assert [x.data["addr"] for x in r.of("entry") if "trace_exec" in x.data["sources"]] == [
        f"${base.sym('start'):04X}",
        f"${hidden:04X}",
    ]
    assert not r.get("directives:main")


def test_a_misaligned_decode_is_retracted_and_named() -> None:
    base, r = _traced("vice")
    over, odd = base.sym("over"), base.sym("odd")
    assert _ins(base, odd) == ["derived"] and _ins(base, over) == ["derived"]
    assert r.gate == "PASS"
    assert _ins(r, odd) == [] and _ins(r, over) == ["observed"]
    (u,) = [x for x in r.unknowns("trace_conflict") if x.type == "unknown.walk"]
    assert u.authority == "observed"
    assert u.data["where"] == f"${odd:04X}"
    assert u.data["detail"]["executed"] == f"${over:04X}" and u.data["detail"]["runs"] == ["t"]
    assert u.data["detail"]["from"] == [f"${base.sym('start') + 4:04X}"]
    assert f"ins:${base.sym('start') + 4:04X}" in u.supports
    assert not [x for x in r.of("overlap_entry") if x.data["addr"] == f"${odd:04X}"]


def test_a_proven_routine_no_run_executed_is_unchanged() -> None:
    base, r = _traced("vice")
    proven = base.sym("proven")
    # (its states are not compared: the retracted decode at `odd` was one of the two paths
    # into it, so the carry it is entered with is no longer both values)
    for t in ("ins", "block", "routine", "object", "summary"):
        was = [(x.id, x.authority, x.data) for x in base.of(t) if f"${proven:04X}" in x.id]
        now = [(x.id, x.authority, x.data) for x in r.of(t) if f"${proven:04X}" in x.id]
        assert was and was == now, t
    assert _ins(r, proven) == ["derived"]


def test_a_simulated_run_gives_inferred_entries_only() -> None:
    base, r = _traced("machine")
    hidden, odd = base.sym("hidden"), base.sym("odd")
    assert r.gate == "PASS"
    (e,) = [x for x in r.of("entry") if x.data["addr"] == f"${hidden:04X}"]
    assert e.authority == "inferred" and e.data["sources"] == ["trace_exec_simulated"]
    assert e.data["proven"] is False
    assert _ins(r, hidden) == ["inferred"]
    # nothing proven moved: the overlap stays, no conflict is raised, no record is observed
    assert _ins(r, odd) == ["derived"] and r.unknowns("trace_conflict") == []
    seen = {x.id for x in r.res.view.all() if x.authority == "observed"}
    assert seen == {x.id for x in base.res.view.all() if x.authority == "observed"}
    (s,) = [x for x in r.of("entry") if x.data["addr"] == f"${base.sym('start'):04X}"]
    assert s.authority == "derived" and "trace_exec_simulated" in s.data["sources"]


def test_a_data_object_over_executed_code_loses_and_is_named() -> None:
    base, r = _traced("vice")
    hidden = base.sym("hidden")
    # statically the routine's first bytes are the table `proven` copies to the screen
    assert base.obj(hidden).data["class"] == "data"
    assert r.obj(hidden).data["class"] == "code" and r.gate == "PASS"
    found = [u for u in r.unknowns("trace_conflict") if u.type == "unknown.resolve"]
    us = {u.data["detail"]["claim"]: u for u in found}
    u = us[f"copy:${hidden:04X}>$0400"]
    assert u.type == "unknown.resolve" and u.authority == "observed"
    assert u.data["detail"]["executed"] == f"ins:${hidden:04X}"
    assert set(u.supports) == {f"ins:${hidden:04X}", f"copy:${hidden:04X}>$0400"}
    # a simulated run retracts nothing: the table stays a table
    _b, sim = _traced("machine")
    assert sim.obj(hidden).data["class"] == "data" and sim.unknowns("trace_conflict") == []


def test_a_directive_over_executed_code_stands_and_is_named() -> None:
    base = run("trace_hidden")
    hidden = base.sym("hidden")
    root = save_traces(base, {"t": hand_trace(base, "vice", RAN + HIDDEN)})
    r = rerun(
        base,
        directives={"force_data": [{"start": "{hidden}", "end": "{hidden+2}", "kind": "bytes"}]},
        root=root,
    )
    assert r.gate == "PASS" and r.obj(hidden).data.get("pinned") is True
    found = [x for x in r.unknowns("trace_conflict") if x.type == "unknown.resolve"]
    (u,) = [x for x in found if x.data["detail"]["claim"].startswith("pinned")]
    assert u.data["detail"]["executed"] == f"ins:${hidden:04X}"
    assert u.data["detail"]["outcome"] == "the directive stands"


SKIP: tuple[str, ...] = ("start", "start+3", "start+4", "start+6", "skip", "two+2", "two+5")
SKIP += ("real", "real+2", "real+5", "noret", "noret+1", "noret+2", "noret+3", "noret+5")
SKIP += ("noret+6", "noret+7")


def test_an_executed_skip_keeps_the_instruction_it_steps_over() -> None:
    base = run("trace_skip")
    r = with_traces(base, {"t": hand_trace(base, "vice", SKIP)})
    assert r.gate == "PASS"
    assert _ins(r, base.sym("skip")) == ["observed"] and _ins(r, base.sym("two")) == ["derived"]
    assert [x.data["where"] for x in r.unknowns("trace_conflict")] == [
        f"${base.sym('real') + 1:04X}"
    ]


def test_the_path_that_fell_into_executed_code_is_demoted_and_its_cause_named() -> None:
    base = run("trace_skip")
    junk, real = base.sym("junk"), base.sym("real")
    # statically the call may return (its stack depth is not known: walked on a guess):
    # `junk` reads as LDA #$A2 and a BRK follows inside `real`
    assert _ins(base, junk) == ["inferred"] and _ins(base, real + 1) == ["inferred"]
    assert [u.data["where"] for u in base.unknowns("return_address")] == [f"${junk - 3:04X}"]
    r = with_traces(base, {"t": hand_trace(base, "vice", SKIP)})
    assert _ins(r, real + 1) == [] and _ins(r, junk) == ["inferred"]
    assert _ins(r, real) == ["observed"] and r.obj(real).authority == "observed"
    (u,) = r.unknowns("trace_conflict")
    assert u.data["detail"]["from"] == [f"${junk:04X}"]
    assert u.data["detail"]["suspects"] == [f"${junk - 3:04X}"]  # the call that does not return


def test_a_head_that_comes_back_stays_for_the_run() -> None:
    """Whether execution's entry point is reached from the program's own entries can depend
    on what the entry itself brings (Archon: the banking its routine sets decides whether a
    jump elsewhere reaches it). Dropped and found again, it would alternate for ever and the
    runner would freeze the entry over a head that is gone (an integrity error): the second
    time it is found, it stays."""
    from types import SimpleNamespace  # noqa: PLC0415

    from rc64.analyze.base import StoreView  # noqa: PLC0415
    from rc64.analyze.code import walk_trace  # noqa: PLC0415
    from rc64.analyze.code.walk import Walk  # noqa: PLC0415
    from rc64.analyze.trace_use import Ran  # noqa: PLC0415
    from rc64.store.records import Record  # noqa: PLC0415

    main, head = 0x1000, 0x2000
    entry = Record("entry:$1000", "entry", "derived", {"addr": "$1000", "sources": ["basic_sys"]})
    ran = Ran(weak={head: "trace_exec:$2000"})
    view = StoreView()
    apart = SimpleNamespace(edges={}, ins={main: None, head: None})
    joined = SimpleNamespace(edges={(main, head, "jump"): {}}, ins={main: None, head: None})

    def heads(ws: SimpleNamespace) -> list[str]:
        return [r.id for r in walk_trace.heads(Walk(), ws, ran, [entry], view)]

    assert heads(apart) == ["exec_head:$2000"]
    assert heads(joined) == []  # reached from the program's entry: no head needed
    assert heads(joined) == []
    assert heads(apart) == ["exec_head:$2000"]  # back again: from here on it stays
    assert heads(joined) == ["exec_head:$2000"]
    assert heads(apart) == ["exec_head:$2000"]
    # another analysis starts clean
    assert [r.id for r in walk_trace.heads(Walk(), joined, ran, [entry], StoreView())] == []

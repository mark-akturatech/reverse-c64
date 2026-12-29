"""What the context packet says must be what the program does (`packet-truth`).

A store whose address no run lists has a `store_reach` record (its reach, or why it reaches
every cell); a summary that havocs names where its havoc comes from and how far it reaches, and
a call keeps the caller's cells outside that reach.
"""

from __future__ import annotations

import functools
from typing import Any

from conftest import needs_kickass
from programs import Ran, run, run_snapshot
from rc64.analyze.util import hx, parse_hex

pytestmark = needs_kickass


@functools.cache
def havoc() -> Ran:
    r = run("havoc_reach")
    assert r.gate == "PASS", "the rebuilt program is not byte-identical"
    assert r.res.converged, f"did not converge ({r.res.still_changing})"
    return r


def data(r: Ran, rid: str) -> dict[str, Any]:
    x = r.get(rid)
    assert x is not None, f"no {rid}"
    return x.data


def summary(r: Ran, label: str) -> dict[str, Any]:
    return data(r, f"summary:{hx(r.sym(label))}")


# ---- D1: the reach of a store is a record ---------------------------------------------------


def test_a_pointer_two_callers_set_has_a_bounded_reach_per_context() -> None:
    r = havoc()
    sr = data(r, f"store_reach:{hx(r.sym('cl'))}")
    assert sr["routines"] == [f"r:{hx(r.sym('clear'))}"]
    assert sr["pointer"] == ["$00FB", "$00FC"]
    assert sr["reach"] == [["$0400", "$07FF"], ["$0C00", "$0FFF"]]
    assert "reason" not in sr
    per = {tuple(c["reach"][0]) for c in sr["contexts"]}
    assert per == {("$0400", "$07FF"), ("$0C00", "$0FFF")}


def test_a_pointer_stepped_with_no_bound_reaches_every_cell_and_names_the_inc() -> None:
    r = havoc()
    sr = data(r, f"store_reach:{hx(r.sym('st'))}")
    assert sr["reach"] == "every" and sr["reason"] == "pointer"
    hi = next(b for b in sr["bytes"] if b["cell"] == "$00FE")
    inc = hx(r.sym("st") + 5)  # (`inc $fe`, after `sta ($fd),y / iny / bne st`)
    assert hi["why"] == "writers" and hi["writers"] == [inc]
    # the store reaches its own pointer: the low byte is unknown from there
    lo = next(b for b in sr["bytes"] if b["cell"] == "$00FD")
    assert hx(r.sym("st")) in lo["reached_by"]


def test_why_every_names_no_state_and_mode() -> None:
    from rc64.analyze.state.havoc import why_every

    class Env:
        reach_all = False

    class Ins:
        operand, mode = 0xFB, "izy"

    got = why_every(Ins(), [None], Env(), lambda c: None, {}, lambda c: [])  # type: ignore[arg-type,return-value]
    assert got == {"reason": "no_state"}
    Ins.mode = "ind"
    assert why_every(Ins(), [], Env(), lambda c: None, {}, lambda c: [])["reason"] == "mode"  # type: ignore[arg-type,return-value]
    Env.reach_all = True
    assert why_every(Ins(), [], Env(), lambda c: None, {}, lambda c: [])["reason"] == "unsettled"  # type: ignore[arg-type,return-value]


# ---- D2: a summary names its havoc and bounds it ----------------------------------------------


def test_a_store_of_its_own_and_a_callee_are_havoc_sources() -> None:
    r = havoc()
    clear = summary(r, "clear")
    assert clear["havoc_from"] == [{"kind": "unlisted", "site": hx(r.sym("cl"))}]
    assert clear["havoc_reach"] == [["$0400", "$07FF"], ["$0C00", "$0FFF"]]
    low = summary(r, "low")
    assert low["havoc_from"] == [{"kind": "call", "routine": f"r:{hx(r.sym('clear'))}"}]
    assert low["havoc_reach"] == clear["havoc_reach"]


def test_one_unbounded_source_makes_the_reach_every_cell() -> None:
    r = havoc()
    both = summary(r, "both")
    assert both["havoc_reach"] == "every"
    assert {c["routine"] for c in both["havoc_from"]} == {
        f"r:{hx(r.sym('low'))}",
        f"r:{hx(r.sym('step'))}",
    }


def test_too_many_bounded_stores_is_a_weak_overflow_with_their_ranges() -> None:
    r = havoc()
    many = summary(r, "many")
    assert [c["kind"] for c in many["havoc_from"]] == ["weak_overflow"]
    assert many["havoc_reach"] == [["$2000", "$38FF"]]


def test_a_call_keeps_the_callers_cells_outside_the_havoc_reach() -> None:
    r = havoc()
    st = data(r, f"state:{hx(r.sym('kept'))}")["state"]
    assert st["$0002"] == "$05" and st["$C000"] == "$01"
    assert st.get("$0428", "?") == "?"  # (inside the clear's reach: unknown)


# ---- D4: a filler kind never names a written cell ---------------------------------------------


@functools.cache
def filler() -> Ran:
    r = run("filler_variable")
    assert r.gate == "PASS"
    return r


def label(r: Ran, a: int) -> dict[str, Any]:
    return data(r, f"label:{hx(a)}")


def test_a_written_cell_at_the_start_of_a_zero_run_is_a_variable() -> None:
    r = filler()
    a = r.sym("param")
    assert label(r, a)["name"] == f"dat_variable_{a:04x}" and label(r, a)["tier"] == "auto"
    kinds = {o.data.get("kind") for o in r.objects_at(a)}
    assert "padding" in kinds  # (the object keeps its kind)


def test_padding_only_read_or_written_through_an_index_stays_padding() -> None:
    r = filler()
    for name in ("quiet", "table"):
        a = r.sym(name)
        got = r.get(f"label:{hx(a)}")
        assert got is None or not got.data["name"].startswith("dat_variable_"), name


# ---- D5: a resume PC that other flow reaches opens no routine ---------------------------------


@functools.cache
def resumed() -> Ran:
    r = run_snapshot("snap_resume_loop", pc="wait_beq", entries=("start",))
    assert r.gate == "PASS"
    assert r.res.converged, f"did not converge ({r.res.still_changing})"
    return r


def test_a_resume_pc_in_reached_flow_heads_no_routine() -> None:
    r = resumed()
    pc, owner = r.sym("wait_beq"), r.sym("run")
    assert r.get(f"r:{hx(pc)}") is None
    assert r.get(f"entry:{hx(pc)}") is not None  # (still an entry for the walk)
    rr = data(r, f"r:{hx(owner)}")
    assert rr["resumes"] == [hx(pc)]
    assert any(parse_hex(b) <= pc for b in rr["blocks"])


def test_the_start_state_joins_at_the_resume_pc() -> None:
    r = resumed()
    st = data(r, f"state:{hx(r.sym('wait_beq'))}")["state"]
    assert st["X"] == "{$00,$14}"  # (the snapshot's X joined with what `start` brings)
    # a summary run does not join it: `run` hands X back unchanged
    assert data(r, f"summary:{hx(r.sym('run'))}")["regs"].get("X") == "preserves"


def test_a_resume_pc_nothing_else_reaches_heads_a_program_routine() -> None:
    r = run_snapshot("snap_resume_loop", pc="lone_beq", entries=("start",))
    assert r.gate == "PASS"
    rr = data(r, f"r:{hx(r.sym('lone_beq'))}")
    assert rr["kind"] == "program" and not rr.get("resumes")


def test_a_resume_pc_that_is_a_call_target_heads_its_routine() -> None:
    r = run_snapshot("snap_resume_loop", pc="run", entries=("start",))
    assert r.gate == "PASS"
    assert r.get(f"r:{hx(r.sym('run'))}") is not None

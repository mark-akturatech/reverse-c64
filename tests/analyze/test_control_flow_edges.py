"""Control-flow edges the stack, self-modification and interrupt chains decide
(`control-flow-edges`), on purpose-built programs from the owner's edge-case review."""

from __future__ import annotations

from typing import Any

from conftest import needs_kickass
from programs import Ran, run
from rc64.analyze.util import hx

pytestmark = needs_kickass


def ok(name: str) -> Ran:
    r = run(name)
    assert r.gate == "PASS", f"{name}: the rebuilt program is not byte-identical"
    assert r.res.converged, f"{name}: did not converge ({r.res.still_changing})"
    return r


def ins_auth(r: Ran, a: int) -> str | None:
    x = r.get(f"ins:{hx(a)}")
    return None if x is None else x.authority


def routine(r: Ran, label: str) -> dict[str, Any]:
    x = r.get(f"r:{hx(r.sym(label))}")
    assert x is not None, label
    return x.data


def edge(r: Ran, src: int, dst: int, kind: str) -> str | None:
    x = r.get(f"edge:{hx(src)}>{hx(dst)}:{kind}")
    return None if x is None else x.authority


def chain(r: Ran) -> list[tuple[str, list[int]]]:
    (c,) = r.of("irq_chain")
    return [(s["handler"], s["lines"]) for s in c.data["schedule"]]


# ---- the stack: where RTS and RTI go -------------------------------------------------------


def test_a_routine_that_drops_its_return_address_returns_to_its_callers_caller() -> None:
    r = ok("cfe_pop")
    child = routine(r, "child")
    assert child["no_return"] and child["exits"] == [
        {"site": hx(r.sym("child") + 7), "kind": "above"}
    ]
    assert routine(r, "parent")["returns"]
    after = r.sym("start") + 3  # `inc $d020` after `jsr parent`
    assert ins_auth(r, after) == "derived"
    assert ins_auth(r, r.sym("parent") + 3) is None  # the junk after `jsr child`
    assert not r.unknowns("bad_path")


def test_one_pulled_byte_leaves_the_return_address_unknown() -> None:
    r = ok("cfe_pop_one")
    assert routine(r, "child")["exits"][0]["kind"] == "unknown"
    site = r.sym("parent")
    assert edge(r, site, site + 3, "fallthrough") == "inferred"
    assert [u.data["where"] for u in r.unknowns("return_address")] == [
        hx(r.sym("start")),
        hx(site),
    ]


def test_a_dropping_routine_called_from_two_sites() -> None:
    r = ok("cfe_pop_sites")
    assert routine(r, "drop")["no_return"]
    assert routine(r, "one")["returns"] and routine(r, "two")["returns"]
    assert ins_auth(r, r.sym("one") + 5) is None and ins_auth(r, r.sym("two") + 5) is None
    assert ins_auth(r, r.sym("start") + 3) == "derived"  # after `jsr one`
    assert ins_auth(r, r.sym("start") + 9) == "derived"  # after `jsr two`
    assert not r.unknowns("bad_path")


def test_every_way_out_re_pushes_so_the_junk_after_the_call_is_not_walked() -> None:
    r = ok("cfe_push")
    assert routine(r, "redirect")["no_return"]
    assert ins_auth(r, r.sym("start") + 3) is None
    assert edge(r, r.sym("redirect") + 8, r.sym("there"), "rts_dispatch") == "derived"
    assert ins_auth(r, r.sym("there")) == "derived"
    assert not r.unknowns("bad_path")


def test_rti_to_pushed_bytes_is_a_jump_to_the_word() -> None:
    r = ok("cfe_rti")
    rti = r.sym("start") + 7
    assert edge(r, rti, r.sym("target"), "rts_dispatch") == "derived"
    assert ins_auth(r, r.sym("target")) == "derived"
    (x,) = routine(r, "start")["exits"]
    assert x == {"site": hx(rti), "kind": "pushed", "target": hx(r.sym("target")), "via": "rti"}


def test_a_handler_that_stores_its_own_return_address() -> None:
    r = ok("cfe_irqret")
    after = r.sym("after")
    v = r.get(f"vector_value:frame>{hx(after)}@{hx(r.sym('irq') + 11)}")
    assert v is not None and v.authority == "derived" and v.data["exit"] == hx(r.sym("irq") + 11)
    assert ins_auth(r, after) == "derived"
    assert not r.unknowns("stack_write")


def test_a_half_stored_frame_keeps_the_open_question() -> None:
    r = ok("cfe_irqret_half")
    assert not [v for v in r.of("vector_value") if v.data["cell"] == "stack"]
    assert [u.data["where"] for u in r.unknowns("stack_write")] == [hx(r.sym("irq") + 3)]


def test_inline_arguments_resume_proven_when_the_callee_runs_from_the_call() -> None:
    r = ok("cfe_inline")
    start = r.sym("start")
    c = r.get(f"call_return:{hx(start)}")
    assert c is not None and c.authority == "derived"
    assert c.data["resume"] == hx(start + 6) and c.data["skips"] == 3
    assert edge(r, start, start + 6, "fallthrough") == "derived"
    assert ins_auth(r, start + 6) == "derived"
    (b,) = r.of("inline_arg_bytes")
    assert b.authority == "derived" and (b.data["start"], b.data["end"]) == (
        hx(start + 3),
        hx(start + 6),
    )


# ---- self-modified opcodes -------------------------------------------------------------------


def test_a_toggled_opcode_with_every_value_known_walks_both_decodes() -> None:
    r = ok("cfe_optoggle")
    patch = r.sym("patch")
    assert ins_auth(r, patch) == "derived"
    assert edge(r, patch, r.sym("away"), "jump") == "derived"
    assert edge(r, patch, patch + 3, "fallthrough") == "derived"
    assert ins_auth(r, patch + 3) == "derived" and ins_auth(r, r.sym("away")) == "derived"
    assert r.get(f"state:{hx(patch + 3)}") is not None  # the state walk took the BIT too


# ---- interrupt chains ------------------------------------------------------------------------


def test_a_counter_driven_table_chain_lists_every_entry_with_its_line() -> None:
    r = ok("cfe_chaintab")
    rng = r.get(f"cell_range:{hx(r.sym('idx'))}")
    assert rng is not None and rng.data["values"] == [[0, 2]]
    for h in ("h1", "h2", "h3"):
        v = r.get(f"vector_value:$0314>{hx(r.sym(h))}")
        assert v is not None and v.authority == "derived", h
    assert chain(r) == [
        (hx(r.sym("h1")), [50]),
        (hx(r.sym("h2")), [120]),
        (hx(r.sym("h3")), [250]),
    ]
    assert not r.unknowns("raster_line")


def test_a_shared_setter_arms_each_handler_its_own_line() -> None:
    r = ok("cfe_chainfffe")
    assert chain(r) == [(hx(r.sym("irqa")), [40]), (hx(r.sym("irqb")), [200])]


def test_a_vector_changed_by_a_patched_immediate() -> None:
    r = ok("cfe_smcvector")
    assert chain(r) == [(hx(r.sym("irq1")), [50]), (hx(r.sym("irq2")), [150])]


def test_the_main_line_picking_the_next_stage_gives_each_handler_its_line() -> None:
    r = ok("cfe_mainstage")
    got = {
        c.data["schedule"][0]["handler"]: c.data["schedule"][0]["lines"] for c in r.of("irq_chain")
    }
    # the handlers are not linked into one chain: which stage follows which is decided by the
    # main line's compare (handed to the AI)
    assert got == {hx(r.sym("irq1")): [60], hx(r.sym("irq2")): [180]}


def test_nmi_chains_through_the_kernal_and_the_hardware_vector() -> None:
    r = ok("cfe_nmichain")
    members = sorted(c.data["members"] for c in r.of("irq_chain"))
    assert members == [
        [hx(r.sym("nmi1")), hx(r.sym("nmi2"))],
        [hx(r.sym("nmi3")), hx(r.sym("nmi4"))],
    ]
    for h in ("nmi1", "nmi2", "nmi3", "nmi4"):
        x = r.get(f"irq_handler:{hx(r.sym(h))}")
        assert x is not None and x.data["kind"] == "nmi" and x.authority == "derived"


# ---- regressions: already right ----------------------------------------------------------


def test_regressions_already_right() -> None:
    r = ok("cfe_bitskip")
    assert ins_auth(r, r.sym("one")) == "derived" and ins_auth(r, r.sym("one") - 1) == "derived"
    r = ok("cfe_illegal")
    assert all(i.authority == "derived" for i in r.of("ins"))
    r = ok("cfe_jmpbug")
    assert ins_auth(r, r.sym("t1")) == "derived" and ins_auth(r, r.sym("t2")) is None
    r = ok("cfe_zpcode")
    assert ins_auth(r, 0x80) == "derived"
    r = ok("cfe_chain314")
    assert chain(r) == [
        (hx(r.sym("irq1")), [50]),
        (hx(r.sym("irq2")), [120]),
        (hx(r.sym("irq3")), [250]),
    ]


def test_a_new_stack_with_the_return_address_pushed_back_returns() -> None:
    r = ok("cfe_stackreset")
    assert routine(r, "reset")["returns"] and "exits" not in routine(r, "reset")
    assert ins_auth(r, r.sym("start") + 3) == "derived"
    assert not r.unknowns("return_address")


def test_an_indexed_store_into_the_stack_page_keeps_the_frame() -> None:
    r = ok("cfe_stackdata")
    assert "exits" not in routine(r, "put")
    assert ins_auth(r, r.sym("start") + 5) == "derived"


def test_one_rts_reached_at_two_depths_is_two_exits() -> None:
    r = ok("cfe_pop_cond")
    rts = r.sym("hit")
    assert routine(r, "check")["exits"] == [
        {"site": hx(rts), "kind": "above"},
        {"site": hx(rts), "kind": "return"},
    ]
    assert ins_auth(r, r.sym("look") + 3) == "derived"
    assert ins_auth(r, r.sym("start") + 3) == "derived"


def test_stack_parameters_taken_by_the_callee_leave_the_callers_return() -> None:
    r = ok("cfe_stackparams")
    assert routine(r, "show")["exits"] == [
        {"site": hx(r.sym("show") + 24), "kind": "return", "drop": 3}
    ]
    assert "exits" not in routine(r, "draw") and routine(r, "draw")["returns"]
    assert not [v for v in r.of("vector_value") if v.data["cell"] == "stack"]
    assert ins_auth(r, r.sym("start") + 3) == "derived"

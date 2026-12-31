"""One purpose-built program per analysis rule.

Each program lives in `tests/data/programs/`, is assembled with the pinned KickAssembler and run
through init, analyze, build and verify (`tests/programs.py`). Every test checks its rule and the
byte-identical gate, so a rule can neither stop firing nor pass by breaking the round trip.
"""

from __future__ import annotations

import pytest

from conftest import needs_kickass
from programs import Ran, run, run_cart, run_snapshot
from rc64 import show
from rc64.analyze import passes
from rc64.analyze.base import RunContext
from rc64.analyze.runner import Runner
from rc64.analyze.util import hx, parse_hex
from rc64.cpu import domain_abstract as d
from rc64.facts import Facts
from rc64.graph import model, render
from rc64.store.records import Record

pytestmark = needs_kickass


def ok(name: str, *entries: int) -> Ran:
    r = run(name, *entries)
    assert r.gate == "PASS", f"{name}: the rebuilt program is not byte-identical"
    assert r.res.converged, f"{name}: did not converge ({r.res.still_changing})"
    return r


def ranges(r: Ran, site: int) -> list[list[str]]:
    x = r.get(f"xref:{hx(site)}")
    assert x is not None
    return x.data["ranges"]  # type: ignore[no-any-return]


def routine_entries(r: Ran) -> set[int]:
    return {parse_hex(x.data["entry"]) for x in r.of("routine")}


# ---- code discovery ------------------------------------------------------------------------


def test_basic_sys_expression() -> None:
    r = ok("basic_sys_expr")
    (s,) = r.of("sys_entry")
    assert parse_hex(s.data["addr"]) == 2 * 4096 + 13 == r.sym("start")


def test_basic_broken_chain_still_finds_sys() -> None:
    r = ok("basic_broken_chain")
    (s,) = r.of("sys_entry")
    assert s.data.get("broken_chain") and parse_hex(s.data["addr"]) == r.sym("start")


def test_branch_into_a_block_splits_it() -> None:
    r = ok("split_midblock")
    starts = {parse_hex(b.data["start"]) for b in r.of("block")}
    assert r.sym("mid") in starts


def test_rom_calls_are_external_with_kb_names() -> None:
    r = ok("call_rom")
    ext = {e.data["dst"]: e for e in r.of("edge") if e.data.get("external")}
    assert set(ext) == {"$FFD2", "$FFE4"}
    assert "jsr CHROUT" in r.main_asm() and "jsr GETIN" in r.main_asm()


def test_jam_after_a_call_that_never_returns_is_not_code() -> None:
    r = ok("jam_after_jsr")
    forever = r.get(f"r:{hx(r.sym('forever'))}")
    assert forever is not None and forever.data["no_return"]
    assert r.obj(r.sym("start") + 3).data["class"] != "code"


def test_shared_tail_is_owned_by_neither() -> None:
    r = ok("shared_tail")
    (t,) = r.of("shared_tail")
    assert parse_hex(t.data["block"]) == r.sym("tail")
    assert sorted(t.data["shared_by"]) == [f"r:{hx(r.sym('one'))}", f"r:{hx(r.sym('two'))}"]


def test_jmp_to_an_entry_is_a_tail_call() -> None:
    r = ok("tail_call")
    (t,) = r.of("tail_call")
    assert parse_hex(t.data["to"]) == r.sym("inner")


def test_inline_arguments_are_data() -> None:
    r = ok("inline_args")
    pr = r.get(f"r:{hx(r.sym('print'))}")
    assert pr is not None and pr.data["inline_args"]
    (b,) = r.of("inline_arg_bytes")
    assert (parse_hex(b.data["start"]), parse_hex(b.data["end"])) == (
        r.sym("start") + 3,
        r.sym("start") + 6,
    )
    assert r.obj(r.sym("start") + 3).data["class"] == "data"


def test_loop_inside_a_routine_stays_one_routine() -> None:
    r = ok("loop_inside")
    assert routine_entries(r) == {r.sym("start"), r.sym("wait")}
    assert len(r.of("loop")) == 2


def test_calls_three_graph() -> None:
    r = ok("calls_three")
    g = model.build(Facts.load(r.ws))
    routines = [n for n in g.nodes.values() if n.cls == "routine"]
    calls = [e for e in g.edges if e.kind == "call"]
    assert len(routines) == 4 and len(calls) == 3
    j = render.to_json(g)
    assert all(f'"r:{hx(r.sym(n))}"' in j for n in ("a1", "a2", "a3"))
    dot = render.dot(g)
    assert dot.startswith("digraph program {") and dot.rstrip().endswith("}")
    assert dot.count("->") == len(g.edges)


# ---- machine state -------------------------------------------------------------------------


@pytest.mark.parametrize(("name", "filler"), [("clc_bcc", 3), ("lda0_beq", 4)])
def test_known_flag_prunes_the_fallthrough(name: str, filler: int) -> None:
    r = ok(name)
    (i,) = r.of("infeasible")
    assert i.data["arm"] == "fallthrough"
    assert r.obj(r.sym("start") + filler).data["class"] != "code"


def test_callee_sets_the_port() -> None:
    r = ok("callee_sets_01")
    s = r.get(f"summary:{hx(r.sym('bank_out'))}")
    assert s is not None and s.data["cells"]["$0001"] == "sets $35"
    st = r.get(f"state:{hx(r.sym('start') + 4)}")  # after the JSR
    assert st is not None and st.data["state"]["$0001"] == "$35"


def test_save_and_restore_keeps_the_banking() -> None:
    # a read of $01 leaves the cassette lines and bits 6-7 unknown; the banking bits are the
    # entry value's, so the caller's banking survives the call
    r = ok("save_restore_01")
    s = r.get(f"summary:{hx(r.sym('work'))}")
    assert s is not None and s.data["cells"]["$0001"] == "transforms and $27 bits $D8 unknown"
    after = r.sym("start") + 3  # the RTS after the call, under the seed port $37
    assert r.get(f"state_port:{hx(after)}") is None
    st = r.get(f"state:{hx(after)}")
    assert st is not None and st.data["state"]["$0001"] == "%xx1xx111"


def test_increment_is_a_transform() -> None:
    r = ok("inc_callee")
    s = r.get(f"summary:{hx(r.sym('bump'))}")
    assert s is not None and s.data["cells"][hx(r.sym("counter"))] == "transforms +1"
    assert s.data["regs"]["X"] == "preserves"


def test_unknown_store_on_a_second_visit_reaches_the_exit() -> None:
    # the loop comes back to `poll` after `STA ($FB),Y` with the registers and flags of the first
    # visit: the state differs only in that anything may have been stored to
    r = ok("havoc_second_visit")
    s = r.get(f"summary:{hx(r.sym('wipe'))}")
    assert s is not None and s.data["havoc"] is True
    marker = hx(r.sym("marker"))
    before = r.get(f"state:{hx(r.sym('start') + 5)}")  # the JSR
    assert before is not None and before.data["state"][marker] == "$05"
    for label in ("done", "after"):
        st = r.get(f"state:{hx(r.sym(label))}")
        assert st is not None and marker not in st.data["state"], label


def _cell_at(r: Ran, label: str, cell: str) -> str | None:
    st = r.get(f"state:{hx(r.sym(label))}")
    assert st is not None
    return st.data["state"].get(hx(r.sym(cell)))  # type: ignore[no-any-return]


def test_an_unknown_store_spares_the_programs_own_instructions() -> None:
    r = ok("havoc_spares_code")
    assert _cell_at(r, "after", "target") == "$07"
    assert not [u for u in r.unknowns() if u.data.get("by") == "state_propagation"]


def test_a_sweep_spares_the_programs_own_instructions() -> None:
    r = ok("sweep_over_code")
    flag = _cell_at(r, "loop", "flag")  # the jump back is there: both values reach the head
    assert flag is not None and "$05" in flag and "$0D" in flag
    assert not r.of("infeasible")


def test_counted_index_keeps_its_range() -> None:
    r = ok("count_to_ten")
    loop = r.get(f"state:{hx(r.sym('loop'))}")
    assert loop is not None
    assert loop.data["state"]["X"] == "{" + ",".join(f"${v:02X}" for v in range(10)) + "}"
    after = r.get(f"state:{hx(r.sym('after'))}")
    assert after is not None and after.data["state"]["X"] == "$0A"
    assert _cell_at(r, "after", "marker") == "$05"
    assert not [u for u in r.of("unknown.state_propagation") if "widened" in u.data["why"]]


def test_nested_bounded_stores_share_an_entry() -> None:
    r = ok("bounded_stores_nest")
    assert _cell_at(r, "after", "marker") == "$05"
    assert not [u for u in r.of("unknown.state_propagation") if "widened" in u.data["why"]]


def test_an_unknown_index_reaches_its_page_of_cells_only() -> None:
    r = ok("store_unknown_index")
    # (before: the address was the mask of `buf + X`, which holds `marker`)
    assert _cell_at(r, "after", "marker") == "$05"


def test_an_unknown_index_near_a_page_end_is_a_window_not_an_unknown_store() -> None:
    r = ok("store_near_page_end")
    # (before: the 1,024-cell mask of `$3DFD + X` made it a store to an unknown address)
    st = r.get(f"state:{hx(r.sym('shown'))}")
    assert st is not None and st.data["state"]["A"] == "$05"


def test_too_many_windows_fall_back_to_their_blocks() -> None:
    r = ok("many_windows")
    # (with windows and no fall-back: the 25th window made the store one to an unknown address)
    st = r.get(f"state:{hx(r.sym('shown'))}")
    assert st is not None and st.data["state"]["A"] == "$05"


def test_a_call_that_returns_into_the_next_routine_is_a_tail_call() -> None:
    r = ok("tail_into_entry")
    # (before: the return of `jsr other` ran into `tail`, a routine of its own, and was dropped:
    # `sub` never returned there, `flag` stayed 0 and `jmp tail` was infeasible)
    assert r.get(f"state:{hx(r.sym('shown'))}") is not None
    assert _cell_at(r, "loop", "flag") is None  # (0 or 1: not the constant 0)
    assert not r.of("infeasible")


def test_a_branch_into_another_routine_is_a_tail_call() -> None:
    r = ok("branch_tail")
    # (before: `bne show` was dropped, `say` never returned, and what follows `jsr say` was dead)
    summ = r.get(f"summary:{hx(r.sym('say'))}")
    assert summ is not None and summ.data["returns"]
    assert summ.data["cells"].get("$D020") is not None  # (what the other routine writes too)
    assert r.get(f"state:{hx(r.sym('after'))}") is not None


def test_a_loop_that_ends_by_running_into_the_next_routine_returns() -> None:
    r = ok("fall_out_of_loop")
    # (before: the untaken arm of `bpl` was dropped, `draw` never returned, nor did `init`)
    for name in ("init", "draw", "play"):
        summ = r.get(f"summary:{hx(r.sym(name))}")
        assert summ is not None and summ.data["returns"], name
    assert r.get(f"state:{hx(r.sym('after'))}") is not None


def test_mutual_recursion_is_one_scc() -> None:
    r = ok("mutual_recursion")
    rec = [s for s in r.of("scc") if s.data["recursive"]]
    assert len(rec) == 1
    assert sorted(rec[0].data["members"]) == [
        f"r:{hx(r.sym('ping'))}",
        f"r:{hx(r.sym('pong'))}",
    ]


def test_contexts_depth_two() -> None:
    r = ok("two_callers_01")
    inner = f"r:{hx(r.sym('inner'))}"
    states = [e for e in r.of("entry_state") if e.data["routine"] == inner]
    assert sorted(e.data["state"]["$0001"] for e in states) == ["$35", "$36"]
    assert all("<" in e.data["context"][0] for e in states)  # call site < caller's call site
    banner = show.routine(r.ws, r.sym("show"))
    assert banner.count("--- entry state, context") == 2
    assert "banking $01=$35" in banner and "banking $01=$36" in banner
    for k, n in ((1, 1), (0, 1)):
        res = Runner(
            passes.stages(), RunContext(r.prg, "p.prg", {"entries": []}, {}, {"contexts": k})
        ).run()
        got = [e for e in res.view.of("entry_state") if e.data["routine"] == inner]
        assert len(got) == n, k


def test_chrout_under_unknown_banking_with_nothing_below() -> None:
    r = ok("maybe_chrout")
    labels = {parse_hex(x.data["addr"]): x.data["name"] for x in r.of("label")}
    assert labels[0xFFD2] == "CHROUT"


def test_code_copied_under_the_kernal_is_walked_as_ram() -> None:
    r = ok("bank_out_copy")
    reloc = [x for x in r.of("ins") if x.data.get("stored_at")]
    assert {parse_hex(x.data["addr"]) for x in reloc} == {0xE000, 0xE003}
    assert ".pseudopc $E000 {" in r.main_asm()


def test_irq_shared_counter() -> None:
    r = ok("irq_shared_counter")
    c = r.get(f"cell_class:{hx(r.sym('ticks'))}")
    assert c is not None and c.data["class"] == "shared"
    assert not r.of("infeasible")  # the wait loop's exit is not pruned
    st = r.get(f"state:{hx(r.sym('wait') + 3)}")  # after LDA ticks
    assert st is not None and "A" not in st.data["state"]  # A is unknown there


def test_more_than_eight_values_is_reported() -> None:
    r = ok("counter_many_callers")
    (u,) = r.unknowns("value_cap")
    assert u.data["where"] == f"{hx(r.sym('put'))}:A"
    assert "$01, $02, $03, $04, $05, $06, $07, $08" in u.data["why"]


def test_memory_roles() -> None:
    r = ok("sta_d400_x")
    roles = {(x.data["start"], x.data["role"]): x.data for x in r.of("role")}
    mirror = roles[("$D040", "vic_register")]
    assert mirror["mirror_of"] == "$D000" and mirror["name"] == "SP0X"
    sid = sorted(s for s, role in roles if role == "sid_register")
    assert sid == ["$D400", "$D407", "$D40E"]
    assert ("$D800", "colour_ram") in roles and ("$0400", "screen") in roles
    assert ("$07F8", "sprite_pointer") in roles


# ---- data discovery ------------------------------------------------------------------------


def test_dex_bpl_range() -> None:
    r = ok("dex_bpl")
    assert ranges(r, r.sym("loop") + 2) == [["$0400", "$0428"]]


def test_loop_forms() -> None:
    r = ok("inx_cpx")
    up, top, yl, down = (r.sym(n) for n in ("up", "top", "yl", "down"))
    assert ranges(r, up + 3) == [["$0400", "$040C"]]  # INX / CPX #12 / BNE
    assert ranges(r, top + 4) == [[hx(r.sym("colours")), hx(r.sym("colours") + 8)]]  # top test
    assert ranges(r, yl + 2) == [["$0500", "$0505"]]  # CPY #5 / BCC
    t = r.sym("table")
    assert ranges(r, down) == [[hx(t), hx(t + 8)]]  # DEX / BNE with table-1, JSR inside


def test_table_minus_one() -> None:
    r = ok("table_minus_one")
    t = r.sym("table")
    assert ranges(r, r.sym("loop")) == [[hx(t), hx(t + 8)]]
    assert r.obj(t).data["start"] == hx(t) and r.obj(t).data["end"] == hx(t + 8)


def test_unrolled_stores_in_one_loop() -> None:
    r = ok("unrolled_fill")
    fills = sorted((f.data["start"], f.data["end"]) for f in r.of("fill"))
    assert fills == [
        ("$0400", "$0500"),
        ("$0500", "$0600"),
        ("$0600", "$0700"),
        ("$0700", "$0800"),
    ]


def test_modify_is_not_read() -> None:
    r = ok("inc_not_read")
    x = r.get(f"xref:{hx(r.sym('start'))}")
    assert x is not None and x.data["kind"] == "modify"


def test_pointer_from_use_in_any_order() -> None:
    r = ok("ptr_reversed_order")
    p = r.get("pointer:$00FB")
    assert p is not None and p.data["values"] == [hx(r.sym("message"))]
    asm = r.main_asm()
    assert "ldy #>" in asm and "lda #<" in asm
    assert "lda #<irq_" in asm  # the IRQ vector install is linked too


def test_terminator_fallback_and_parallel_tables() -> None:
    r = ok("terminator_text")
    acc = {(a.data["size_evidence"], a.data["start"]): a for a in r.of("accessor")}
    text = acc[("terminator", hx(r.sym("text")))]
    assert text.data["end"] == hx(r.sym("text") + 6)  # "hello" and the zero
    assert acc[("counter", hx(r.sym("lookup")))].data["end"] == hx(r.sym("lookup") + 32)
    lows = acc[("fallback", hx(r.sym("lows")))]
    highs = acc[("fallback", hx(r.sym("highs")))]
    assert lows.authority == highs.authority == "inferred"
    n = parse_hex(lows.data["end"]) - parse_hex(lows.data["start"])
    assert n == parse_hex(highs.data["end"]) - parse_hex(highs.data["start"]) == 6


def test_copy_fill_and_relocated_code() -> None:
    r = ok("copy_code_c000")
    (c,) = r.of("copy")
    assert (c.data["src"], c.data["dst"], c.data["len"]) == (hx(r.sym("payload")), "$C000", 64)
    (reg,) = r.of("address_region")
    assert reg.data["dst"] == "$C000"
    assert ".pseudopc $C000 {" in r.main_asm()
    fills = {(f.data["start"], f.data["end"], f.data["value"]) for f in r.of("fill")}
    assert (hx(r.sym("buffer")), hx(r.sym("buffer") + 32), 0) in fills
    assert ("$D800", "$D804", 2) in fills  # the unrolled run


def test_sinks_give_kinds() -> None:
    r = ok("player_sink")
    assert r.obj(r.sym("buf")).data["kind"] == "sid_data"
    assert r.obj(r.sym("font")).data["kind"] == "charset"
    assert r.obj(r.sym("shape")).data["kind"] == "sprites"


def test_labels_derived_tier() -> None:
    r = ok("player_sink")
    names = {x.data["name"]: x.data["tier"] for x in r.of("label")}
    assert names["sid_data_to_d400"] == "derived"
    assert names["charset_to_3000"] == "derived"
    auto = [n for n, t in names.items() if n.startswith("sub_")]
    assert auto and all(names[n] == "auto" for n in auto)


# ---- indirect transfers, SMC, islands --------------------------------------------------------


def test_vector_with_two_writers() -> None:
    r = ok("vector_two_writers")
    t = sorted(parse_hex(v.data["target"]) for v in r.of("vector_value"))
    assert t == [r.sym("one"), r.sym("two")]
    assert {r.sym("one"), r.sym("two")} <= routine_entries(r)


def test_rts_dispatch_is_word_plus_one() -> None:
    r = ok("rts_dispatch")
    assert r.sym("target") in routine_entries(r)


def test_irq_install_is_a_handler_root() -> None:
    r = ok("irq_install")
    (h,) = r.of("handler_root")
    assert parse_hex(h.data["addr"]) == r.sym("irq")


def test_cbm80_cold_start_has_the_registers_the_kernal_leaves() -> None:
    r = run_cart("cart_cbm80_entry", exrom=0, game=1)
    assert r.gate == "PASS"
    st = r.get(f"state:{hx(r.sym('start'))}")
    assert st is not None
    assert (st.data["state"].get("X"), st.data["state"].get("A")) == ("$00", "$C3")
    dead = {i.data["site"] for i in r.of("infeasible")}
    assert dead == {hx(r.sym("start") + 2), hx(r.sym("start") + 6)}
    assert r.obj(r.sym("xleft")).data["class"] != "code"
    assert r.obj(r.sym("aleft")).data["class"] != "code"


def test_a_setter_pairs_the_vector_bytes_of_each_caller() -> None:
    r = ok("vector_setter_pairs")
    top, bottom = r.sym("top"), r.sym("bottom")
    vals = {v.id: v.authority for v in r.of("vector_value")}
    assert vals == {f"vector_value:$0314>{hx(t)}": "derived" for t in (top, bottom)}
    assert not r.of("vector_candidate")
    assert {parse_hex(h.data["addr"]) for h in r.of("handler_root")} == {top, bottom}


def test_table_dispatch_six_and_rts_table() -> None:
    r = ok("table_dispatch_six")
    jt = [t for t in r.of("dispatch_table") if not t.data["rts"]]
    assert len(jt) == 1 and jt[0].data["count"] == 6  # CMP #6 / BCS bounds the index
    assert {r.sym(f"h{i}") for i in range(6)} <= routine_entries(r)
    assert r.sym("r2") in routine_entries(r)
    assert r.sym("r0") not in routine_entries(r)  # LDX #2: only entry 2 is taken
    assert "-> sub_" in r.main_asm()  # the annotation names the targets


def test_patched_jsr_resolves() -> None:
    r = ok("patched_jsr")
    calls = [e for e in r.of("edge") if e.data["kind"] == "call" and e.data.get("patched")]
    assert [parse_hex(e.data["dst"]) for e in calls] == [r.sym("worker")]
    assert r.sym("worker") in routine_entries(r)


def test_island_with_shared_cells() -> None:
    r = ok("island_shared_cells")
    i = r.get(f"island:{hx(r.sym('unused'))}")
    assert i is not None and i.authority == "inferred"
    assert hx(r.sym("score")) in i.data["shared_cells"]
    assert r.sym("unused") not in routine_entries(r)  # an island is never an entry
    assert "// Nothing in the program is seen to run this code." in r.main_asm()


def test_island_references() -> None:
    r = ok("orphan_rts_table")
    refs = {(x.data["island"], x.data["kind"]): x for x in r.of("island_ref")}
    tabled = refs[(f"island:{hx(r.sym('tabled'))}", "rts_table_word")]
    assert tabled.data["at"] == hx(r.sym("table")) and tabled.data["location"] == "unowned"
    split = refs[(f"island:{hx(r.sym('handler'))}", "split_immediate")]
    assert split.data["location"] == "proven_code"
    cls = {x.data["island"]: x.data["class"] for x in r.of("dead_code_class")}
    assert cls == {f"island:{hx(r.sym('lonely'))}": "abandoned_feature"}


def test_abandoned_routine() -> None:
    r = ok("abandoned")
    cls = {x.data["island"]: x.data["class"] for x in r.of("dead_code_class")}
    assert cls == {f"island:{hx(r.sym('old'))}": "abandoned_feature"}
    assert r.unknowns("unreferenced_island")


def test_support_cycle_parks_the_table() -> None:
    r = ok("support_cycle")
    assert r.of("parked") and r.of("contradiction")
    assert r.obj(r.sym("lo") + 5).data["class"] == "code"  # proven code wins


def test_unknown_store_spares_the_unpatched_operand_byte() -> None:
    r = ok("havoc_spares_operand")
    reached = {parse_hex(s.data["addr"]) for s in r.of("state")}
    assert r.sym("t1") in reached
    assert not [u for u in r.unknowns() if u.data.get("where") == hx(r.sym("j"))]


def test_handler_sweep_spares_code() -> None:
    r = ok("irq_sweep_over_code")
    reached = {parse_hex(s.data["addr"]) for s in r.of("state")}
    assert r.sym("next") in reached
    cells = {c for x in r.of("irq_cells") for c in x.data["cells"]}
    assert hx(r.sym("loop") + 1) not in cells and hx(r.sym("buf")) in cells


def test_callee_sweep_spares_the_port() -> None:
    r = ok("callee_sweep_spares_port")
    st = {parse_hex(s.data["addr"]): s.data["state"] for s in r.of("state")}
    assert st[r.sym("after")].get("$0001") == "$37" and st[r.sym("after")].get("$0000") == "$2F"


def test_counted_operand_is_pinned_alone() -> None:
    r = ok("counted_operand")
    st = {parse_hex(s.data["addr"]): s.data["state"] for s in r.of("state")}
    assert st[r.sym("use")].get("X") == "{$00,$01}"  # the other operand keeps its values
    moved = {u.data["where"] for u in r.unknowns("stored_widening")}
    # (before: twelve sweeps, every patched cell given up, a third round to win them back,
    # and no open question left to say which cell never settled)
    assert moved == {hx(r.sym("ctr") + 1), hx(r.sym("lag") + 1)}
    assert r.res.rounds <= 2


def test_indexed_store_reaches_only_what_its_index_can_be() -> None:
    r = ok("index_bounds_window")
    st = {parse_hex(s.data["addr"]): s.data["state"] for s in r.of("state")}
    assert st[r.sym("use")].get("A") == "$07"  # (unknown before: `konst` lay in the window)
    assert st[r.sym("loop") + 2].get("X") == "{$00,$01,$02,$03}"


def test_code_under_rom_is_found_in_one_go() -> None:
    r = run("code_under_rom", 0x9FE0)
    assert r.gate
    ins = {parse_hex(i.data["addr"]) for i in r.of("ins")}
    assert {r.sym(f"hop{n}") for n in range(8)} | {r.sym("sub")} <= ins
    assert not [e for e in r.of("edge") if e.data.get("external")]
    assert r.res.rounds <= 5  # (one round a piece before: 11)


def test_close_the_loop() -> None:
    r = ok("close_the_loop")
    assert r.res.rounds > 2
    assert {r.sym("stage2"), r.sym("fin0"), r.sym("fin1")} <= routine_entries(r)


# ---- golden outputs ------------------------------------------------------------------------


def _golden(name: str, text: str) -> None:
    import os
    from pathlib import Path

    path = Path(__file__).parents[1] / "data" / "golden" / name
    if os.environ.get("RC64_UPDATE_GOLDEN"):
        path.write_text(text)
    assert path.is_file(), f"missing golden file {path} (set RC64_UPDATE_GOLDEN=1)"
    assert text == path.read_text(), f"{name} differs from its golden file"


def test_graph_golden() -> None:
    r = ok("table_dispatch_six")
    g = model.build(Facts.load(r.ws))
    _golden("table_dispatch_six.mmd", render.mermaid(g) + "\n")
    _golden("table_dispatch_six.dot", render.dot(g))
    prog = render.program_level(g)
    assert {e.kind for e in prog.edges} >= {"indirect_jump", "rts_dispatch"}


def test_status_golden() -> None:
    from rc64.cli_ws import status_lines

    r = ok("table_dispatch_six")
    lines = [ln for ln in status_lines(r.ws) if not ln.startswith("ROM set:")]
    _golden("table_dispatch_six.status", "\n".join(lines) + "\n")


def test_show_golden() -> None:
    r = ok("two_callers_01")
    _golden("two_callers_01.show", show.routine(r.ws, r.sym("show")) + "\n")


def test_detectors() -> None:
    r = ok("detectors")
    kinds = {c.data["kind"] for c in r.of("cand")}
    assert {"padding", "text", "sprites", "charset"} <= kinds
    assert all(c.authority == "inferred" and c.data["rules"] for c in r.of("cand"))
    assert r.obj(r.sym("chars")).data["kind"] == "charset"
    assert r.obj(r.sym("sprite")).data["kind"] == "sprites"
    text = r.obj(r.sym("sprite") - 0x2D)  # the string, with its terminator (padding yields)
    assert text.data["kind"] == "text"
    # the player reads `tune`: its sink kind beats the sprite candidate there
    assert r.obj(r.sym("tune")).data["kind"] == "sid_data"


def test_label_forms_and_a_forced_collision() -> None:
    r = ok("table_minus_one")
    asm = r.main_asm()
    assert "lda lbl_" in asm or "lda sub_" in asm or "-1,x" in asm or "+" in asm
    t = r.sym("table")
    names = {parse_hex(x.data["addr"]): x for x in r.of("label")}
    # the table flows to the screen: an analysis-derived name, not a placeholder
    assert names[t].data["tier"] == "derived"
    assert names[t].data["name"] == "screen_data_to_0401"  # a copy to the screen
    sem = {f"r:{hx(r.sym('start'))}": {"label": "same"}, f"d:{hx(t)}": {"label": "same"}}
    res = Runner(passes.stages(), RunContext(r.prg, "p.prg", {"entries": []}, sem, {})).run()
    (c,) = res.view.of("label_conflict")
    assert c.data["name"] == "same"
    taken = [x for x in res.view.of("label") if x.data["name"] == "same"]
    assert len(taken) == 1  # one name, one address


def test_two_tables_feed_one_jump() -> None:
    # two blocks fill the same cell from different tables and share one JMP (vec): both tables
    # pair with that jump, a target is recorded once, and a widened index proves nothing
    r = ok("two_tables_one_jump")
    sites = {t.data["site"] for t in r.of("dispatch_table")}
    assert len(r.of("dispatch_table")) == 2 and len(sites) == 1
    got = {parse_hex(v.data["target"]): v for v in r.of("vector_value")}
    assert got[r.sym("two")].authority == "derived"


def test_table_pairs_only_with_its_own_jump() -> None:
    r = ok("jump_per_block")
    by_site: dict[str, set[int]] = {}
    for v in r.of("vector_value"):
        by_site.setdefault(v.data["site"], set()).add(parse_hex(v.data["target"]))
    first, second = sorted(by_site)
    assert by_site[first] == {r.sym("one")}  # not tab_b's targets
    assert by_site[second] == {r.sym("two"), r.sym("three")}
    vv = {parse_hex(v.data["target"]): v for v in r.of("vector_value")}
    assert vv[r.sym("two")].authority == "inferred"  # the index was widened


def test_vector_cells_filled_by_a_copy() -> None:
    r = ok("copied_vectors")
    got = {(v.data["cell"], parse_hex(v.data["target"])) for v in r.of("vector_value")}
    assert got == {("$0334", r.sym("one")), ("$0336", r.sym("two"))}
    assert all(v.authority == "derived" for v in r.of("vector_value"))
    assert not r.of("vector_candidate")


def test_fallthrough_tail_call_and_jump_into_a_routine() -> None:
    r = ok("fallthrough_tail")
    summ = r.get(f"summary:{hx(r.sym('add'))}")
    assert summ is not None and summ.data["returns"]
    # the code after `jsr add` is reached, and `level` there is not only its first value
    st = r.get(f"state:{hx(r.sym('loop') + 3)}")
    assert st is not None
    assert st.data["state"].get("$00FB") != "$00"
    assert not r.of("infeasible") or all(
        i.data["site"] != hx(r.sym("loop") + 7) for i in r.of("infeasible")
    )


def test_a_new_routine_changes_no_other_routine_record() -> None:
    base = run("scc_stable")
    more = run("scc_stable", 0xC000)
    assert "r:$C000" in {r.id for r in more.of("routine")}

    def recs(r: Ran, extra: set[str]) -> dict[str, object]:
        out: dict[str, object] = {}
        for t in ("routine", "scc", "shared_tail"):
            for x in r.of(t):
                if x.id not in extra:
                    d = dict(x.data)
                    d.pop("order", None)  # the callees-first position may move; the id may not
                    out[x.id] = d
        return out

    new = {"r:$C000", "scc:$C000"}
    assert recs(base, set()) == recs(more, new)


def test_colour_register_reads_back_its_fixed_top_nybble() -> None:
    # $05 stored to $D020 reads $F5: the BEQ never branches, the fall-through runs
    r = ok("readback_d020")
    (i,) = r.of("infeasible")
    assert i.data["arm"] != "fallthrough"
    assert r.obj(r.sym("start") + 13).data["class"] == "code"


def test_cassette_sense_of_the_port_is_unknown_on_a_read() -> None:
    r = ok("port_cassette")
    assert not r.of("infeasible")
    assert r.obj(r.sym("pressed")).data["class"] == "code"


def test_banking_reads_the_effective_port() -> None:
    r = ok("port_ddr_input")
    labels = {parse_hex(x.data["addr"]): x.data["name"] for x in r.of("label")}
    assert labels[0xFFD2] == "CHROUT"
    p = r.get(f"state_port:{hx(r.sym('start') + 10)}")  # at the JSR
    assert p is not None and p.data["port"] == "$F6"


def test_raster_bit_of_d011_is_unknown_on_a_read() -> None:
    r = ok("readback_d011")
    assert not r.of("infeasible")
    assert r.obj(r.sym("high")).data["class"] == "code"


def test_bank_switch_from_known_bits_of_dd00() -> None:
    r = ok("bank_switch_dd00")
    roles = {x.data["role"] for x in r.of("role") if x.data["start"] == "$4400"}
    assert roles == {"screen"}


def _vic_roles(r: Ran) -> set[tuple[str, str]]:
    kinds = ("screen", "charset", "bitmap", "sprite_pointer")
    return {(x.data["start"], x.data["role"]) for x in r.of("role") if x.data["role"] in kinds}


def test_vic_configurations_come_from_values_that_hold_together() -> None:
    # bank 1 only ever shows $D018 = $18: its $15 charset at $5000 is never selected
    assert _vic_roles(ok("vic_two_banks")) == {("$6000", "charset")}


def test_vic_register_with_unknown_used_bits_adds_no_screens() -> None:
    assert _vic_roles(ok("vic_unknown_screen")) == {("$0400", "screen")}


def test_vic_bank_from_the_ddr() -> None:
    # latch $00, DDR $01: bit 1 is an input pulled high, the VIC-II sees %10 (bank $4000)
    assert _vic_roles(ok("vic_bank_ddr")) == {("$4400", "screen")}


def _code(r: Ran, label: str) -> bool:
    return bool(r.obj(r.sym(label)).data["class"] == "code")


@pytest.mark.parametrize(
    ("name", "arms"),
    [
        ("jmp_restart", ("again",)),
        ("jsr_and_jmp", ("zero",)),
        ("fall_into", ("zero",)),
        ("patched_jmp_entry", ("zero",)),
    ],
)
def test_every_transfer_into_a_routine_joins_its_entry(name: str, arms: tuple[str, ...]) -> None:
    r = ok(name)
    assert not r.of("infeasible"), [i.id for i in r.of("infeasible")]
    for label in arms:
        assert _code(r, label), label


def test_patched_branch_offsets_are_followed() -> None:
    r = ok("patched_branch")
    targets = {parse_hex(v.data["target"]) for v in r.of("branch_value") if "target" in v.data}
    assert targets == {r.sym("t2"), r.sym("t3")}
    assert _code(r, "t2") and _code(r, "t3")


def test_patched_branch_with_an_unknown_offset_is_reported() -> None:
    r = ok("patched_branch_unknown")
    assert r.of("unknown.branch_patch")
    assert [v.data.get("unknown") for v in r.of("branch_value")] == [True]


def test_io_register_written_by_an_interrupt_handler_is_volatile() -> None:
    r = ok("irq_writes_sprite")
    assert not [i for i in r.of("infeasible") if i.data["site"] == hx(r.sym("loop") + 5)]
    assert r.obj(r.sym("hit")).data["class"] == "code"


def test_a_handlers_indexed_store_does_not_take_the_code_as_interrupt_written() -> None:
    r = ok("irq_store_below_code")
    fill = r.get(f"state:{hx(r.sym('fill'))}")
    assert fill is not None and fill.data["state"].get("X") == "{$00,$01,$02,$03,$04,$05,$06,$07}"
    (cells,) = r.of("irq_cells")
    assert sorted(cells.data["cells"]) == [hx(0x07F8 + i) for i in range(8)]
    assert _cell_at(r, "loop", "marker") == "$05"


def test_a_call_returns_with_the_interrupt_flag_its_callee_left() -> None:
    r = ok("callee_clears_irq_mask")
    loop = r.get(f"state:{hx(r.sym('loop'))}")
    assert loop is not None and loop.data["state"].get("I") == "0"
    kept = r.get(f"state:{hx(r.sym('kept'))}")
    assert kept is not None and kept.data["state"].get("I") == "1"
    seen = r.get(f"state:{hx(r.sym('seen'))}")
    assert seen is not None and "A" not in seen.data["state"]  # (a read joins the handler's)
    assert not [i for i in r.of("infeasible") if i.data["site"] == hx(r.sym("loop") + 5)]


def _rw(r: Ran, label: str) -> list[Record]:
    return [w for w in r.of("reg_write") if w.data["site"] == hx(r.sym(label))]


def test_register_writes_are_decoded() -> None:
    r = ok("reg_writes")
    (sx,) = _rw(r, "sx")
    assert sx.data["text"] == "SCROLX = $18: MCM on, 40 columns, XSCROLL 0"
    assert sx.data["values"] == ["$18"] and sx.authority == "derived"
    assert set(sx.supports) >= {f"state:{hx(r.sym('sx'))}"}
    (tb,) = _rw(r, "tb")
    assert tb.data["values"] == ["$C8", "$D8"]
    (om,) = _rw(r, "om")
    assert "MCM on" in om.data["text"] and "unknown" in om.data["text"]
    assert _rw(r, "c1")[0].data["text"].startswith("CI2ICR = $7F: clear all masks")
    assert _rw(r, "c2")[0].data["text"] == "CI2ICR = $81: set mask TA"
    (mi,) = _rw(r, "mi")
    assert mi.data["reg"] == "$D020" and mi.data["at"] == "$D060"
    voices = sorted(w.data["reg"] for w in _rw(r, "vs"))
    assert voices == ["$D404", "$D40B", "$D412"]
    assert all("gate" in w.data["text"].lower() for w in _rw(r, "vs"))
    assert not _rw(r, "bo")  # I/O banked out: RAM
    (mx,) = _rw(r, "mx")  # a register and its mirror: one decode
    assert mx.data["reg"] == "$D020" and mx.data["text"] == "EXTCOL = $02: red"
    (ia,) = _rw(r, "ia")
    assert "acknowledge the pending flags it read" in ia.data["text"]


def test_decoded_write_leads_the_comment() -> None:
    r = ok("reg_writes")
    note = r.get(f"annotation:{hx(r.sym('sx'))}")
    assert note is not None and note.data["text"].startswith("SCROLX = $18: MCM on")
    assert "sta SCROLX                          // MCM on, 40 columns, XSCROLL 0" in r.main_asm()


def test_show_irq_setup_golden() -> None:
    r = ok("irq_setup")
    text = show.routine(r.ws, r.sym("setup"))
    assert "CIAICR = $7F: clear all masks" in text and "--- registers written" in text
    _golden("irq_setup.show", text + "\n")


def test_rendered_tree_golden() -> None:
    """A module file in the orig tree (addresses and bytes on every line) and in the readable
    tree, a sprite data file (the pictures), and `main.asm`: the orig header with raster slots,
    the readable imports."""
    r = ok("two_callers_01")
    orig = r.ws.root / "build" / "orig"
    _golden("two_callers_01.program.asm", (orig / "src" / "program.asm").read_text())
    _golden("two_callers_01.readable.asm", (r.ws.root / "src" / "program.asm").read_text())
    r = ok("sprites_stride54")
    (sprites,) = sorted((r.ws.root / "build" / "orig" / "src" / "data").glob("*.asm"))[:1]
    _golden("sprites_stride54.data.asm", sprites.read_text())
    r = ok("irq_chain_two")
    _golden("irq_chain_two.main.asm", (r.ws.root / "build" / "orig" / "main.asm").read_text())
    _golden("irq_chain_two.readable.main.asm", r.ws.main_asm.read_text())


def test_visit_cap_is_a_setting() -> None:
    r = ok("visit_cap")
    loop = hx(r.sym("loop"))

    def widened(settings: dict[str, int]) -> list[Record]:
        res = Runner(
            passes.stages(), RunContext(r.prg, "p.prg", {"entries": []}, {}, settings)
        ).run()
        return [u for u in res.view.of("unknown.state_propagation") if "widened" in u.data["why"]]

    assert not [u for u in r.of("unknown.state_propagation") if "widened" in u.data["why"]]
    assert r.get(f"state:{loop}").data["state"]["$00FB"] == "{$00,$01,$02,$03}"  # type: ignore[union-attr]
    assert not widened({})
    low = widened({"visits": 2})
    assert low and all("after 2 visits" in u.data["why"] for u in low)
    # the record says what was given up and what it had been seen to hold
    lost = {name: row for u in low for name, row in u.data["detail"]["given_up"].items()}
    assert lost["$00FB"]["now"] == "?" and lost["$00FB"]["seen"] and lost["$00FB"]["before"]
    assert all(u.data["detail"]["routines"] == [f"r:{hx(r.sym('start'))}"] for u in low)


def test_a_store_no_run_lists_reaches_its_pointers_bases_plus_the_index() -> None:
    r = ok("reach_two_bases")
    _at, reaches = r.res.view.artifact("store_reaches")
    # the state at the store gives the pointer: two pages, not the `$00` it starts as
    assert reaches[r.sym("first")] == ((0x4000, 0x40FF), (0x5000, 0x50FF))
    st = {parse_hex(s.data["addr"]): s.data["state"] for s in r.of("state")}
    # behind it the port is kept, and so is the pointer: neither is in the store's reach
    assert st[r.sym("kept")].get("$0001") == "$37"
    assert st[r.sym("kept")].get("$00FB") == "$00"
    assert st[r.sym("kept")].get("$00FC") == "{$40,$50}"
    # an entry with no state of the pointer, in a snapshot (which holds what it starts as):
    # `$00` joined with the stored `$40` and `$50`, Y in 0..7
    r = run_snapshot("reach_two_bases", entries=("other",))
    assert r.gate == "PASS"
    _at, reaches = r.res.view.artifact("store_reaches")
    assert reaches[r.sym("first")] == ((0x4000, 0x40FF), (0x5000, 0x50FF))
    assert reaches[r.sym("second")] == ((0x0000, 0x0007), (0x4000, 0x4007), (0x5000, 0x5007))


def test_a_cell_a_counted_loop_steps_keeps_a_range() -> None:
    r = ok("walk_clear")
    st = {parse_hex(s.data["addr"]): s.data["state"] for s in r.of("state")}
    # four passes of `INC $fc` from `$04`: the high byte at the store, and one more after it
    assert st[r.sym("store")].get("$00FC") == "{$04,$05,$06,$07}"
    assert st[r.sym("store")].get("$00FB") == "$00"
    assert st[r.sym("after")].get("$00FC") == "$08"  # (the count is exact: `X` ran 4 to 0)
    _at, reaches = r.res.view.artifact("store_reaches")
    assert reaches[r.sym("store")] == ((0x0400, 0x07FF),)


def test_a_walked_cell_needs_a_bound_on_the_count() -> None:
    r = ok("walk_compare")
    st = {parse_hex(s.data["addr"]): s.data["state"] for s in r.of("state")}
    # the count ends at a constant: a range; it ends at an unknown cell: nothing
    assert st[r.sym("first")].get("$00FC") == "{$04,$05,$06,$07}"
    assert "$00FE" not in st[r.sym("second")]
    _at, reaches = r.res.view.artifact("store_reaches")
    assert r.sym("first") not in reaches  # (four cells: a store the run lists)
    assert r.sym("second") in reaches


def test_the_decimal_flag_is_clear_where_nothing_sets_it() -> None:
    r = ok("flag_d_clear")
    st = {parse_hex(s.data["addr"]): s.data["state"] for s in r.of("state")}
    # the call gave every flag up, and the program has no `SED`: the add is binary
    assert "D" not in st[r.sym("sum")]
    assert st[r.sym("sum")].get("A") == "$41"
    assert r.res.view.artifact("oracle_env").d_universe == d.const(0, 1)


def test_the_decimal_flag_is_unknown_where_paths_with_and_without_sed_meet() -> None:
    r = ok("flag_d_paths")
    st = {parse_hex(s.data["addr"]): s.data["state"] for s in r.of("state")}
    assert not r.res.view.artifact("oracle_env").d_universe.is_const
    # (binary `$41`, decimal `$47`)
    assert st[r.sym("join")].get("D") == "0/1" and st[r.sym("mixed")].get("A") == "{$41,$47}"
    assert st[r.sym("clear")].get("D") == "0" and st[r.sym("clear")].get("A") == "$41"


def test_a_pointer_pair_whose_low_byte_carries_is_walked_as_16_bits() -> None:
    r = ok("walk_rows")
    st = {parse_hex(s.data["addr"]): s.data["state"] for s in r.of("state")}
    # 25 rows of 40 from `$0400`: the store reaches the 1000 screen cells
    _at, reaches = r.res.view.artifact("store_reaches")
    assert reaches[r.sym("store")] == ((0x0400, 0x07E7),)
    assert st[r.sym("store")].get("$00FC") == "{$04,$05,$06,$07}"
    # X went from 25 to 0: after the loop the pointer is the start plus 25 rows
    assert st[r.sym("after")].get("$00FB") == "$E8"
    assert st[r.sym("after")].get("$00FC") == "$07"


def test_two_pointer_pairs_stepped_on_one_carry_are_walked_together() -> None:
    r = ok("walk_rows_two")
    st = {parse_hex(s.data["addr"]): s.data["state"] for s in r.of("state")}
    # the colour pointer's low byte is a copy of the screen pointer's; both highs step on the
    # carry: each store reaches its own 1000 cells
    _at, reaches = r.res.view.artifact("store_reaches")
    assert reaches[r.sym("screen")] == ((0x0400, 0x07E7),)
    assert reaches[r.sym("colour")] == ((0xD800, 0xDBE7),)
    assert st[r.sym("colour")].get("$00FE") == "{$D8,$D9,$DA,$DB}"
    after = st[r.sym("after")]
    assert (after.get("$00FD"), after.get("$00FE")) == ("$E8", "$DB")


def test_a_loop_counted_by_a_16_bit_pair_down_or_up_to_zero_is_walked() -> None:
    r = ok("walk_count16")
    st = {parse_hex(s.data["addr"]): s.data["state"] for s in r.of("state")}
    _at, reaches = r.res.view.artifact("store_reaches")
    # 1000 passes of 8 from `$2000` (every cell before), then 512 of 4 from `$4000`
    assert reaches[r.sym("store")] == ((0x2000, 0x3F3F),)
    third = reaches[r.sym("third")]
    assert third[0] == (0x4000, 0x4000) and third[-1] == (0x47FC, 0x47FC) and len(third) == 512
    after = st[r.sym("after")]
    assert (after.get("$00FB"), after.get("$00FC")) == ("$40", "$3F")
    assert (after.get("$00F7"), after.get("$00F8")) == ("$00", "$48")
    assert after.get("$0001") == "$37"  # (no store reached the port)
    # a count read from a timer may start at zero: 65,536 passes, no bound
    assert reaches[r.sym("second")] == ((0, 0xFFFF),)


def test_a_walked_cell_holds_its_last_value_after_the_loop() -> None:
    r = ok("walk_clear")
    st = {parse_hex(s.data["addr"]): s.data["state"] for s in r.of("state")}
    assert st[r.sym("after")].get("$00FC") == "$08"  # (four pages on from `$04`)


def test_a_stores_reach_is_joined_over_its_calling_contexts() -> None:
    r = ok("reach_contexts")
    _at, reaches = r.res.view.artifact("store_reaches")
    # `$4000` and `$5080`, not the four bases the joined entry would give
    assert reaches[r.sym("store")] == ((0x4000, 0x40FF), (0x5080, 0x517F))
    sources = dict(r.res.view.artifact("reach_sources")[r.sym("store")])
    assert sources == {
        (r.sym("one"),): ((0x4000, 0x40FF),),
        (r.sym("two"),): ((0x5080, 0x517F),),
    }
    # one caller that does not know the pointer: every cell, and the sources say through whom
    r = ok("reach_contexts_unknown")
    _at, reaches = r.res.view.artifact("store_reaches")
    assert reaches[r.sym("store")] == ((0, 0xFFFF),)
    sources = dict(r.res.view.artifact("reach_sources")[r.sym("store")])
    assert sources == {
        (r.sym("one"),): ((0x4000, 0x40FF),),
        (r.sym("two"),): ((0x5080, 0x517F),),
        (r.sym("three"),): ((0, 0xFFFF),),
    }


def test_a_pointer_store_reaches_the_port_only_where_its_range_does() -> None:
    r = ok("port_pointer_range")
    st = {parse_hex(s.data["addr"]): s.data["state"] for s in r.of("state")}
    # $C000-$C3FF: an unknown address, but never the port
    assert st[r.sym("near")].get("$0001") == "$37" and st[r.sym("near")].get("$0000") == "$2F"
    # any address: the port holds its old value or the stored one (before: `$37`, `$2F`)
    assert st[r.sym("far")].get("$0001") == "{$11,$37}"
    assert st[r.sym("far")].get("$0000") == "{$11,$2F}"


def test_a_runaway_pointer_store_takes_the_port() -> None:
    r = ok("packed_runaway")
    st = {parse_hex(s.data["addr"]): s.data["state"] for s in r.of("state")}
    # the destination pointer counts up for ever (before: `$37` at every instruction)
    assert "$0001" not in st[r.sym("fill")] and "$0001" not in st[r.sym("unrle")]


def test_a_jump_back_to_the_own_entry_joins_the_entry_state() -> None:
    r = ok("jmp_own_entry")
    st = r.get(f"state:{hx(r.sym('walk'))}")
    assert st is not None
    y = st.data["state"].get("Y")
    # Y is 0, 2, 4, ... from the call and the loop, and 1 from the two jumps back to `walk`
    assert y is None or _admits(y, 1), y
    for site in ("reset", "viacall"):
        before = r.get(f"state:{hx(r.sym(site) + 2 if site == 'reset' else r.sym(site) + 3)}")
        assert before is not None and before.data["state"].get("Y") == "$01", site
    assert not r.of("infeasible"), [i.id for i in r.of("infeasible")]


def _admits(text: str, v: int) -> bool:
    """A state record's value text (`$01`, `{$00,$02}`, `%0000xxx0`, `$00-$08`) admits `v`."""
    if text.startswith("%"):
        bits = text[1:]
        return all(b == "x" or int(b) == (v >> (len(bits) - 1 - i)) & 1 for i, b in enumerate(bits))
    if text.startswith("{"):
        return f"${v:02X}" in text[1:-1].split(",")
    if "-" in text:
        lo, hi = (int(t.strip("$"), 16) for t in text.split("-", 1))
        return lo <= v <= hi
    return text == f"${v:02X}"


def test_work_area_cells_are_variables_not_vic_data() -> None:
    """snapshot-start 6.10 (a): a directly addressed zero-page or page-3 cell is a variable
    with its own object and label; the VIC claims give up the pages that hold one."""
    r = run_snapshot("zp_under_weak_charset")
    assert r.gate == "PASS"
    for a, n in ((0x02, 1), (0xFB, 2), (0x0340, 1)):
        o = r.obj(a)
        assert (o.data["kind"], parse_hex(o.data["start"]), parse_hex(o.data["end"])) == (
            "variable",
            a,
            a + n,
        )
    names = {parse_hex(x.data["addr"]): x.data["name"] for x in r.of("label")}
    assert names[0x02] == "zp_02" and names[0xFB] == "zp_fb"
    assert r.obj(0x10).data.get("kind") not in ("screen_data", "charset")


def test_a_directly_addressed_cell_is_never_leftover() -> None:
    """snapshot-start 6.10 (b): a cell read and written only by its address is a variable."""
    r = ok("direct_cell_leftover")
    o = r.obj(r.sym("flag"))
    assert o.data["class"] == "data" and o.data["kind"] == "variable"
    assert (parse_hex(o.data["start"]), parse_hex(o.data["end"])) == (
        r.sym("flag"),
        r.sym("flag") + 1,
    )
    assert r.obj(r.sym("flag") + 1).data["class"] == "unknown"


def test_terminated_strings_keep_their_text_kind() -> None:
    """snapshot-start 6.10 (c): a terminator extent over a string the text detector reads keeps
    its bounds, and the kind is text; (d) the pointer table is `.word` of the strings' labels."""
    r = ok("text_pointer_table")
    for name in ("woe", "gone", "again"):
        o = r.obj(r.sym(name))
        assert o.data["kind"] == "text", (name, o.data)
        assert o.data["bounds"]["end"]["basis"] == "terminator"
    src = r.main_asm()
    assert '.text "OH, WOE! YOUR SPELLS ARE GONE!"' in src
    assert f".word dat_text_{r.sym('woe'):04x}, dat_text_{r.sym('gone'):04x}" in src


def test_resolve_does_not_run_again_for_its_own_partition() -> None:
    r = ok("partition_round_two")
    # (before: round 3 only took away the lineage of round 2, because resolve read its own
    # objects back from the store; 4 rounds, and the final facts never held a lineage record)
    assert r.res.rounds == 3, r.res.rounds
    assert not [j for j in r.res.journal if j["type"] == "lineage" and j["op"] == "remove"]
    (lin,) = r.of("lineage")
    assert lin.data["before"]["class"] == "unknown" and lin.data["round"] == 2


def test_an_infeasible_arm_does_not_change_when_other_cells_at_its_branch_do() -> None:
    r = ok("infeasible_state_moves")
    # (before: the record's `why` held every known cell at the branch, so it changed in round 3
    # when the callee found in round 2 set `flag`, and the walk ran again for it)
    flips = [j for j in r.res.journal if j["type"] == "infeasible" and j["op"] != "add"]
    assert not flips, flips
    (arm,) = r.of("infeasible")
    assert arm.data["why"] == "flag C known at the branch: C = 0"


def test_copied_code_that_calls_its_storage_copy_round_trips() -> None:
    r = ok("copy_run_both")
    # (the gate: the call's operand names the storage address inside the `.pseudopc` block)
    stored = r.sym("payload") + r.sym("mid") - r.sym("relocated")
    assert stored in {parse_hex(x.data["entry"]) for x in r.of("routine")}
    assert f".label sub_{stored:04x} = * - (" in r.main_asm()

"""Rules from plan `small-faults`: one purpose-built program each (tests/data/programs/)."""

from __future__ import annotations

from conftest import needs_kickass
from programs import Ran, run
from rc64.analyze.util import hx

pytestmark = needs_kickass


def ok(name: str, *entries: int) -> Ran:
    r = run(name, *entries)
    assert r.gate == "PASS", f"{name}: the rebuilt program is not byte-identical"
    assert r.res.converged, f"{name}: did not converge ({r.res.still_changing})"
    return r


def test_a_jump_onto_a_written_variable_is_no_proven_instruction() -> None:
    r = ok("patched_opcode")
    var = r.get(f"ins:{hx(r.sym('cell'))}")
    assert var is None or var.authority == "inferred"
    tog = r.get(f"ins:{hx(r.sym('tog'))}")
    assert tog is not None and tog.authority == "derived"
    (v,) = r.of("opcode_value")
    assert v.data["site"] == hx(r.sym("cell")) and v.data["values"] == ["$00", "$79", "$89"]


def test_a_copied_instructions_operand_is_the_copied_one() -> None:
    r = ok("bank_out_copy")
    s = r.get("summary:$E000")
    assert s is not None and not s.data["havoc"]
    assert set(s.data["cells"]) == {"$D020"}


def test_a_word_table_read_at_one_constant_index_selects_its_string() -> None:
    r = ok("ctx_print_one")
    rec = r.get(f"call_arg:{hx(r.sym('start') + 2)}")
    assert rec is not None
    (word,) = rec.data["words"]
    assert word["value"] == hx(r.sym("m1")) and len(word["by"]) == 2, word


def test_the_timed_machine_reads_the_ports_input_bits_high() -> None:
    from rc64.trace.timed import Timed

    m = Timed({})
    m.write(0, 0x2F)
    m.write(1, 0xE7)  # what the KERNAL's IOINIT stores: bit 4 (datasette sense) is an input
    assert m.read(1) == 0xF7 and m.read(0) == 0x2F


def test_a_run_value_is_held_at_a_later_layout_store() -> None:
    from tracehelp import hand_trace, with_traces

    base = ok("vic_seen_held")
    at = ["start", "start+3", "start+6", "start+9", "start+11"]
    r = with_traces(base, {"t": hand_trace(base, "machine", at, {"start+6": {"a": [0x18]}})})
    (lay,) = [x for x in r.of("vic_layout_fact") if x.data["charset"] == "$2000"]
    assert lay.authority == "inferred"
    assert lay.data["sites"] == [hx(r.sym("start") + 11)]  # (the last store in its block)
    assert not [x for x in base.of("vic_layout_fact") if x.data["charset"] == "$2000"]


def test_a_call_in_a_shared_tail_names_the_routines_that_share_it() -> None:
    from rc64 import show

    r = ok("shared_tail_call")
    text = show.routine(r.ws, r.sym("put"))
    want = f"{hx(r.sym('tail'))} in code shared by sub_{r.sym('one'):04x}, sub_{r.sym('two'):04x}"
    assert want in text and "in no routine" not in text, text

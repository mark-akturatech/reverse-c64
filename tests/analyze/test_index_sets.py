"""The `index_sets` pass on `named_constants.asm`: which immediates select an entry, a state or a
command, which only look like it, and the halves of an address."""

from __future__ import annotations

from typing import Any, cast

from conftest import needs_kickass
from programs import Ran, run
from rc64.analyze.base import RunContext
from rc64.analyze.finish.index_flow import Event, Flow, Term
from rc64.analyze.finish.index_sets import IndexSets
from rc64.analyze.util import hx

pytestmark = needs_kickass


def holding(r: Ran, table: str) -> dict[str, Any]:
    (d,) = [
        x.data
        for x in r.of("index_set")
        if any(t["base"] == hx(r.sym(table)) for t in x.data["tables"])
    ]
    return d


def members(d: dict[str, Any]) -> set[tuple[int, str]]:
    return {(m["value"], m["how"]) for m in d["members"]}


def test_a_message_number_through_the_routine_it_is_passed_to() -> None:
    r = run("named_constants")
    assert r.gate == "PASS"
    d = holding(r, "messages")
    # (the callee doubles A: the entry is the number passed, not the offset it makes)
    assert {t["scale"] for t in d["tables"]} == {2}
    assert members(d) == {(0, "call"), (1, "call"), (2, "branch"), (0, "first")}
    assert {"routine": f"r:{hx(r.sym('show'))}", "register": "a"} in d["parameters"]


def test_a_number_handed_over_in_a_scratch_cell() -> None:
    r = run("named_constants")
    d = holding(r, "messages")
    # (the cell counts something else further on: the tie is along the path, not by the cell)
    assert {"routine": f"r:{hx(r.sym('show_kept'))}", "cell": "$0003"} in d["parameters"]
    at = hx(r.sym("by_cell"))
    assert at in {m["site"] for m in d["members"]}
    # 200 starts the count and 40 is a column
    assert not {200, 40} & {m["value"] for x in r.of("index_set") for m in x.data["members"]}


def test_pairs_through_a_doubling_callee() -> None:
    r = run("named_constants")
    assert members(holding(r, "pairs")) == {(3, "call")}


def test_a_direct_index_and_the_loop_bound() -> None:
    r = run("named_constants")
    # `ldx #0` starts the loop: a counter, no entry
    assert members(holding(r, "speeds")) == {(2, "direct"), (5, "count")}


def test_states_stored_and_compared() -> None:
    r = run("named_constants")
    (d,) = [x.data for x in r.of("index_set") if x.data.get("machines")]
    assert members(d) == {(1, "store"), (2, "store"), (1, "compare"), (2, "compare")}


def test_an_equality_is_a_value_and_a_range_test_is_not() -> None:
    r = run("named_constants")
    (d,) = [x.data for x in r.of("index_set") if x.data.get("fetches")]
    assert members(d) == {(0xFF, "compare")}


def test_what_selects_nothing_is_in_no_set() -> None:
    r = run("named_constants")
    tied = {m["site"] for x in r.of("index_set") for m in x.data["members"]}
    ins = {x.data["addr"]: x.data for x in r.of("ins")}
    loose = {d["op"] for a, d in ins.items() if d["mode"] == "imm" and a not in tied}
    assert {7, 0x40, 0x20, 6} <= loose  # a colour, a threshold, a character, a counter's value


def test_the_halves_of_an_address() -> None:
    r = run("named_constants")
    got = {(x.data["half"], x.data["target"], x.data["how"]) for x in r.of("address_half")}
    handler, screen = hx(r.sym("handler")), hx(r.sym("screen"))
    assert got == {
        ("lo", handler, "parameter"),
        ("hi", handler, "parameter"),
        ("hi", screen, "page"),
    }


def test_the_same_facts_give_the_same_records() -> None:
    r = run("named_constants")
    again = list(IndexSets().run(r.res.view, RunContext(b"", "")))
    want = [x for t in ("address_half", "index_set", "sprite_frame_use") for x in r.of(t)]
    assert {x.id: x.data for x in again} == {x.id: x.data for x in want}


def test_a_branch_into_the_routine_and_a_loop_down_to_zero() -> None:
    assert (2, "branch") in members(holding(run("named_constants"), "messages"))
    assert members(holding(run("index_top_bit"), "colours")) == {(3, "last")}


def test_command_bytes_in_the_data_and_no_argument() -> None:
    r = run("int_pattern_player")
    (d,) = [x.data for x in r.of("index_set") if x.data.get("command_tables")]
    (t,) = r.of("command_table")
    args = {c["value"]: c["args"] for c in t.data["commands"] if "value" in c}
    at = {b["addr"]: b["value"] for b in d["bytes"]}
    assert {0xFE, 0xFF} <= set(at.values()) and any(args.values())
    for a, v in at.items():
        for k in range(1, args[v] + 1):
            assert hx(int(a[1:], 16) + k) not in at


def test_the_bound_of_a_search_that_leaves_early() -> None:
    r = run("search_loop")
    assert r.gate == "PASS"
    d = holding(r, "slots")
    # its own bound, and the caller's compare of what it returns
    assert [(m["value"], m["how"]) for m in d["members"]] == [(6, "count")] * 2
    assert hx(r.sym("start") + 3) in {m["site"] for m in d["members"]}
    # the other search returns 6 without looking: only its own bound counts its table
    assert members(holding(r, "sizes")) == {(7, "count")}
    assert len(holding(r, "sizes")["members"]) == 1


def test_a_compare_does_not_depend_on_the_order_of_its_paths() -> None:
    """The paths are a set, whose order differs from process to process."""
    r = run("compare_two_tables")
    assert 7 not in {m["value"] for x in r.of("index_set") for m in x.data["members"]}
    p = IndexSets()
    p.view, p.up, p.members, p.bytes, p.flow = r.res.view, {}, {}, {}, Flow(r.res.view)
    p.counted = {r.sym("timers")}
    p.steady = set()
    good, bad = Term(("elem", r.sym("kinds"))), Term(("elem", r.sym("timers")))
    for terms in ((good, bad), (bad, good)):
        p._compare(r.sym("start"), Event("compare", r.sym("test"), cast(Any, terms), 7))
        assert not p.members


def test_a_state_waited_for_in_another_routine() -> None:
    r = run("key_states")
    assert r.gate == "PASS"
    (d,) = [x.data for x in r.of("index_set") if x.data.get("machines")]
    at = {m["site"]: m["value"] for m in d["members"]}
    assert at[hx(r.sym("wait_compare"))] == 64
    assert sorted(at.values()) == [3, 5, 6, 64, 64]


def test_a_frame_stored_in_every_pointer_by_a_loop() -> None:
    r = run("sprite_frame_fill")
    (d,) = [x.data for x in r.of("sprite_frame_use")]
    assert d == {"site": hx(r.sym("fill")), "value": 0x80, "frame": "$2000"}

"""The `idioms` pass (idioms spec): table-backed state machines found at the writer, their
index bounds, comparison chains, and their adoption as dispatch tables by `vector_tracking`."""

from __future__ import annotations

from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64.analyze.util import hx
from rc64.cli import main

pytestmark = needs_kickass


def _machine(name: str, form: str = "table") -> tuple[Ran, Any]:
    r = run(name)
    assert r.gate == "PASS" and r.res.converged
    (sm,) = [s for s in r.of("state_machine") if s.data["form"] == form]
    return r, sm


def _targets(r: Ran, cell: int, site: int) -> dict[str, str]:
    return {
        v.data["target"]: v.authority
        for v in r.of("vector_value")
        if v.data["cell"] == hx(cell) and v.data.get("site") == hx(site)
    }


def _code(r: Ran, addr: int) -> str:
    ins = r.get(f"ins:{hx(addr)}")
    assert ins is not None, f"{hx(addr)} was not walked"
    return ins.authority


def test_intro_states_jump_in_another_routine() -> None:
    r, sm = _machine("sm_intro_states")
    d = sm.data
    assert (d["cell"], d["table"], d["stride"]) == (hx(r.sym("cell")), hx(r.sym("list")), 2)
    assert d["index"] == {"register": "y", "scale": 2, "variable": hx(r.sym("idx"))}
    assert d["sites"] == [hx(r.sym("irq"))]
    want = [hx(r.sym(f"s{n}")) for n in range(5)]
    assert [s["target"] for s in d["states"]] == want
    assert [s["index"] for s in d["states"]] == [0, 2, 4, 6, 8]
    # the index is only ever incremented and the table's extent is a fallback
    assert d["bound"] == {"basis": "plausible_prefix", "count": 5} and sm.authority == "inferred"
    assert any(s.startswith("acc:") for s in sm.supports)
    # adopted: five targets from the table, the sixth from the immediate writer
    got = _targets(r, r.sym("cell"), r.sym("irq"))
    assert got == {**dict.fromkeys(want, "inferred"), hx(r.sym("s_init")): "derived"}
    assert not [c for c in r.of("vector_candidate") if c.data["cell"] == hx(r.sym("cell"))]
    for n in range(5):
        assert _code(r, r.sym(f"s{n}")) == "inferred"  # walked, proving nothing
    assert _code(r, r.sym("s_init")) == "derived"
    (tbl,) = r.of("dispatch_table")
    assert tbl.data["state_machine"] == sm.id and tbl.data["index_basis"] == "plausible_prefix"
    assert tbl.authority == "inferred" and sm.id in tbl.supports


def test_per_voice_fetch_is_bounded_by_the_loop_counter() -> None:
    r, sm = _machine("sm_voice_fetch")
    d = sm.data
    assert d["bound"] == {"basis": "loop_counter", "count": 3} and sm.authority == "derived"
    assert [s["target"] for s in d["states"]] == [hx(r.sym(f"f{n}")) for n in range(3)]
    assert d["sites"] == [hx(r.sym("fetch"))]
    got = _targets(r, r.sym("v"), r.sym("fetch"))
    assert got == dict.fromkeys([hx(r.sym(f"f{n}")) for n in range(3)], "derived")
    for n in range(3):
        assert _code(r, r.sym(f"f{n}")) == "derived"


def test_one_cell_filled_from_two_tables_takes_both() -> None:
    r = run("sm_two_tables")
    assert r.gate == "PASS" and r.res.converged
    machines = {s.data["table"]: s for s in r.of("state_machine")}
    assert set(machines) == {hx(r.sym("fa")), hx(r.sym("fb"))}
    assert all(m.authority == "derived" for m in machines.values())
    got = _targets(r, r.sym("v"), r.sym("go"))
    assert got == dict.fromkeys([hx(r.sym(n)) for n in ("a0", "a1", "b0", "b1")], "derived")
    assert len(r.of("dispatch_table")) == 2
    for n in ("a0", "a1", "b0", "b1"):
        assert _code(r, r.sym(n)) == "derived"


def test_writer_set_bound() -> None:
    r, sm = _machine("sm_writer_set")
    d = sm.data
    assert d["bound"] == {"basis": "writer_set", "count": 3} and sm.authority == "derived"
    assert [s["index"] for s in d["states"]] == [0, 3, 5]
    assert [s["target"] for s in d["states"]] == [hx(r.sym(h)) for h in ("h0", "h3", "h5")]
    assert d["stride"] == 1 and d["hi_table"] == hx(r.sym("hi"))
    for h in ("h0", "h3", "h5"):
        assert _code(r, r.sym(h)) == "derived"
    for h in ("h1", "h2", "h4"):  # in the table, never selected
        ins = r.get(f"ins:{hx(r.sym(h))}")
        assert ins is None or ins.authority == "inferred"


def test_mask_wider_than_the_table_is_cut_to_the_plausible_prefix() -> None:
    r, sm = _machine("sm_mask_table")
    d = sm.data
    assert d["index"]["masked"] and d["bound"] == {"basis": "plausible_prefix", "count": 8}
    assert sm.authority == "inferred"
    assert [s["index"] for s in d["states"]] == list(range(0, 16, 2))
    handlers = {hx(r.sym(f"h{n}")) for n in range(4)}
    assert {s["target"] for s in d["states"]} == handlers
    assert _targets(r, r.sym("cell"), r.sym("go")) == dict.fromkeys(handlers, "inferred")
    assert hx(r.sym("start") + 1) not in {s["target"] for s in d["states"]}


def test_no_plausible_entry_is_an_open_question() -> None:
    r = run("sm_no_plausible")
    assert r.gate == "PASS" and not r.of("state_machine")
    (u,) = [u for u in r.unknowns("state_machine")]
    assert u.type == "unknown.idioms"
    assert hx(r.sym("cell")) in u.data["why"] and hx(r.sym("tbl")) in u.data["why"]
    assert "propose" in u.data["settle"]


def test_a_target_inside_a_proven_instruction_is_a_contradiction() -> None:
    r, sm = _machine("sm_target_inside")
    assert sm.data["bound"]["basis"] == "writer_set"
    bad = hx(r.sym("start") + 1)
    (c,) = r.of("vector_contradiction")
    assert (c.data["cell"], c.data["target"]) == (hx(r.sym("cell")), bad)
    got = _targets(r, r.sym("cell"), r.sym("run"))
    assert got == {hx(r.sym("h0")): "derived", hx(r.sym("h1")): "derived"}
    assert r.get(f"entry:{bad}") is None and r.get(f"ins:{bad}") is None


def test_three_state_comparison_chain() -> None:
    r, sm = _machine("sm_compare_chain", "compare_chain")
    d = sm.data
    assert sm.authority == "derived" and d["variable"] == hx(r.sym("mode"))
    states = {s["value"]: s for s in d["states"]}
    assert {v: s["handler"] for v, s in states.items()} == {
        0: hx(r.sym("ha")), 1: hx(r.sym("hb")), 2: hx(r.sym("hd"))
    }  # fmt: skip
    assert d["default"] == hx(r.sym("hc"))
    assert len(states[0]["writers"]) == 1 and len(states[1]["writers"]) == 1
    assert states[0]["writers"] != states[1]["writers"]
    assert states[2]["writers"] == [] and states[2]["unwritten"] is True
    assert "unwritten" not in states[0]


@pytest.mark.parametrize("name", ["calls_three", "copy_code_c000", "detectors"])
def test_a_program_with_no_idioms_gets_no_records(name: str) -> None:
    r = run(name)
    assert not r.of("state_machine") and not r.of("command_table") and not r.of("idiom_match")


def test_status_counts_state_machines(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["status", str(run("sm_intro_states").ws.root)]) == 0
    assert "state machines: 1 table (derived 0, inferred 1)\n" in capsys.readouterr().out
    assert main(["status", str(run("sm_compare_chain").ws.root)]) == 0
    assert "state machines: 1 compare_chain (derived 1, inferred 0)\n" in capsys.readouterr().out


def test_a_jump_table_ends_where_the_code_it_leads_to_begins() -> None:
    r = run("dispatch_loose_index")
    (t,) = r.of("dispatch_table")
    assert t.data["count"] == 3 and t.data["words"]
    assert t.data["targets"] == [f"${r.sym(n):04X}" for n in ("one", "two", "three")]

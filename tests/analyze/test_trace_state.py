"""Observed values check the oracle and never feed it: a value a run saw
that the derived state excludes is a `contradiction` open question and every state stays as it
was; where the oracle has no value, the state record lists what was seen."""

from __future__ import annotations

from conftest import needs_kickass
from programs import Ran, run
from rc64.analyze import trace_use
from rc64.cpu import domain_abstract as d
from rc64.trace.tracefile import Trace, Values
from tracehelp import machine_trace, with_traces

pytestmark = needs_kickass


def _vice(base: Ran) -> Trace:
    """A hand-made `observed` trace: what the machine saw of the program, to be altered."""
    tr = machine_trace(base, 3)
    tr.recorder = "vice"
    return tr


def _states(r: Ran) -> dict[str, dict[str, str]]:
    return {s.id: s.data["state"] for s in r.of("state")}


def test_a_value_outside_the_derived_set_is_a_contradiction_and_changes_no_state() -> None:
    base = run("trace_dispatch")
    loop = f"${base.sym('loop'):04X}"
    assert base.get(f"state:{loop}").data["state"]["$0001"] == "$35"  # type: ignore[union-attr]
    tr = _vice(base)
    tr.phases[0].values[base.sym("loop")]["port"].add(0x36)
    r = with_traces(base, {"t": tr})
    assert r.gate == "PASS"
    (u,) = r.unknowns("contradiction")
    assert u.type == "unknown.state_propagation" and u.authority == "observed"
    assert u.data["where"] == f"{loop}:$0001"
    assert u.data["detail"] == {
        "instruction": loop,
        "name": "$0001",
        "derived": "$35",
        "observed": "$36",
        "runs": ["t"],
        "evidence": "observed",
    }
    (by,) = [x for x in r.of("trace_value") if loop in x.data["ins"]]
    assert set(u.supports) == {f"state:{loop}", by.id}
    assert _states(r) == _states(base)
    for t in ("entry_state", "summary", "state_port", "infeasible", "rts_target"):
        assert [(x.id, x.data) for x in r.of(t)] == [(x.id, x.data) for x in base.of(t)], t


def test_the_port_is_checked_on_the_bits_wired_to_anything() -> None:
    """A run's `$01` latch may hold bits 6-7 set (the KERNAL interrupt's read-modify-write of
    the pins leaves `$F7`); those bits are not connected, so only bits 0-5 are checked."""
    base = run("trace_dispatch")
    loop = base.sym("loop")
    tr = _vice(base)
    tr.phases[0].values[loop]["port"].add(0xF5)  # ($35 with bits 6-7 set)
    r = with_traces(base, {"t": tr})
    assert r.unknowns("contradiction") == []
    tr.phases[0].values[loop]["port"].add(0xF4)  # (bit 0 differs: still one)
    (u,) = with_traces(base, {"t": tr}).unknowns("contradiction")
    assert (u.data["detail"]["derived"], u.data["detail"]["observed"]) == ("$35", "$F4")


def test_a_value_where_the_oracle_has_none_appears_as_seen() -> None:
    base = run("trace_dispatch")
    find = f"${base.sym('find'):04X}"
    assert "A" not in base.get(f"state:{find}").data["state"]  # type: ignore[union-attr]
    tr = _vice(base)
    tr.phases[0].values[base.sym("find")] = {
        "a": Values([0x7F, 0x3F]),
        "x": Values([0, 1]),
        "port": Values([0x35]),
    }
    r = with_traces(base, {"t": tr})
    s = r.get(f"state:{find}")
    assert s is not None and s.authority == "derived" and r.gate == "PASS"
    # A is unknown there and is shown as seen; X and $01 are derived, agree, and stay as they are
    assert s.data["seen"] == {"values": {"A": "{$3F,$7F}"}, "authority": "observed", "runs": ["t"]}
    assert "A" not in s.data["state"] and r.unknowns("contradiction") == []
    assert _states(r) == _states(base)


def test_a_simulated_run_agrees_with_the_oracle_and_marks_what_it_saw_inferred() -> None:
    base = run("trace_dispatch")
    events = [{"frame": 1 + 2 * i, "joy2": [m]} for i, m in enumerate(("up", "down", "left"))]
    r = with_traces(base, {"t": machine_trace(base, 8, events)})
    assert r.gate == "PASS" and r.unknowns("contradiction") == []
    assert _states(r) == _states(base)
    marks = [s.data["seen"] for s in r.of("state") if "seen" in s.data]
    assert marks and {m["authority"] for m in marks} == {"inferred"}
    find = r.get(f"state:${base.sym('find'):04X}")
    assert find is not None and "A" in find.data["seen"]["values"]


def test_more_values_than_a_trace_keeps_are_checked_by_their_common_bits() -> None:
    many = Values(range(0x30, 0x3A)).to_json()  # ten values: only %0011xxxx is kept
    assert isinstance(many, dict)
    assert str(trace_use.seen_value(many)) == "%0011xxxx"
    assert trace_use.check(d.top(), many) is None
    assert trace_use.check(d.tnum(0x30, 0x0F), many) is None
    # a derived constant cannot hold ten values; a derived bit the values disagree with
    assert trace_use.check(d.const(0x35), many) == "%0011xxxx"
    assert trace_use.check(d.tnum(0x80, 0x0F), many) == "%0011xxxx"
    assert trace_use.check(d.of({0x35, 0x36}), [0x35, 0x37, 0x38]) == "{$37,$38}"
    assert trace_use.check(d.symbol("x"), [1]) is None

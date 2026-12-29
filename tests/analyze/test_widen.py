"""Widening at a loop head: a changing cell goes to unknown, except the port, which goes to the
set of values it can hold (the seed and every value the program stores there)."""

from __future__ import annotations

from types import SimpleNamespace

from rc64.analyze.state.propagation import StatePropagation
from rc64.cpu import domain_abstract as d
from rc64.cpu.state import AState, Env


def test_the_port_widens_to_its_universe_not_to_unknown() -> None:
    old, new = AState(), AState()
    old.mem = {0x01: d.const(0x37), 0x1000: d.const(1)}
    new.mem = {0x01: d.const(0x36), 0x1000: d.const(2)}
    fake = SimpleNamespace(
        _tr=None, port_values={0: d.const(0x2F), 1: d.join(d.const(0x37), d.const(0x36))}
    )
    w, lost = StatePropagation._widen(fake, old, new, Env())  # type: ignore[arg-type]
    assert w.mem[0x1000].is_top
    assert w.mem[0x01].members(8) == frozenset({0x36, 0x37})
    # what was given up: the value before, the value seen, what it is taken as from here on
    assert set(lost) == {("$0001", "$37", "$36", "{$36,$37}"), ("$1000", "$01", "$02", "?")}

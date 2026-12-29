"""Interrupt-written I/O registers and calls that return into another routine's entry on
snapshot inputs (`irq-io-writes`).

A main loop with I clear keeps the colour registers the snapshot holds and names the
multiplexer-style handler that rewrites them under `irq_writers`; a read there joins what the
handler writes, through the register's read model. A `JSR` whose call returns into an entry the
snapshot's stack names hands that entry the state after the call.
"""

from __future__ import annotations

import functools
from typing import Any

from conftest import needs_kickass
from programs import Ran, run_snapshot
from rc64.analyze.util import hx

pytestmark = needs_kickass


@functools.cache
def colours() -> Ran:
    r = run_snapshot("snap_irq_colours", pc="loop", port=0x35, p=0x20)
    assert r.gate == "PASS"
    return r


def state(r: Ran, addr: int) -> dict[str, Any]:
    s = r.get(f"state:{hx(addr)}")
    assert s is not None, f"no state at {hx(addr)}"
    return s.data


def test_unrolled_handler_stores_are_named_where_the_irq_can_come() -> None:
    r = colours()
    irq = hx(r.sym("irq"))
    (cells,) = r.data("irq_cells")
    assert cells["cells"]["$D029"]["values"] == ["$08"]  # (`lda tab+8,x` with X = $00)
    st = state(r, r.sym("loop") + 3)  # after `lda $d029`, I clear
    assert st["state"]["I"] == "0" and st["state"]["$D029"] == "$00"  # (the main line's)
    writers = st["irq_writers"]
    assert isinstance(writers, dict)
    assert {f"$D0{c:02X}" for c in range(0x27, 0x2F)} <= set(writers[irq])


def test_a_read_joins_the_handler_value_through_the_read_model() -> None:
    # sprite colours read back with the top nibble set: the snapshot's $00 reads $F0 and the
    # handler's $08 reads $F8
    r = colours()
    st = state(r, r.sym("loop") + 3)["state"]
    assert isinstance(st, dict) and st["A"] == "{$F0,$F8}"


def test_a_call_returning_into_a_stack_entry_hands_it_the_state_after_the_call() -> None:
    r = run_snapshot("snap_call_into_entry", pc="inside", entries=("main",))
    assert r.gate == "PASS"
    ret = r.sym("ret")
    e = r.get(f"entry:{hx(ret)}")
    assert e is not None and e.data["sources"] == ["stack_return"]
    (tc,) = [t for t in r.of("tail_call") if t.data["to"] == hx(ret)]
    assert tc.data["src"] == hx(r.sym("main") + 5) and tc.data["via"] == "fallthrough"
    # the snapshot saved $D028 = $00; `main` stores $05 before its call
    st = state(r, ret)["state"]
    assert isinstance(st, dict) and st["$D028"] == "{$00,$05}"

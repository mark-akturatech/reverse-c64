"""Observed values against the oracle: a check, never an input.

A run sees some of the values a register or cell takes, so its set is a lower bound of the
truth. Where the derived value excludes a value a run saw, that is a `contradiction` open
question (an analysis bug or an emulation gap: either is worth knowing) and the derived state
stands. Where the derived value is unknown, the observed set is shown beside it as `seen`.
The stack pointer is checked but not shown: a state does not list it. `$01` is checked on its
bits 0-5 (`PORT_BITS`): bits 6-7 are not connected on a C64, a run's latch holds there what
the KERNAL's read-modify-write of the pins left (`$F7` after its interrupt), and the analysis
starts from `$37`.
"""

from __future__ import annotations

from typing import Any

from rc64.analyze.trace_use import check, seen_value
from rc64.cpu import domain_abstract as d
from rc64.cpu.state import AState, Env

NAMES = (("a", "A"), ("x", "X"), ("y", "Y"), ("sp", "SP"), ("port", "$0001"))
PORT_BITS = 0x3F  # the `$01` bits wired to anything


def port_bits(av: d.AV) -> d.AV:
    """A derived `$01` with bits 6-7 left open, so a run's value there is never excluded."""
    free = ~PORT_BITS & 0xFF
    if av.kind == "set":
        return d.of({v & PORT_BITS | m for v in av.vals for m in (0, 0x40, 0x80, 0xC0)})
    if av.kind == "tnum":
        return d.tnum(av.tv & PORT_BITS, av.tm | free)
    return av


def compare(
    st: AState, env: Env, regs: dict[str, Any]
) -> tuple[dict[str, str], list[tuple[str, str, str]]]:
    """(the values seen where the state knows none, the (name, derived, observed excluded)
    of every value the state excludes) at one instruction."""
    seen: dict[str, str] = {}
    bad: list[tuple[str, str, str]] = []
    for key, name in NAMES:
        obs = regs.get(key)
        if obs is None:
            continue
        av = st.cell(1, env) if key == "port" else getattr(st, key)
        if av.is_top:
            if key != "sp":
                seen[name] = str(seen_value(obs))
            continue
        out = check(port_bits(av) if key == "port" else av, obs)
        if out is not None:
            bad.append((name, str(av), out))
    return seen, bad

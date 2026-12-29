"""Where a call to a routine that computes its own return address comes back.

A routine whose `RTS` pulls an address computed from the return address it pulled (`frames`:
an exit `computed`, as inline arguments are stepped over) is run once per call site from the
oracle's state at the `JSR`, with the return address the `JSR` pushes on the stack. Every
instruction must have one successor (every branch decided), the run must stay in the routine
and call nothing, and its `RTS` must pull one address: then that address is where the call
comes back, proven (`call_return`, derived). Anything else: no record, and the walk keeps its
guess (the terminator scan, at inferred).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

from rc64.cpu import domain_abstract as d
from rc64.cpu import interp
from rc64.cpu.decode import Instruction
from rc64.cpu.state import AState, Env

LIMIT = 4096  # instructions one run may take (a string of up to a few hundred bytes)


def resume(
    st: AState,
    site: int,
    callee: int,
    members: set[int],
    ins_at: Callable[[int], Instruction],
    env: Env,
    interrupted: Callable[[AState], AState],
) -> int | None:
    """The address `JSR callee` at `site` comes back to, or None when the run cannot say."""
    s = st.fork()
    ret = (site + 2) & 0xFFFF
    s.stack = (d.const(ret >> 8), d.const(ret & 0xFF))
    a = callee
    for _ in range(LIMIT):
        if a not in members:
            return None
        step = interp.step(interrupted(s), ins_at(a), env)
        if len(step.succs) != 1:
            return None
        sc = step.succs[0]
        if sc.kind == interp.RTS_DISPATCH and sc.value is not None:
            m = sc.value.members(2)
            return next(iter(m)) if m is not None and len(m) == 1 else None
        if sc.kind not in (interp.NEXT, interp.JUMP, interp.BRANCH) or sc.target is None:
            return None
        a, s = sc.target, sc.state
    return None


def sites(
    routines: dict[int, dict[str, object]], calls: Iterable[tuple[int, int]]
) -> list[tuple[int, int]]:
    """(JSR site, callee) for every call to a routine with a `computed` exit."""
    computed = {
        e
        for e, data in routines.items()
        if any(x.get("kind") == "computed" for x in data.get("exits", ()))  # type: ignore[attr-defined]
    }
    return sorted((s, t) for s, t in calls if t in computed)

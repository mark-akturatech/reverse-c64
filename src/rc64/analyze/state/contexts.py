"""Calling contexts: entry states keyed by up to `k` call sites (default 2: the call site and
the caller's own call site), merged when they agree, widened to depth 1 past `MAX_CONTEXTS`, and
the reports for values lost to the caps.
"""

from __future__ import annotations

from itertools import chain

from rc64.analyze.util import hx
from rc64.cpu import domain_abstract as d
from rc64.cpu.domain_abstract import AV
from rc64.cpu.state import AState, Env

MAX_CONTEXTS = 16


def i_set(st: AState) -> bool:
    """I is known set: no IRQ can be taken here."""
    i = st.flags["i"]
    return bool(i.is_const and i.const == 1)


def mem_differs(ctxs: dict[tuple[int, ...], AState], env: Env) -> bool:
    states = list(ctxs.values())
    keys = set().union(*(st.mem.keys() for st in states))
    first = states[0]
    return any(st.cell(k, env) != first.cell(k, env) for st in states[1:] for k in keys)


def value_caps(ctxs: dict[tuple[int, ...], AState]) -> dict[str, list[int]]:
    """Every value of a cell whose entry join across contexts holds more than 8 values."""
    out: dict[str, list[int]] = {}
    if len(ctxs) < 2:
        return out
    seen: dict[str | int, set[int]] = {}
    for st in ctxs.values():
        regs: tuple[tuple[str | int, AV], ...] = (("A", st.a), ("X", st.x), ("Y", st.y))
        for name, v in chain(regs, st.mem.items()):
            # a known-bits value is no list of callers' values: joining it loses nothing
            # (only a set lists its members; one holds at most `MAX_SET` of them)
            if v.kind == "set":
                seen.setdefault(name, set()).update(v.vals)
    for name, vals in seen.items():
        if len(vals) > d.MAX_SET:
            out[name if isinstance(name, str) else hx(name)] = sorted(vals)
    return out


# the KERNAL's RAM vectors and the CPU's: the words whose pairing decides what code runs
VECTOR_CELLS = frozenset(range(0x0314, 0x031A)) | frozenset(range(0xFFFA, 0x10000))


def crossed_pairs(stores: dict[int, list[tuple[AV, AV, AState]]]) -> set[int]:
    """The store sites of a vector whose two bytes each have several values in one run: the
    joined state has lost which low byte goes with which high byte (a setter that stores a
    vector from A and X for several callers)."""
    many: dict[int, set[int]] = {}  # cell -> the sites that store several values to it alone
    for site, lst in stores.items():
        for addr, v, _post in lst:
            m, vals = addr.members(1), v.members(64)
            if m is None or len(m) != 1 or next(iter(m)) not in VECTOR_CELLS:
                continue
            if vals is not None and len(vals) > 1:
                many.setdefault(next(iter(m)), set()).add(site)
    out: set[int] = set()
    for c, sites in many.items():
        if c + 1 in many:
            out |= sites | many[c + 1]
    return out


def disagreements(
    ctxs: dict[tuple[int, ...], AState], env: Env, most: int = 64
) -> dict[str, list[str]]:
    """The registers and cells the contexts do not agree on, each with the values it has in
    them (at most `most` names, lowest first: a report, not a result)."""
    states = list(ctxs.values())
    out: dict[str, list[str]] = {}
    for name in ("a", "x", "y"):
        vals = {str(getattr(st, name)) for st in states}
        if len(vals) > 1:
            out[name.upper()] = sorted(vals)
    for k in sorted(set().union(*(st.mem.keys() for st in states))):
        if len(out) >= most:
            break
        vals = {str(st.cell(k, env)) for st in states}
        if len(vals) > 1:
            out[hx(k)] = sorted(vals)
    return out

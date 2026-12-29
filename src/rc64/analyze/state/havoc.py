"""Where a summary's havoc comes from and how far it reaches, and why a store
whose address no run lists reaches every cell.

A summary run sets `havoc` in four ways: a store whose address it cannot list (`unlisted`, its
reach the one `StoreReach` found for the site), a call whose callee's summary havocs (`call`,
the callee's own reach), too many bounded stores to keep (`weak_overflow`), and a transfer to
code nothing knows (`unknown_code`, every cell). The reach of the summary's havoc is the union
of those reaches and of every bounded store the run made or a callee's summary carries (a
havoc drops the bounded stores' weak entries, so the cells they cover must be in the reach).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from rc64.analyze.state.summaries import RunOut, Summary
from rc64.analyze.util import hx
from rc64.cpu import domain_abstract as d
from rc64.cpu.domain_abstract import AV
from rc64.cpu.spans import EVERY, Reach, spans, unbounded
from rc64.cpu.state import AMachine, AState

NONE = -1  # a cause with no site
Cause = tuple[str, int]


def _bounds(addr: AV) -> tuple[int, int]:
    return addr.bounds() if addr.kind in ("set", "tnum") and addr.width == 16 else (0, 0xFFFF)


def summary_havoc(
    out: RunOut, called: Iterable[int | None], summaries: dict[int, Summary], senv: Any
) -> tuple[tuple[Cause, ...], Reach]:
    """The causes of a summary run's havoc and the union of their reaches."""
    causes: set[Cause] = set()
    pairs: list[tuple[int, int]] = []
    every = False
    for site, lst in out.stores.items():
        pre = out.pre.get(site)
        for addr, _v, post in lst:
            m = addr.members(16)
            if m is not None and len(m) == 1:
                continue  # (a listed store: the cell is in the summary's own cells)
            if unbounded(addr):
                causes.add(("unlisted", site))
                r = senv.reach(site, addr)
                every |= r == EVERY
                pairs += r or ()
                continue
            pairs.append(_bounds(addr))
            if post.havoc and pre is not None and not pre.havoc:
                causes.add(("weak_overflow", site))
    for t in called:
        if t is None:
            causes.add(("unknown_code", NONE))
            every = True
            continue
        s = summaries.get(t)
        if s is None:
            continue
        pairs += [_bounds(aa) for aa, _v in s.weak]
        if s.havoc:
            causes.add(("call", t))
            every |= s.havoc_reach == EVERY
            pairs += s.havoc_reach
    if not causes:
        # (bounded stores, a callee's among them, met at a call and too many to keep)
        causes.add(("weak_overflow", NONE) if pairs else ("unknown_code", NONE))
        every |= not pairs
    return tuple(sorted(causes)), EVERY if every else spans(pairs)


def reach_text(r: Reach | None) -> str | list[list[str]]:
    """A reach as a record holds it: `every`, or its ranges."""
    if r is None:
        return []
    if r == EVERY:
        return "every"
    return [[hx(lo), hx(hi)] for lo, hi in r]


def cause_data(causes: tuple[Cause, ...]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for kind, at in causes:
        row = {"kind": kind}
        if kind == "call":
            row["routine"] = f"r:{hx(at)}"
        elif at != NONE:
            row["site"] = hx(at)
        out.append(row)
    return out


# ---- why a store reaches every cell ------------------------------------------------------


def pointer_cells(ins: Any, st: AState | None) -> list[int]:
    """The cells the address of a store through a pointer is made of: the pointer's two bytes
    (`(zp),Y`; `(zp,X)` for each X the state allows), or a patched operand's two bytes."""
    op = ins.operand
    if ins.mode == "izy":
        return [op, (op + 1) & 0xFF]
    if ins.mode == "izx":
        xs = st.x.members(256) if st is not None else None
        return sorted({(op + i + k) & 0xFF for i in (xs or ()) for k in (0, 1)})
    return [(ins.addr + 1) & 0xFFFF, (ins.addr + 2) & 0xFFFF]


def full(v: AV) -> bool:
    """`v` says nothing of a byte: every value, or one only a symbol names."""
    m = v.members(256) if v.kind in ("set", "tnum") else None
    return m is None or len(m) >= 256


def why_every(
    ins: Any,
    states: list[AState | None],
    env: Any,
    universe: Callable[[int], AV],
    reaches: dict[int, Reach],
    writers: Callable[[int], list[int]],
) -> dict[str, Any]:
    """Why the store `ins` reaches every cell: `mode`, `no_state`, `index` (an `(zp,X)` whose X
    is unknown), `pointer` (the bytes nothing bounds, each with what leaves it unknown) or
    `unsettled` (the answer did not settle, or no byte alone is unbounded)."""
    from rc64.analyze.state.reach import REACH_MODES  # (reach imports this module)

    if env.reach_all:
        return {"reason": "unsettled"}
    if ins.operand is None or ins.mode not in REACH_MODES:
        return {"reason": "mode"}
    if not states or any(st is None for st in states):
        return {"reason": "no_state"}
    if ins.mode == "izx" and any(st.x.members(256) is None for st in states if st is not None):
        return {"reason": "index"}
    bytes_: dict[int, dict[str, Any]] = {}
    for st in states:
        assert st is not None
        m = AMachine(st, env)
        for c in pointer_cells(ins, st):
            v = m.read(d.const(c, 16))
            if v.kind in ("set", "tnum"):
                if full(v):
                    bytes_.setdefault(c, {"why": "state"})
                continue
            if full(universe(c)):
                bytes_.setdefault(c, _byte_why(c, env, reaches, writers))
    if not bytes_:
        return {"reason": "unsettled"}
    return {"reason": "pointer", "bytes": [{"cell": hx(c), **w} for c, w in sorted(bytes_.items())]}


def _byte_why(
    c: int, env: Any, reaches: dict[int, Reach], writers: Callable[[int], list[int]]
) -> dict[str, Any]:
    """What leaves pointer byte `c` unknown where the state at the store does not say: the
    universe `StoreReach` draws (the start value joined with every value stored there). `why`
    is the first of: `writers` (stores whose value says nothing, such as an `INC` in a loop of
    unknown count), `reached_by` (stores reaching every cell, the byte's own store among them),
    `no_start` (no start value), `stack`, `values` (the stored values together take them all)."""
    out: dict[str, Any] = {}
    ws = writers(c)
    if ws:
        out["writers"] = [hx(s) for s in ws[:8]]
    by = sorted(s for s, r in reaches.items() if r == EVERY or any(lo <= c <= hi for lo, hi in r))
    if by:
        out["reached_by"] = [hx(s) for s in by[:8]]
    if env.initial(c) is None:
        out["no_start"] = True
    if 0x100 <= c < 0x200:
        out["stack"] = True
    why = next((k for k in ("writers", "reached_by", "no_start", "stack") if k in out), "values")
    return {"why": why, **out}

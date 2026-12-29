"""Where a handler can be taken, the state it then starts from, and possible races.

A handler can be taken before any walked instruction where I is not known set (an NMI: anywhere)
and its vector can hold it. A handler another handler installs is never in a mainline state's
vector, so it can be taken wherever a handler that leads to it (through any number of installs)
can. The join of the oracle's states at those points is the handler's entry state.

A race: a pointer pair that interrupt code touches (or a hardware vector, which taking the
interrupt reads) and that mainline sets in two stores while the interrupt can come between them.
"""

from __future__ import annotations

from collections.abc import Iterable
from itertools import compress
from operator import is_not
from typing import TYPE_CHECKING, Any

from rc64.analyze.state.banking import layers
from rc64.analyze.util import hx, parse_hex
from rc64.cpu.state import AState
from rc64.store.records import Record

if TYPE_CHECKING:
    from rc64.analyze.state.irq_model import IrqModel


def _masked(st: AState) -> bool:
    i = st.flags["i"]
    return bool(i.is_const and i.const == 1)


def _holds(m: IrqModel, a: int, st: AState, cell: int, target: int) -> bool:
    """The vector at `cell` can send an interrupt taken before `a` to `target`. The CPU reads
    `$FFFA-$FFFF` from the KERNAL ROM when it is mapped, and only the ROM's own handlers go
    through the RAM vectors at `$0314-$0319`."""
    where = layers(m.ports.get(a), 0xFFFE)
    if (cell >= 0xE000 and "ram" not in where) or (cell < 0xE000 and "kernal" not in where):
        return False
    for c, byte in ((cell, target & 0xFF), (cell + 1, target >> 8)):
        got = st.cell(c, m.env).members(16)
        if got is not None and byte not in got:
            return False
    return True


def _join_next(st: AState, prev: Any, s: AState, env: Any) -> AState:
    """`st` joined with `s`, where `st` already holds the point before (`prev`: its memory,
    bounded stores and havoc). Two points in a row differ in a few cells of hundreds, and a
    cell `s` holds as that point did adds nothing again: only the others are joined."""
    pm, sm = prev[0], s.mem
    if s.weak is not prev[1] or s.havoc != prev[2] or st.havoc != s.havoc or len(pm) != len(sm):
        return st.join(s, env)
    tm = st.mem
    diff = list(compress(sm, map(is_not, sm.values(), map(pm.get, sm))))
    if any(k not in pm or k not in tm for k in diff):
        return st.join(s, env)
    part, some = st.copy(), s.copy()
    part.mem, some.mem = {k: tm[k] for k in diff}, {k: sm[k] for k in diff}
    out = part.join(some, env)
    out.mem = {**tm, **out.mem}
    return out


def entries(
    m: IrqModel, roots: list[int], preds: dict[int, set[int]]
) -> dict[int, tuple[AState | None, dict[str, Any]]]:
    """Handler root -> (the join of the states where it can be taken, the record's data)."""
    vectors: dict[int, set[int]] = {}
    for h in m.view.of("handler_root"):
        vectors.setdefault(parse_hex(h.data["addr"]), set()).add(parse_hex(h.data["cell"]))
    out: dict[int, tuple[AState | None, dict[str, Any]]] = {}
    if m.env is None:
        return out
    # (the handlers of a ring are taken at the same points: one walk of the states for all)
    done: dict[tuple[Any, ...], tuple[AState | None, list[int]]] = {}
    # (a point a handler's run of a shared routine reaches too: its state without that run)
    opened: dict[int, AState | None] = m.view.artifact("irq_open") or {}
    for r in roots:
        nmi = "nmi" in m.kinds[r]
        via = sorted((c, p) for p in preds[r] for c in vectors.get(p, set()))
        st: AState | None = None
        points: list[int] = []
        last: Any = None
        same = done.get((nmi, *via))
        for a in sorted(m.oracle) if same is None else ():
            s = m.oracle[a]
            if not nmi and a in opened:
                got = opened[a]
                if got is None:
                    continue
                s = got
            if (not nmi and _masked(s)) or not any(_holds(m, a, s, c, p) for c, p in via):
                continue
            points.append(a)
            # only memory, the decimal flag and SP reach the handler (its registers and the
            # other flags start unknown): a point that holds what the last one held adds nothing
            key = (s.mem, s.weak, s.havoc, s.flags["d"], s.sp)
            if last is not None and key == last:
                continue
            st = s.copy() if st is None else _join_next(st, last, s, m.env)
            last = key
        if same is None:
            done[(nmi, *via)] = (st, points)
        else:
            st, points = (None if same[0] is None else same[0].copy()), same[1]
        spans: list[list[str]] = []
        end = None
        for a in points:
            if end == a and spans:
                spans[-1][1] = hx(a + m.dec.at(a).length)
            else:
                spans.append([hx(a), hx(a + m.dec.at(a).length)])
            end = a + m.dec.at(a).length
        out[r] = (
            st,
            {
                "handler": hx(r),
                "count": len(points),
                "points": spans,
                "state": st.describe() if st is not None else None,
            },
        )
    return out


def races(m: IrqModel, handler_code: set[int]) -> Iterable[Record]:
    touch: dict[int, set[int]] = {}  # cell -> handler-code sites that read or write it
    for x in m.view.of("xref"):
        site = parse_hex(x.data["site"])
        if site not in handler_code:
            continue
        cells = [parse_hex(c) for c in x.data.get("pointer_cells", [])]
        if x.data["mode"] in ("abs", "zp") and x.data["mn"] not in ("jmp", "jsr"):
            cells.append(parse_hex(x.data["base"]))
        for c in cells:
            touch.setdefault(c, set()).add(site)
    vectors: dict[int, set[str]] = {}
    for h in m.view.of("handler_root"):
        vectors.setdefault(parse_hex(h.data["cell"]), set()).add(h.data["addr"])
    nmi_code = {a for r, c in m.code.items() if "nmi" in m.kinds[r] for a in c}
    for p in m.view.of("pointer"):
        lo, hi = parse_hex(p.data["lo"]), parse_hex(p.data["hi"])
        sites = touch.get(lo, set()) | touch.get(hi, set())
        taken = sorted(vectors.get(lo, set()))
        if not sites and not taken:
            continue
        unmasked = bool(sites & nmi_code) or lo in (0x0318, 0xFFFA)
        pairs: list[list[str]] = []
        for w in p.data.get("writers", []):
            a, b = parse_hex(w["lo_store"]), parse_hex(w["hi_store"])
            if a == b or a in handler_code or b in handler_code:
                continue
            later = m.oracle.get(max(a, b))
            if later is None or (not unmasked and _masked(later)):
                continue
            pairs.append([hx(a), hx(b)])
        if not pairs:
            continue
        data: dict[str, Any] = {
            "cell": hx(lo),
            "hi": hx(hi),
            "mainline": sorted(pairs),
            "interrupt": [hx(s) for s in sorted(sites)],
        }
        if taken:
            data["vector_of"] = taken
        yield m.rec(
            "irq_race",
            f"irq_race:{hx(lo)}",
            "derived",
            data,
            [p.id] + [f"ins:{s}" for pair in sorted(pairs) for s in pair],
        )

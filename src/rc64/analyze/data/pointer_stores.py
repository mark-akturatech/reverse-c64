"""Where a store through a table-loaded pointer lands (a rule of `accessors`).

`STA (q),Y` in a loop of known length, with `q` set in the block from a table word (or a
constant, or the sum of two), writes `length` bytes at each of the pointer's values: the rows
of a window drawn on the screen, the frames copied into a sprite area. `xref` cannot bound
such a store (the pointer has no single value), so its targets are recorded here as a
`pointer_store`, and `memory_roles` gives them their role like any other store.

The pointer may be set by the caller (the search goes on through the call sites of the
routine), and a loop may move it on between calls (`LDA v / CLC / ADC #n / STA v / STA q`,
with `INC q+1` on carry): the record then carries the step as `advance`, its starts are those
of the first pass only, and it is a guess, since nothing says how many passes there are.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from rc64.analyze.util import hx, parse_hex
from rc64.store.records import weakest

if TYPE_CHECKING:
    from rc64.analyze.data.offset_tables import OffsetTables

MAX_TARGETS = 256
MAX_BLOCKS = 128


def _callers(ot: OffsetTables) -> dict[int, list[tuple[int, int]]]:
    """Routine entry -> (block, site) of every call of it."""
    out: dict[int, list[tuple[int, int]]] = {}
    for e in ot.view.of("edge"):
        if e.data["kind"] == "call" and not e.data.get("external"):
            src = parse_hex(e.data["src"])
            b = ot.block_at.get(src)
            if b is not None:
                out.setdefault(parse_hex(e.data["dst"]), []).append((b, src))
    return out


def _advance(ot: OffsetTables, block: int, p: int, ws: list[int]) -> int | None:
    """The step when the block only moves the pointer on: its low byte stored from a cell
    plus a constant, its high byte only incremented (0 for a block that holds only the
    carry into the high byte). None when it writes the pointer any other way."""
    step = 0
    for w in ws:
        ins = ot.acc.dec.at(w)
        if int(ins.operand or 0) == p + 1:
            if ins.mnemonic != "inc":
                return None
            continue
        st = next((x for x in ot.stores(block) if x[0] == w), None)
        if st is None or sorted(o.mode for o in st[2]) != ["cell", "imm"]:
            return None
        step = next(o.base for o in st[2] if o.mode == "imm")
    return step


def reaching(
    ot: OffsetTables, callers: dict[int, list[tuple[int, int]]], site: int, p: int
) -> tuple[list[tuple[Any, Any]], set[int]] | None:
    """The store pairs that set the pointer at `p` on every path to `site`, through callers
    and past blocks that only move it on (their steps), or None when a path has another
    writer or no setter."""
    cells = (p, p + 1)
    start = ot.block_at.get(site)
    if start is None:
        return None
    found: list[tuple[Any, Any]] = []
    steps: set[int] = set()
    seen: set[int] = set()
    todo = [(start, site)]
    while todo:
        b, before = todo.pop()
        if b in seen:
            continue
        seen.add(b)
        ws = [
            w for c in cells for w in ot.writes.get(c, [])
            if ot.block_at.get(w) == b and w < before
        ]  # fmt: skip
        if ws:
            pair = ot._pair(b, p, p + 1, "cell")
            if pair is not None and set(ws) == {pair[0][0], pair[1][0]}:
                found.append(pair)
                continue
            step = _advance(ot, b, p, ws)
            if step is None:
                return None
            if step:
                steps.add(step)
        preds = [(q, 0x10000) for q in ot.preds.get(b, [])] + callers.get(b, [])
        if not preds or len(seen) > MAX_BLOCKS:
            return None
        todo += preds
    return found, steps


def pointer_stores(ot: OffsetTables) -> list[tuple[str, str, dict[str, Any], list[str]]]:
    """(id, authority, data, supports) for every bounded store through a table pointer."""
    out = []
    callers = _callers(ot)
    for site, x in sorted(ot.xref.items()):
        d = x.data
        if d["mode"] != "izy" or d["kind"] != "write" or d.get("ranges"):
            continue
        got = reaching(ot, callers, site, parse_hex(d["base"]))
        length = ot._length(site)
        if got is None or not got[0] or length is None:
            continue
        pairs, steps = got
        lens, basis, lsup = length
        starts: set[int] = set()
        auth = "derived" if len(lens) == 1 and "weak" not in lsup else "inferred"
        if steps:
            auth = "inferred"
        sup = [x.id, *(s for s in lsup if s != "weak")]
        for lo, hi in pairs:
            words = ot._words(lo[2], hi[2])
            terms = [ot._term(a, b) for a, b in words] if words is not None else [None]
            if any(t is None for t in terms):
                starts = set()
                break
            ts = [t for t in terms if t is not None]
            sums = {0}
            for t in ts:
                sums = {(a + v) & 0xFFFF for a in sums for v in t.values}
                auth = weakest(auth, t.authority, *(["inferred"] if not t.bounded else []))
                sup += t.supports
            starts |= sums
            sup += [f"ins:{hx(lo[0])}", f"ins:{hx(hi[0])}"]
        if not starts or len(starts) > MAX_TARGETS:
            continue
        data = {
            "site": hx(site),
            "cell": d["base"],
            "starts": [hx(a) for a in sorted(starts)],
            "len": max(lens),
            "length_basis": basis,
        }
        if steps:
            data["advance"] = sorted(steps)
        out.append((f"pointer_store:{hx(site)}", auth, data, sorted(set(sup))))
    return out

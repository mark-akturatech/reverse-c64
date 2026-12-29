"""Read-modify-write stores of a layout register (a rule of `vic_layout`).

`LDA $D011 / AND #$7F / STA $D011` keeps the bits it does not force: the store's values are
those of the writes that reach its load, changed the same way. Such stores that reach each
other (two places that clear the raster bit) are solved together as a least fixpoint.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rc64.analyze import hwfields as hw
from rc64.analyze.state.reg_reach import SEED, SEED_ASYNC, RegReach

if TYPE_CHECKING:
    from rc64.analyze.data.vic_layout import VicLayout


def rmw(vl: VicLayout, site: int, reg: int) -> tuple[int, list[tuple[str, int]]] | None:
    """`LDA reg`, then only `AND/ORA/EOR #n` on A, then the store at `site`, in one block:
    the load's site and the operations."""
    from rc64.analyze.data.vic_layout import KEEPS_A  # noqa: PLC0415

    seq = vl.block_ins.get(site, [])
    ops: list[tuple[str, int]] = []
    for a in reversed(seq[: seq.index(site)] if site in seq else []):
        ins = vl.dec.at(a)
        mn = ins.mnemonic
        if mn == "lda":
            same = ins.mode == "abs" and int(ins.operand or 0) == reg
            return (a, ops[::-1]) if same else None
        if mn in ("and", "ora", "eor") and ins.mode == "imm":
            ops.append((mn, int(ins.operand or 0)))
        elif mn not in KEEPS_A:
            return None
    return None


def readback(
    vl: VicLayout, values: dict[tuple[int, int], list[hw.Pair]], reach: RegReach
) -> set[tuple[int, int]]:
    """A store of a register's own value with some bits forced (`LDA $D011 / AND #$7F /
    STA $D011`) keeps the other bits: its values are those of the writes that reach the
    load, changed the same way. Such stores that reach each other (or themselves) are
    solved together, as the least fixpoint from the other writes;
    one that some write of unknown value reaches stays unknown, and so do those it
    reaches."""
    from rc64.analyze.data.vic_layout import _trim  # noqa: PLC0415

    todo = {
        (site, r): got
        for (site, r), ps in values.items()
        if any(m for _v, m in _trim(r, ps))
        for got in [rmw(vl, site, r)]
        if got is not None
    }
    deps: dict[tuple[int, int], set[tuple[int, int]]] = {}
    base: dict[tuple[int, int], set[int]] = {}
    bad: set[tuple[int, int]] = set()
    for (site, r), (load, _ops) in todo.items():
        defs = (reach.at(load) or {}).get(r)
        vals: set[int] = set()
        mine: set[tuple[int, int]] = set()
        for d in defs or []:
            if (d, r) in todo:
                mine.add((d, r))
                continue
            ps = vl.seed[r] if d in (SEED, SEED_ASYNC) else values.get((d, r), [])
            if not ps or any(m for _v, m in _trim(r, ps)):
                bad.add((site, r))
            vals |= {v for v, _m in ps}
        if not defs:
            bad.add((site, r))
        deps[site, r], base[site, r] = mine, vals
    while True:  # a store that a store of unknown value reaches is unknown too
        more = {k for k in todo if k not in bad and deps[k] & bad}
        if not more:
            break
        bad |= more
    got: dict[tuple[int, int], set[int]] = {k: set() for k in todo if k not in bad}
    changed = True
    while changed:
        changed = False
        for k in sorted(got):
            ins = base[k] | {v for d in deps[k] for v in got[d]}
            new = set()
            for v in ins:
                for mn, n in todo[k][1]:
                    v = v & n if mn == "and" else v | n if mn == "ora" else v ^ n
                new.add(v)
            if not new <= got[k]:
                got[k] |= new
                changed = True
    for k, vals in got.items():
        if vals:
            values[k] = [(v, 0) for v in sorted(vals)]
    return {k for k, vals in got.items() if vals}

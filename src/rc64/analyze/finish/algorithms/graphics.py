"""The graphics rules: the sprite sort, line draw and circle draw.

A sort by a key table is a known algorithm wherever it is; it is a sprite sort (`sprite_y`)
only when its key cells reach the sprite Y registers somewhere in the program. Line and circle
share an error accumulator: an add or subtract of a non-constant operand followed by a carry or
sign branch whose arm steps a second coordinate and does the opposite operation with another
operand. In a line the operands are the deltas, which the loop never writes; in a circle they
are the coordinates themselves, which the loop steps, and the loop ends on their compare.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64.analyze.finish.algorithms.match import Ctx, Match, calls, cells, merge, reach, table
from rc64.analyze.finish.algorithms.view import Ins, Region, RoutineView

SPRITE_Y = frozenset(range(0xD001, 0xD010, 2))
STORES = {"sta": "a", "stx": "x", "sty": "y"}
STEPS = {"inx", "iny", "dex", "dey", "inc", "dec"}
OPPOSITE = {"adc": "sbc", "sbc": "adc"}
ERROR_BRANCHES = {"bcc", "bcs", "bmi", "bpl"}


def _io(a: int | None) -> bool:
    return a is not None and 0xD000 <= a <= 0xDFFF


def sprite_y_sources(views: Iterable[RoutineView]) -> dict[int, set[int]]:
    """The cells whose value a store puts into a sprite Y register (cell -> store sites): a
    plain store to `$D001`+2n, or an indexed store based there, its register followed back to
    the cells it was loaded from (an indexed load gives its base)."""
    out: dict[int, set[int]] = {}
    copies: list[tuple[int, int]] = []  # (source cell, destination cell) of other stores
    for v in views:
        for i in v.ins:
            if i.mn not in STORES or i.cls not in ("m", "m,x", "m,y") or i.cell is None:
                continue
            src = [t for t in v.origin(i, STORES[i.mn]) if isinstance(t, int) and not _io(t)]
            if i.cell in SPRITE_Y:
                for t in src:
                    out.setdefault(t, set()).add(i.a)
            elif not _io(i.cell):
                copies += [(t, i.cell) for t in src if t != i.cell]
    direct = {k: set(v) for k, v in out.items()}
    for s, d in copies:  # one copy away: keys copied (sorted) to a table the registers get
        if d in direct:
            out.setdefault(s, set()).update(direct[d])
    return out


def _branch_after(
    v: RoutineView, i: Ins, kinds: tuple[str, ...], into: Region | None = None
) -> bool:
    """`i` is followed in its block by a branch of `kinds` (back into `into`, if given)."""
    tail = v.after(i)
    if not tail or tail[0].mn not in kinds:
        return False
    return into is None or tail[0].target in into.blocks


# ---- sort ----------------------------------------------------------------------------------


def sprite_sort(v: RoutineView, r: Region, ctx: Ctx) -> list[Match]:
    """A loop that reads order entries (`LDY order,X`), indexes a key table with each
    (`LDA key,Y`, `CMP key,Y` and a branch) and stores order entries back (a swap)."""
    if r.loop is None:
        return []
    loads = [i for i in r.ins if i.mn in ("ldy", "ldx") and i.cls in ("m,x", "m,y")]
    every = {i.cell for i in loads if i.cell is not None and not _io(i.cell)}
    cmps = [
        i for i in r.ins
        if i.mn == "cmp" and i.cls == "m,y" and every & v.origin(i, "y")
        and _branch_after(v, i, ("bcc", "bcs", "beq", "bne"))
    ]  # fmt: skip
    for c in cmps:
        key = c.cell
        # the order list: the entries the compare's index came from, one table (base +-1)
        seed = every & v.origin(c, "y")
        lo, hi = min(seed) - 1, max(seed) + 1
        if hi - lo > 3:
            continue
        bases = {b for b in every if lo <= b <= hi}

        def by_order(i: Ins, bases: set[int] = bases) -> bool:
            return bool(bases & v.origin(i, "y"))

        reads = [i for i in r.ins if i.mn == "lda" and i.cls == "m,y" and i.cell == key
                 and by_order(i)]  # fmt: skip
        swaps = [
            i for i in r.ins
            if i.mn in STORES and i.cls == "m,x" and i.cell is not None and lo <= i.cell <= hi
        ]  # fmt: skip
        moved = [i for i in swaps if bases & v.origin(i, STORES[i.mn])]
        if not reads or len(swaps) < 2 or not moved:
            continue
        sprite = sorted(ctx.sprite_y.get(key or 0, set()))
        m = Match("sprite_sort", "sprite_y" if sprite else "sort", r)
        used = [i for i in loads if i.cell in bases]
        m.rule("order_read", used)
        m.rule("key_compare", [*reads, c, v.after(c)[0]])
        m.rule("swap", swaps)
        m.role("in", "keys", merge(table(ctx, i) for i in [*reads, c]), [*reads, c])
        m.role("out", "order", merge(table(ctx, i) for i in swaps), swaps)
        if sprite:
            m.detail = {"sprite_y_stores": [f"${a:04X}" for a in sprite]}
        return [m]
    return []


# ---- the error accumulator -----------------------------------------------------------------


def _operand(i: Ins, ctx: Ctx) -> int | None:
    """A non-constant operand: a plain cell, or the operand byte of a patched immediate."""
    if i.cls == "m" and i.cell is not None:
        return i.cell
    if i.cls == "imm" and i.a in ctx.patched:
        return i.a + 1
    return None


def _written(r: Region, cell: int) -> list[Ins]:
    return [
        i for i in r.ins
        if i.cell == cell and i.cls == "m"
        and i.mn in ("sta", "stx", "sty", "inc", "dec", "asl", "lsr", "rol", "ror")
    ]  # fmt: skip


def _error_steps(v: RoutineView, r: Region, ctx: Ctx) -> list[tuple[Ins, Ins, Ins, list[Ins]]]:
    """(update, branch, opposite update, arm) per error-term step of the region: an `ADC` or
    `SBC` of a non-constant operand, then a carry or sign branch, one of whose arms does the
    opposite operation with another non-constant operand."""
    out = []
    for b in r.ins:
        if b.mn not in ERROR_BRANCHES:
            continue
        prior = v.before(b)
        s = prior[-1] if prior else None
        if s is None or s.mn not in OPPOSITE or _operand(s, ctx) is None:
            continue
        for taken in (False, True):
            arm = v.arm(b, taken)
            j = next(
                (j for j in arm if j.mn == OPPOSITE[s.mn] and _operand(j, ctx) is not None
                 and _operand(j, ctx) != _operand(s, ctx)), None
            )  # fmt: skip
            if j is not None:
                out.append((s, b, j, arm))
                break
    return out


def _plots(r: Region, v: RoutineView, ctx: Ctx) -> tuple[dict[str, Any], list[Ins]]:
    cl = [i for i in r.ins if i.mn == "jsr" and i.target is not None]
    if cl:
        return calls(i.target for i in cl if i.target is not None), cl
    st = [i for i in r.ins if i.mn == "sta" and i.cls in ("(m),y", "(m,x)", "m,x", "m,y")]
    if st:
        return merge(reach(ctx, i) for i in st), st
    return {}, []


def line_draw(v: RoutineView, r: Region, ctx: Ctx) -> list[Match]:
    """A loop with an error accumulator over two deltas the loop never writes, a step of the
    major axis outside the arm, the minor axis stepped in it, and a plot every pass."""
    if r.loop is None:
        return []
    for s, b, j, arm in _error_steps(v, r, ctx):
        deltas = [x for x in (_operand(s, ctx), _operand(j, ctx)) if x is not None]
        if any(_written(r, d) for d in deltas):
            continue
        minor = [i for i in arm if i.mn in STEPS]
        major = [i for i in r.ins if i.mn in STEPS and i not in arm]
        plot, psites = _plots(r, v, ctx)
        if not minor or not major or not plot:
            continue
        m = Match("line_draw", "patched" if s.cls == "imm" else "cells", r)
        m.rule("error_update", [s, b, j])
        m.rule("minor_step", minor)
        m.rule("major_step", major)
        m.rule("plot", psites)
        m.role("in", "deltas", cells(deltas), [s, j])
        m.role("out", "plot", plot, psites)
        return [m]
    return []


def circle_draw(v: RoutineView, r: Region, ctx: Ctx) -> list[Match]:
    """An octant loop: the error term takes one coordinate every pass and, on its carry or
    sign, the other after that one is stepped; the loop ends on a compare of the two, and plots
    every pass."""
    if r.loop is None:
        return []
    for s, b, j, _arm in _error_steps(v, r, ctx):
        c1, c2 = s.plain, j.plain
        if c1 is None or c2 is None:
            continue
        w1, w2 = _written(r, c1), _written(r, c2)
        if not w1 or not w2:
            continue
        ends = [
            i for i in r.ins
            if i.mn in ("cmp", "cpx", "cpy") and i.plain in (c1, c2)
            and _branch_after(v, i, ("bcs", "bcc", "beq", "bne"), r)
        ]  # fmt: skip
        plot, psites = _plots(r, v, ctx)
        if not ends or not plot:
            continue
        m = Match("circle_draw", "octant", r)
        m.rule("error_update", [s, b, j])
        m.rule("coordinate_steps", [*w1, *w2])
        m.rule("octant_end", [ends[0], v.after(ends[0])[0]])
        m.rule("plot", psites)
        radius = _radius(v, r, [*w1, *w2])
        if radius is not None:
            m.role("in", "radius", cells([radius.plain or 0]), [radius])
        m.role("out", "coordinates", cells([c1, c2]), [*w1, *w2])
        m.role("out", "plot", plot, psites)
        return [m]
    return []


def _radius(v: RoutineView, r: Region, writes: list[Ins]) -> Ins | None:
    """The cell loaded, before the loop, into the register a coordinate is stored from."""
    regs = {w.mn[2] for w in writes if w.mn in ("stx", "sty")}
    head = r.at
    got = None
    for i in v.ins:
        if i.a >= head or r.has(i):
            continue
        if i.mn in ("ldx", "ldy") and i.mn[2] in regs and i.plain is not None:
            got = i
    return got

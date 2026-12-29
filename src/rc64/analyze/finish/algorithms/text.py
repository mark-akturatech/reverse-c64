"""The number-printing rules: hex and decimal digits. A print
names its output: `CHROUT`, or the cells it stores into.
"""

from __future__ import annotations

from typing import Any

from rc64.analyze.finish.algorithms.match import Ctx, Match, cells, kernal, merge, reach, reg
from rc64.analyze.finish.algorithms.view import LEFT, SHIFTS, Ins, Region, RoutineView

CHROUT = 0xFFD2
DIGIT_BASE = {0x2F, 0x30, 0x3A}  # '0' - 1, '0', '9' + 1: a digit counted from the character
POWERS = {0x0A, 0x64}  # 10 and 100 (an 8-bit value)
POWER_PAIRS = {(0xE8, 0x03), (0x10, 0x27), (0x64, 0x00), (0x0A, 0x00)}  # 1000, 10000, 100, 10
TAIL_DEPTH = 2


def _reach(v: RoutineView, ctx: Ctx) -> list[RoutineView]:
    """The routine and the routines it calls or falls into, to depth `TAIL_DEPTH`."""
    out, seen, work = [v], {v.rid}, [(v, 0)]
    while work:
        cur, d = work.pop()
        if d >= TAIL_DEPTH:
            continue
        for t in [*cur.record.get("tail_calls", []), *cur.record.get("calls", [])]:
            rid = f"r:{t}"
            if rid in seen:
                continue
            seen.add(rid)
            got = ctx.view_of(rid)
            if got is not None:
                out.append(got)
                work.append((got, d + 1))
    return out


def _output(
    views: list[RoutineView], ctx: Ctx, near: list[Ins]
) -> tuple[dict[str, Any], list[Ins]]:
    """CHROUT where the code calls it, else the stores of the digits."""
    calls = [i for w in views for i in w.ins if i.mn in ("jsr", "jmp") and i.target == CHROUT]
    if calls:
        return kernal(CHROUT, "CHROUT"), calls
    stores = [i for i in near if i.mn in ("sta", "stx", "sty") and i.cls != "m"]
    stores = stores or [i for i in near if i.mn in ("sta", "stx", "sty")]
    if stores:
        return merge(reach(ctx, i) for i in stores), stores
    return {}, []


def _inputs(v: RoutineView, r: Region) -> dict[str, Any]:
    regs = [x for x in v.record.get("inputs", []) if x in ("a", "x", "y")]
    return reg(*regs) if regs and r.loop is None else {}


# ---- hex -----------------------------------------------------------------------------------


def hex_print(v: RoutineView, r: Region, ctx: Ctx) -> list[Match]:
    """A nibble split (four right shifts of A, `AND #$0F`) mapped to `0-9A-F` (`CMP #$0A` and
    an add of 6 or 7 and of `$30`, or a 16-entry digit table) and output."""
    if r.loop is not None:
        return []
    split = _four_shifts(r)
    if split is None:
        return []
    views = _reach(v, ctx)
    near = [i for w in views for i in w.ins]
    masks = [i for i in near if i.mn == "and" and i.imm(0x0F)]
    if not masks:
        return []
    m = Match("hex_print", "", r)
    mapped = _hex_adjust(views) or _hex_table(views, ctx)
    if mapped is None:
        return []
    m.variant, sites = mapped
    out, osites = _output(views, ctx, near)
    if not out:
        return []
    m.rule("nibble_split", [*split, masks[0]])
    m.rule("digit_map", sites)
    m.rule("output", osites)
    m.role("in", "value", _inputs(v, r) or cells(
        t for t in v.a_from(split[0]) if isinstance(t, int)), [split[0]])  # fmt: skip
    m.role("out", "digits", out, osites)
    return [m]


def _four_shifts(r: Region) -> list[Ins] | None:
    run: list[Ins] = []
    for i in r.ins:
        if i.mn == "lsr" and i.cls == "acc" and (not run or run[-1].block == i.block):
            run.append(i)
            if len(run) == 4:
                return run
        else:
            run = []
    return None


def _hex_adjust(views: list[RoutineView]) -> tuple[str, list[Ins]] | None:
    for w in views:
        for i in w.ins:
            if i.mn != "cmp" or not i.imm(0x0A):
                continue
            tail = w.after(i)
            b = tail[0] if tail else w.next_ins(i)
            if b is None or b.mn not in ("bcc", "bcs"):
                continue
            seq = w.ins[w.pos[i.a] : w.pos[i.a] + 6]
            adj = [j for j in seq if j.mn == "adc" and j.imm(0x06, 0x07)]
            base = [j for j in seq if j.mn in ("adc", "ora") and j.imm(0x30)]
            if adj and base:
                return "adjust", [i, b, *adj, *base]
    return None


def _hex_table(views: list[RoutineView], ctx: Ctx) -> tuple[str, list[Ins]] | None:
    for w in views:
        for i in w.ins:
            if i.mn != "lda" or i.cls not in ("m,x", "m,y") or i.cell is None:
                continue
            got = [ctx.read(i.cell + k) for k in range(16)]
            if any(g is None for g in got):
                continue
            digits = [int(g or 0) for g in got]
            dec = all(digits[k] == digits[0] + k for k in range(10))
            letters = all(digits[k] == digits[10] + k - 10 for k in range(10, 16))
            if dec and letters and digits[10] != digits[9] + 1:
                return "table", [i]
    return None


# ---- decimal -------------------------------------------------------------------------------


def decimal_print(v: RoutineView, r: Region, ctx: Ctx) -> list[Match]:
    got = _subtract(v, r, ctx) if r.loop is None else _divide10(v, r, ctx) or _doubling(v, r, ctx)
    return [got] if got else []


def _digit_map(ins: list[Ins]) -> list[Ins]:
    return [
        i for i in ins
        if i.mn in ("lda", "ldx", "ldy") and i.imm(*DIGIT_BASE)
        or i.mn == "adc" and i.imm(0x2F, 0x30) or i.mn == "ora" and i.imm(0x30)
    ]  # fmt: skip


def _power_step(i: Ins, v: RoutineView, ctx: Ctx) -> bool:
    """A subtract (or add back) of a power of ten: a constant, or a table of them."""
    if i.mn not in ("sbc", "adc"):
        return False
    if i.cls in ("m,x", "m,y") and i.cell is not None:
        return _power_table(i, v, ctx)
    if not i.imm():
        return False
    if i.op in POWERS:
        return True
    nxt = next((j for j in v.after(i) if j.mn == i.mn and j.imm()), None)
    return nxt is not None and (i.op, nxt.op) in POWER_PAIRS


def _power_table(i: Ins, v: RoutineView, ctx: Ctx) -> bool:
    """`SBC t,Y` where `t` holds at least three powers of ten: bytes, or the low bytes of
    words (`SBC t+1,Y` for the high byte in the same block)."""
    base = int(i.cell or 0)
    hi = any(j.mn == i.mn and j.cell == base + 1 and j.cls == i.cls for j in v.after(i))
    stride = 2 if hi else 1
    pows = {1, 10, 100, 1000, 10000} if hi else {1, 10, 100}
    vals = []
    for k in range(6):
        lo = ctx.read(base + k * stride)
        h = ctx.read(base + k * stride + 1) if hi else 0
        if lo is None or h is None:
            break
        vals.append(lo | h << 8)
    run = best = 0
    for x in vals:
        run = run + 1 if x in pows else 0
        best = max(best, run)
    return best >= 3


def _count_stored(ins: list[Ins]) -> list[Ins]:
    """A count register moved to A and stored (`TXA / STA digits,X`)."""
    out = []
    for n, i in enumerate(ins):
        if i.mn in ("txa", "tya"):
            st = next((j for j in ins[n + 1 : n + 6] if j.mn == "sta"), None)
            if st is not None:
                out += [i, st]
    return out


def _subtract(v: RoutineView, r: Region, ctx: Ctx) -> Match | None:
    """Loops that subtract (or add back) a power of ten, counting the passes, the counts made
    into digit characters."""
    loops = []
    for reg_ in v.regions():
        if reg_.loop is None:
            continue
        steps = [i for i in reg_.ins if _power_step(i, v, ctx)]
        counts = [i for i in reg_.ins if i.mn in ("inx", "iny", "dex", "dey", "inc", "dec")]
        exits = [
            i for i in reg_.ins
            if i.mn in ("bcs", "bcc", "bmi", "bpl") and i.target in reg_.blocks
            and steps and i.a > steps[0].a
        ]  # fmt: skip
        if steps and counts and exits and not any(c.mn in SHIFTS for c in reg_.ins):
            loops.append((steps, counts, exits))
    if not loops:
        return None
    digits = _digit_map(r.ins)
    tables = [i for st, _c, _e in loops for i in st if not i.imm()]
    if not digits and tables:
        digits = _count_stored(r.ins)
    if not digits:
        return None
    m = Match("decimal_print", "subtract", r)
    m.rule("power_of_ten_loops", [x for st, _c, ex in loops for x in [*st, *ex]])
    m.rule("count", [x for _s, c, _e in loops for x in c])
    m.rule("digit_map", digits)
    first = loops[0][0][0]
    value = _inputs(v, r) or cells(t for t in v.a_from(first) if isinstance(t, int))
    m.role("in", "value", value, [first])
    out, osites = _output([v], ctx, r.ins)
    if out:
        m.role("out", "digits", out, osites)
    else:
        outs = [x for x in v.record.get("outputs", []) if x in ("a", "x", "y")]
        m.role("out", "digits", reg(*outs), [i for i in r.ins if i.mn == "rts"] or digits)
    return m


def _divide10(v: RoutineView, r: Region, ctx: Ctx) -> Match | None:
    """Division by ten bit by bit (a left shift into a remainder, `CMP #10`, `SBC #10` when it
    fits, the quotient bit set), the remainder made a digit and output, per digit."""
    for b, s in v.carry_branches(r):
        if s.mn != "cmp" or not s.imm(0x0A):
            continue
        keep = v.carry_set_arm(b)
        sub = [i for i in keep if i.mn == "sbc" and i.imm(0x0A)]
        qbit = [i for i in keep if i.mn == "inc" and i.plain is not None]
        if not sub:
            continue
        shifts = [i for i in r.ins if i.mn in LEFT and i.plain is not None]
        if not shifts:
            continue
        digits = [i for i in _digit_map(r.ins) if i.mn in ("adc", "ora")]
        out, osites = _output([v], ctx, r.ins)
        if not digits or not out:
            continue
        m = Match("decimal_print", "divide10", r)
        m.rule("shift", shifts)
        m.rule("divide_by_ten", [s, b, *sub, *qbit])
        m.rule("digit_map", digits)
        m.rule("output", osites)
        m.role("in", "value", cells(c for c in (i.plain for i in shifts) if c is not None), shifts)
        m.role("out", "digits", out, osites)
        return m
    return None


def _doubling(v: RoutineView, r: Region, ctx: Ctx) -> Match | None:
    """In decimal mode, a loop shifting the source out a bit at a time and doubling a BCD
    result with the carry added in (`LDA bcd / ADC bcd / STA bcd`)."""
    span = [i for s in v.decimal for i in s if r.has(i)]
    if not span:
        return None
    doubles = [
        i for i in span
        if i.mn == "adc" and i.plain is not None and i.plain in v.a_from(i)
        and any(j.mn == "sta" and j.plain == i.plain for j in v.after(i)[:1])
    ]  # fmt: skip
    src = [i for i in span if i.mn in LEFT and i.plain is not None and i.plain not in
           {d.plain for d in doubles}]  # fmt: skip
    if not doubles or not src:
        return None
    m = Match("decimal_print", "doubling", r)
    m.rule("decimal_mode", [i for i in v.ins if i.mn in ("sed", "cld")])
    m.rule("source_shift", src)
    m.rule("bcd_double", doubles)
    m.role("in", "value", cells(c for c in (i.plain for i in src) if c is not None), src)
    m.role("out", "bcd", cells(c for c in (i.plain for i in doubles) if c is not None), doubles)
    return m

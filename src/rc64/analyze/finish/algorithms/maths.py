"""The arithmetic rules: multiply, divide, random numbers, BCD add and checksum.
Each returns its matches over one region; a match needs every named condition.
"""

from __future__ import annotations

from typing import Any

from rc64.analyze.finish.algorithms.match import (
    Ctx,
    Match,
    cells,
    chip,
    is_io,
    merge,
    reach,
    reg,
)
from rc64.analyze.finish.algorithms.view import (
    A_WRITERS,
    CELL_CLASSES,
    LEFT,
    RIGHT,
    SHIFTS,
    Ins,
    Region,
    RoutineView,
)
from rc64.analyze.util import parse_hex

CHIP_RANDOM = {0xD41B: "sid_osc3", 0xDC04: "cia1_timer_a", 0xDC05: "cia1_timer_a",
               0xDD04: "cia2_timer_a", 0xDD05: "cia2_timer_a", 0xD012: "raster"}  # fmt: skip
INDEXED = {"m,x", "m,y", "(m),y", "(m,x)"}
DIGIT_CARRY = 0x3A  # the character after '9' (PETSCII and screen code alike)
DIGIT_ZERO = 0x30


def _chain(v: RoutineView, s: Ins, kinds: set[str]) -> list[Ins]:
    """`s` and the shifts of cells just before it in its block that pass the carry into it
    (`LSR hi / ROR lo`): the cells of one multi-byte shift, first shift first."""
    out = [s]
    for j in reversed(v.before(s)):
        if j.mn in kinds and j.plain is not None:
            out.insert(0, j)
        else:
            break
    return out


def _cells(ins: list[Ins]) -> list[int]:
    return [c for c in (i.plain for i in ins) if c is not None]


# ---- multiply ------------------------------------------------------------------------------


def multiply(v: RoutineView, r: Region, ctx: Ctx) -> list[Match]:
    """A loop shifting the multiplier right and, when the bit shifted out is set, adding the
    multiplicand into the product; the product or the multiplicand shifted each pass."""
    if r.loop is None:
        return []
    for b, s in v.carry_branches(r):
        if s.mn not in RIGHT or s.plain is None or not r.has(s):
            continue
        chain = _chain(v, s, RIGHT)
        mult = _cells(chain)
        arm = [i for i in v.carry_set_arm(b) if r.has(i)]
        adds = [i for i in arm if i.mn == "adc" and i.plain is not None and i.plain not in mult]
        if not adds:
            continue
        cand = _cells(adds)
        shifts = [i for i in r.ins if i.mn in SHIFTS and i not in chain and (i.plain not in mult)]
        if not shifts:
            continue
        prod_cells = [
            c
            for i in r.ins
            if (i.mn in SHIFTS or i.mn == "sta") and i not in chain
            for c in [i.plain]
            if c is not None and c not in mult and c not in cand
        ]
        regs = []
        acc = [i for i in r.ins if i.shifts_a and i.mn in RIGHT]
        if acc and not any(j.mn == "sta" for j in v.after(acc[-1])):
            regs.append("a")
        if not prod_cells:
            regs = ["a"] + [x for x in ("x", "y") if _last_transfer(arm, x) in ("tax", "tay")]
        wide = len(mult) > 1 or r.count == 16
        m = Match("multiply_16" if wide else "multiply_8x8", "shift_add", r)
        m.rule("loop", [i for i in r.ins if i.mn in ("bne", "beq", "bcc", "bcs", "bpl", "bmi")
                        and i.target in r.blocks])  # fmt: skip
        m.rule("multiplier_shift", chain)
        m.rule("carry_guarded_add", [b, *adds])
        m.rule("pass_shift", shifts)
        m.role("in", "multiplicand", cells(cand), adds)
        m.role("in", "multiplier", cells(mult), chain)
        prod = [i for i in r.ins if i.plain in prod_cells or (i.shifts_a and "a" in regs)]
        m.role("out", "product", cells(prod_cells) | reg(*regs) if regs else cells(prod_cells),
               prod or adds)  # fmt: skip
        m.detail["counter"] = "induction" if r.count else "shift"
        if r.count:
            m.detail["passes"] = r.count
        return [m]
    return []


def _last_transfer(arm: list[Ins], x: str) -> str | None:
    last = None
    for i in arm:
        if i.mn in (f"ta{x}", f"t{x}a"):
            last = i.mn
    return last


def quarter_square(v: RoutineView, r: Region, ctx: Ctx) -> list[Match]:
    """Two table reads indexed by the sum and the difference of the operands, subtracted, for
    the low and the high byte (`LDA sq,Y / SBC sq,X`)."""
    if r.loop is not None:
        return []
    pairs = []
    for i in r.ins:
        if i.mn != "lda" or i.cls not in ("m,x", "m,y"):
            continue
        for j in v.after(i)[:3]:
            if j.mn == "sbc" and j.cell == i.cell and j.cls in ("m,x", "m,y") and j.cls != i.cls:
                pairs.append((i, j))
                break
    # the square tables are read after the sum (`ADC`) and the difference (`SBC`) are made
    sums: list[Ins] = []
    diffs: list[Ins] = []
    squares = []
    for i, j in pairs:
        before = [k for k in r.ins if k.a < i.a]
        s_ = [k for k in before if k.mn == "adc"]
        d_ = [k for k in before if k.mn == "sbc"]
        if s_ and d_:
            squares.append((i, j))
            sums, diffs = sums or s_, diffs or d_
    bases = {i.cell for i, _j in squares}
    if len(bases) < 2:
        return []
    pairs = squares
    m = Match("multiply_8x8", "quarter_square", r)
    m.rule("sum_and_difference", [sums[0], diffs[0]])
    m.rule("square_tables", [x for p in pairs for x in p])
    ins = [x for x in v.record.get("inputs", []) if x in ("x", "y", "a")]
    outs = [x for x in v.record.get("outputs", []) if x in ("x", "y", "a")]
    m.role("in", "factors", reg(*ins), [r.ins[0]])
    m.role("out", "product", reg(*outs), [x for p in pairs for x in p])
    m.detail["tables"] = cells(b for b in bases if b is not None)["cells"]
    return [m]


# ---- divide --------------------------------------------------------------------------------


def divide(v: RoutineView, r: Region, ctx: Ctx) -> list[Match]:
    """A loop that shifts, trial-subtracts a divisor held in cells, keeps the difference when
    it fits (carry set) and puts the result bit into the quotient."""
    if r.loop is None:
        return []
    for b, s in v.carry_branches(r):
        if s.mn not in ("sbc", "cmp") or not r.has(b):
            continue
        blk = v.before(b)
        subs = [i for i in blk if i.mn in ("sbc", "cmp") and i.plain is not None]
        if not subs:
            continue  # a divide by a constant is not this rule's
        divisor = _cells(subs)
        keep = [i for i in v.carry_set_arm(b) if r.has(i)]
        stores = [i for i in keep if i.mn in ("sta", "stx", "sty") and i.plain is not None]
        if not stores:
            continue
        kept = _cells(stores)
        incs = [i for i in keep if i.mn == "inc" and i.plain is not None]
        rols = [
            i for i in r.ins
            if i.mn == "rol" and i.plain is not None and i.plain not in kept
            and i.plain not in divisor and _carry_from(v, i, b)
        ]  # fmt: skip
        quot = incs or rols
        if not quot:
            continue
        shifts = [
            i for i in r.ins
            if i.mn in SHIFTS and i.plain is not None and i not in rols and i.plain not in divisor
            or i.mn in RIGHT and i.plain in divisor
        ]  # fmt: skip
        if not shifts:
            continue
        left = [i for i in shifts if i.mn in LEFT]
        dividend = [c for c in _cells(left) if c not in kept] or kept
        qc = _cells(quot)
        if any(c in dividend for c in qc):
            qc = dividend
        m = Match("divide", "shift_subtract", r)
        m.rule("pass_shift", shifts)
        m.rule("trial_subtract", [*subs, b])
        m.rule("keep_difference", stores)
        m.rule("quotient_bit", quot)
        m.role("in", "dividend", cells(dividend), left or stores)
        m.role("in", "divisor", cells(divisor), subs)
        m.role("out", "quotient", cells(qc), quot)
        m.role("out", "remainder", cells(kept), stores)
        if r.count:
            m.detail["passes"] = r.count
        return [m]
    return []


def _carry_from(v: RoutineView, i: Ins, b: Ins) -> bool:
    """`i` takes the carry the branch `b` tested: nothing between them sets it."""
    if i.a < b.a:
        return False
    for j in v.ins[v.pos[b.a] + 1 : v.pos[i.a]]:
        if j.mn in ("adc", "sbc", "cmp", "cpx", "cpy", "clc", "sec") or j.mn in SHIFTS:
            return False
    return True


# ---- random numbers ------------------------------------------------------------------------


def prng(v: RoutineView, r: Region, ctx: Ctx) -> list[Match]:
    if r.loop is not None:
        return []
    for rule in (_lfsr, _lfsr_taps, _xorshift, _mul_add, _chip):
        got = rule(v, r, ctx)
        if got is not None:
            return [got]
    return []


def _seed_match(r: Region, variant: str, seed: list[int], sites: list[Ins]) -> Match:
    m = Match("prng", variant, r)
    m.role("in", "seed", cells(seed), sites)
    m.role("out", "seed", cells(seed), sites)
    return m


def _lfsr(v: RoutineView, r: Region, ctx: Ctx) -> Match | None:
    """The seed shifted, and an `EOR #const` taken on the shifted-out carry stored back into
    the seed (Galois form)."""
    for b, s in v.carry_branches(r):
        if s.mn not in SHIFTS:
            continue
        shifted = [j for j in [*v.before(s), s] if j.mn in SHIFTS and j.plain is not None]
        seed = set(_cells(shifted))
        if s.shifts_a:
            seed |= {t for t in v.a_from(s) if isinstance(t, int)}
        if not seed:
            continue
        for arm in (v.arm(b, True), v.arm(b, False)):
            eors = [i for i in arm if i.mn == "eor" and i.imm()]
            back = [
                i for i in arm
                if i.mn == "sta" and i.plain in seed and any(e.a < i.a for e in eors)
            ]  # fmt: skip
            if eors and not back:
                late = v.stored_after(eors[-1], seed)
                back = [late] if late is not None else []
            if eors and back:
                m = _seed_match(r, "lfsr", sorted(seed), [*shifted, *back])
                m.rule("seed_shift", [*shifted, s])
                m.rule("carry_guarded_eor", [b, *eors])
                m.rule("stored_back", back)
                m.detail["taps"] = [f"#{int(e.op or 0):02x}" for e in eors]
                return m
    return None


def _lfsr_taps(v: RoutineView, r: Region, ctx: Ctx) -> Match | None:
    """Taps of a seed cell combined by exclusive-or between shifts of A, the feedback bit
    shifted out of A and rotated into the seed (Fibonacci form)."""
    for seq in v.blocks.values():
        for n, i in enumerate(seq):
            if i.mn not in ("rol", "ror") or i.plain is None:
                continue
            rot = []
            for j in seq[n:]:
                if j.mn not in ("rol", "ror") or j.plain is None:
                    break
                rot.append(j)
            seed = set(_cells(rot))
            prev = seq[:n]
            if not prev or not prev[-1].shifts_a:
                continue
            taps = [j for j in prev if j.mn == "eor" and j.plain in seed]
            shifts = [j for j in prev if j.shifts_a]
            if len(taps) < 2 or len(shifts) < 2:
                continue
            if not any(isinstance(t, int) and t in seed for t in v.a_from(taps[0])):
                continue
            m = _seed_match(r, "lfsr_taps", sorted(seed), [*taps, *rot])
            m.rule("taps", taps)
            m.rule("feedback_shift", shifts)
            m.rule("rotated_into_seed", rot)
            return m
    return None


def _xorshift(v: RoutineView, r: Region, ctx: Ctx) -> Match | None:
    """Shifted copies of the seed exclusive-ored into it: at least two `EOR seed / STA seed`
    after a shift of A."""
    for seq in v.blocks.values():
        pairs = []
        for n, i in enumerate(seq):
            if i.mn != "eor" or i.plain is None:
                continue
            st = next((j for j in seq[n + 1 : n + 3] if j.mn == "sta"), None)
            if st is not None and st.plain is not None:
                pairs.append((i, st))
        seed = {e.plain for e, _s in pairs} & {s.plain for _e, s in pairs}
        pairs = [(e, s) for e, s in pairs if e.plain in seed and s.plain in seed]
        shifts = [i for i in seq if i.shifts_a and pairs and i.a < pairs[-1][0].a]
        if len(pairs) < 2 or not shifts:
            continue
        if not any(isinstance(t, int) and t in seed for t in v.a_from(shifts[0])):
            continue
        sd = sorted(c for c in seed if c is not None)
        m = _seed_match(r, "xorshift", sd, [s for _e, s in pairs])
        m.rule("shifted_copy", shifts)
        m.rule("eor_into_seed", [x for p in pairs for x in p])
        return m
    return None


def _mul_add(v: RoutineView, r: Region, ctx: Ctx) -> Match | None:
    """The seed times a constant (shifted, then itself added) plus a constant, stored back."""
    for seq in v.blocks.values():
        for n, i in enumerate(seq):
            if not (i.shifts_a and i.mn in LEFT):
                continue
            src = {t for t in v.a_from(i) if isinstance(t, int)}
            add = next(
                (j for j in seq[n + 1 :] if j.mn == "adc" and j.plain in src
                 and j.plain in v.a_from(j)), None)  # fmt: skip
            if add is None or add.plain is None:
                continue
            c = add.plain
            seed = {c, c + 1, c - 1}
            consts = [
                j for j in seq[n + 1 :]
                if j.mn == "adc" and j.imm() and j.op and _stored(v, j, seed)
            ]  # fmt: skip
            if not consts:
                continue
            stores = [j for j in seq if j.mn == "sta" and j.plain in seed]
            sd = sorted({j.plain for j in stores if j.plain is not None} | {c})
            m = _seed_match(r, "mul_add", sd, [add, *stores])
            m.rule("times_constant", [i, add])
            m.rule("plus_constant", consts)
            m.rule("stored_back", stores)
            return m
    return None


def _stored(v: RoutineView, j: Ins, seed: set[int]) -> bool:
    """The value A holds after `j` reaches a store into `seed` in the block, A unchanged."""
    for k in v.after(j):
        if k.mn == "sta":
            return k.plain in seed
        if k.mn in A_WRITERS or k.shifts_a:
            return False
    return False


def _chip(v: RoutineView, r: Region, ctx: Ctx) -> Match | None:
    """A random source read from a chip (SID voice 3 output, a CIA timer, the raster line)
    and stored into RAM, combined with something unless it is the SID's noise output."""
    for i in r.ins:
        if i.plain not in CHIP_RANDOM or i.mn not in ("lda", "eor", "adc", "and", "ora", "sbc"):
            continue
        combined = [i] if i.mn != "lda" else []
        for k in v.after(i):
            kept = k.mn == "sta" and k.plain is not None and not is_io(k.plain)
            if kept or k.mn == "rts":
                if not combined and i.plain != 0xD41B:
                    break
                m = Match("prng", "chip", r)
                m.rule("chip_read", [i])
                if combined:
                    m.rule("combined", combined)
                m.rule("stored" if kept else "returned", [k])
                m.role("in", "source", chip(i.plain) | {"name": CHIP_RANDOM[i.plain]}, [i])
                out = cells([k.plain]) if kept and k.plain is not None else reg("a")
                m.role("out", "value", out, [k])
                return m
            if k.mn in ("eor", "adc", "and", "ora", "sbc") or k.shifts_a or k.mn in ("clc", "sec"):
                if k.mn not in ("clc", "sec"):
                    combined.append(k)
                continue
            break
    return None


# ---- BCD add -------------------------------------------------------------------------------


def bcd_add(v: RoutineView, r: Region, ctx: Ctx) -> list[Match]:
    if r.loop is None:
        got = _decimal(v, r, ctx)
        return [got] if got else []
    got = _digits(v, r, ctx)
    return [got] if got else []


def _key(i: Ins) -> tuple[int, str] | None:
    return (i.cell, i.cls) if i.cell is not None and i.cls in CELL_CLASSES else None


def _places(ctx: Ctx, ins: list[Ins]) -> dict[str, Any]:
    """The cells of plain operands, and the reach of indexed ones."""
    return merge([cells(_cells(ins)), *(reach(ctx, i) for i in ins if i.plain is None)])


def _decimal(v: RoutineView, r: Region, ctx: Ctx) -> Match | None:
    """In decimal mode, an add whose result is stored back into a cell the span reads (the
    carry running on through the next cells); not a cell added to itself."""
    for span in v.decimal:
        span = [i for i in span if r.has(i)]
        adds = [i for i in span if i.mn == "adc"]
        if not adds or any(i.cell is not None and i.cell in v.a_from(i) for i in adds):
            continue
        read = {_key(i) for i in span if i.mn in ("lda", "adc")} - {None}
        stores = [i for i in span if i.mn == "sta" and _key(i) in read]
        if not stores:
            continue
        score = {_key(i) for i in stores}
        add_ins = [i for i in adds if any(s.a > i.a for s in stores)]
        if not add_ins:
            continue
        addend = [i for i in add_ins if _key(i) not in score and not i.imm(0)]
        addend += [
            i for i in span
            if i.mn == "lda" and i.a < stores[0].a and _key(i) not in score
            and any(a.a > i.a for a in add_ins)
        ]  # fmt: skip
        m = Match("bcd_add", "decimal", r)
        sed = [i for i in v.ins if i.mn in ("sed", "cld")]
        m.rule("decimal_mode", sed)
        m.rule("carry_chain", add_ins)
        m.rule("stored_back", stores)
        place: dict[str, Any] = _places(ctx, [i for i in addend if not i.imm()])
        consts = [f"#{int(i.op or 0):02x}" for i in addend if i.imm()]
        if consts:
            place["constants"] = consts
        if "in:a" in v.a_from(add_ins[0]) and not any(i.a < add_ins[0].a for i in addend):
            place["registers"] = ["a"]
        if place:
            m.role("in", "addend", place, addend or add_ins[:1])
        reads = [i for i in span if _key(i) in score and i.mn != "sta"]
        m.role("in", "score", _places(ctx, reads), reads)
        m.role("out", "score", _places(ctx, stores), stores)
        return m
    return None


def _digits(v: RoutineView, r: Region, ctx: Ctx) -> Match | None:
    """A digit-character counter: a digit compared with the character after '9', set back to
    '0' and the digit to its left incremented."""
    for i in r.ins:
        if i.mn != "cmp" or not i.imm(DIGIT_CARRY):
            continue
        src = [t for t in v.a_from(i) if isinstance(t, int)]
        nxt = v.after(i)[:1]
        if not src or not nxt or nxt[0].mn not in ("bne", "beq"):
            continue
        b = nxt[0]
        arm = v.arm(b, taken=b.mn == "beq")
        zero = [j for j in arm if j.mn == "lda" and j.imm(DIGIT_ZERO)]
        put = [j for j in arm if j.mn == "sta" and j.cell in src]
        carry = [
            j for j in arm
            if j.mn == "inc" and j.cell is not None and abs(j.cell - src[0]) == 1
        ]  # fmt: skip
        if not (zero and put and carry):
            continue
        m = Match("bcd_add", "digits", r)
        m.rule("digit_compare", [i, b])
        m.rule("reset_to_zero", [*zero, *put])
        m.rule("carry_left", carry)
        m.role("out", "digits", reach(ctx, put[0]), [*put, *carry])
        return m
    return None


# ---- checksum ------------------------------------------------------------------------------


def _nests(v: RoutineView, r: Region) -> bool:
    """The region holds a loop of its own."""
    own = r.loop["header"] if r.loop else None
    return any(
        lp["header"] != own and {parse_hex(b) for b in lp["blocks"]} < set(r.blocks)
        for lp in v.loops
    )


def checksum(v: RoutineView, r: Region, ctx: Ctx) -> list[Match]:
    """A loop reading a buffer through an index or a pointer and accumulating it by `EOR` or
    `ADC` in A or a cell, storing nothing into that buffer; not a copy or a fill."""
    if r.loop is None or any(i.a in ctx.copy_fill for i in r.ins):
        return []
    steps = [i for i in r.ins if i.mn in ("inx", "iny", "dex", "dey")]
    if not steps or _nests(v, r):
        return []
    for i in r.ins:
        if i.mn not in ("eor", "adc") or i.cls not in INDEXED:
            continue
        # the buffer is only read, by the accumulating instruction alone
        if any(j.cell == i.cell and j.cls in INDEXED and j is not i for j in r.ins):
            continue
        writers = [j for j in r.ins if j.mn in A_WRITERS or j.shifts_a]
        variant = "eor" if i.mn == "eor" else "add"
        sum_st: Ins | None = None
        if writers != [i] and not all(j.mn == i.mn and j.cls in INDEXED for j in writers):
            # the sum in a cell: `LDA sum / EOR buf,Y / STA sum`
            sum_st = next(
                (j for j in v.after(i)[:1] if j.mn == "sta" and j.plain is not None), None
            )
            if sum_st is None or sum_st.plain not in v.a_from(i):
                continue
        m = Match("checksum", variant, r)
        m.rule("buffer_read", [i])
        m.rule("accumulate", [i] if sum_st is None else [i, sum_st])
        m.rule("index_step", steps)
        m.role("in", "buffer", reach(ctx, i), [i])
        if sum_st is None:
            m.role("out", "sum", reg("a"), [i])
        else:
            m.role("out", "sum", cells([sum_st.plain or 0]), [sum_st])
        return [m]
    return []

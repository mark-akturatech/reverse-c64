"""Branch refinement: on each arm of a conditional branch, keep only the register values that
take that arm. And the bound of a counted register: where a revisit's join gives up a register's
range for a mask, the range is put back, ended at a constant the routine compares with.

The flags must come from the instruction right before the branch: a `CMP/CPX/CPY #n` (C, Z, N of
r - n) or an instruction whose flags are its result register (`LDA`, `TAX`, `INX`, ...: Z and
N). Then the register is exactly the one the flags describe, and the refinement is exact.
"""

from __future__ import annotations

from collections.abc import Iterable

from rc64.cpu import domain_abstract as d
from rc64.cpu.decode import Instruction
from rc64.cpu.domain_abstract import AV
from rc64.cpu.state import AState

REFINE_FLAG = {  # branch -> (flag, value that takes it)
    "bcs": ("c", 1),
    "bcc": ("c", 0),
    "beq": ("z", 1),
    "bne": ("z", 0),
    "bmi": ("n", 1),
    "bpl": ("n", 0),
}
COMPARE_REG = {"cmp": "a", "cpx": "x", "cpy": "y"}
RESULT_REG = {
    "lda": "a",
    "ldx": "x",
    "ldy": "y",
    "tax": "x",
    "tay": "y",
    "txa": "a",
    "tya": "a",
    "inx": "x",
    "dex": "x",
    "iny": "y",
    "dey": "y",
    "pla": "a",
    "and": "a",
    "ora": "a",
    "eor": "a",
}


def refine(prev: Instruction | None, ins: Instruction, st: AState, taken: bool) -> AState | None:
    """Narrow the register the branch tests to the values that take this arm: after
    `CMP/CPX/CPY #n` (C, Z, N of r - n) or after an instruction whose flags are its result
    register (`LDA`, `TAX`, `INX`, ...: Z and N of r). Only when the setter is the
    instruction right before the branch, so the register is the one the flags describe."""
    if prev is None or ins.mnemonic not in REFINE_FLAG:
        return st
    p = prev
    flag, want = REFINE_FLAG[ins.mnemonic]
    if p.mnemonic in COMPARE_REG and p.mode == "imm":
        reg, n = COMPARE_REG[p.mnemonic], int(p.operand or 0)

        def f(v: int) -> int:
            diff = (v - n) & 0xFF
            return {"c": int(v >= n), "z": int(diff == 0), "n": diff >> 7}[flag]
    elif p.mnemonic in RESULT_REG and flag in ("z", "n"):
        reg = RESULT_REG[p.mnemonic]

        def f(v: int) -> int:
            return {"z": int(v == 0), "n": v >> 7}[flag]
    else:
        return st
    cur: AV = getattr(st, reg)
    m = cur.members(256)
    if m is None:
        return st
    keep = {v for v in m if (f(v) == want) == taken}
    if not keep:
        return None
    if len(keep) == len(m):
        return st
    out = st.copy()
    setattr(out, reg, d.of(keep))
    return out


def marks(instructions: Iterable[Instruction]) -> tuple[int, ...]:
    """Where a count can end in a routine: the constants its compares test against and the value
    before each (`CPX #$0A` after `INX` leaves the loop body with 0..9), and 0, 1 and $FF."""
    out = {0, 1, 0xFF}
    for ins in instructions:
        if ins.mnemonic in COMPARE_REG and ins.mode == "imm" and ins.operand is not None:
            out.update({ins.operand & 0xFF, (ins.operand - 1) & 0xFF})
    return tuple(sorted(out))


def _bounded(old: AV, new: AV, joined: AV, ends: tuple[int, ...]) -> AV:
    """`joined` (the join of `old` and `new`) with the bound of a count put back: where `new`
    goes past `old`, the range ends at the nearest of `ends` instead of at the mask's end. A side
    that already ended at one and grew again ends at the mask's. Never wider than `joined`."""
    if joined.kind not in ("tnum", "top") or joined.hi >= 0:
        return joined
    if old.kind in ("sym", "top") or new.kind in ("sym", "top"):
        return joined
    (ol, oh), (nl, nh) = old.bounds(), new.bounds()
    tv, tm = d.as_tnum(joined)
    lo, hi = min(ol, nl), max(oh, nh)
    if lo < ol:
        lo = tv if ol in ends else max((t for t in ends if t <= lo), default=tv)
    if hi > oh:
        hi = tv | tm if oh in ends else min((t for t in ends if t >= hi), default=tv | tm)
    return d.ranged(tv, tm, lo, hi, joined.width)


def bound_counts(old: AState, new: AState, joined: AState, ends: tuple[int, ...]) -> AState:
    """`joined` with each register's count bound put back (`_bounded`); the same object when
    no register changes."""
    out = joined
    for reg in ("a", "x", "y"):
        j = getattr(joined, reg)
        if j is getattr(old, reg):
            continue
        b = _bounded(getattr(old, reg), getattr(new, reg), j, ends)
        if b is not j and b != j:
            if out is joined:
                out = joined.copy()
            setattr(out, reg, b)
    return out


def pinned(stored: dict[int, AV], pins: dict[int, AV]) -> dict[int, AV]:
    """This sweep's stored values with every pinned cell at its pin: unknown from the first
    value that falls outside it."""
    out = dict(stored)
    for c in stored.keys() & pins.keys():
        if not d.leq(stored[c], pins[c]):
            pins[c] = d.top()
        out[c] = pins[c]
    return out


def pin_moving(stored: dict[int, AV], before: dict[int, AV], pins: dict[int, AV]) -> None:
    """Pin the cells whose stored values still move after six sweeps to the bits all their
    values share. Such a cell is an operand the program counts in or steps by a constant: it
    takes a whole sweep of the program per value and never settles. A pin stays between rounds
    (`stored_pins`, while no instruction is dropped), so the climb is paid for once."""
    for c, v in stored.items():
        was = before.get(c)
        if was is not None and v != was and c not in pins:
            tv, tm = d.as_tnum(d.join(v, was))
            pins[c] = d.tnum(tv, tm)

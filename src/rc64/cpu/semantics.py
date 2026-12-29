"""Instruction semantics, written once over the `Machine` protocol and run by both domains.

ALU operations are the pure integer functions of `alu` (`f_*`) applied through `dom.lift`, so
the abstract domain evaluates exactly the concrete arithmetic on each member of a small value
set. Control
transfers are returned as `Control` values for the caller (the concrete core or the abstract
interpreter) to act on; JSR, RTS, RTI and BRK are handled by those callers because their stack
and return behaviour differs by purpose.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from rc64.cpu.alu import (
    f_adc,
    f_add8,
    f_add16,
    f_and,
    f_ane,
    f_arr,
    f_asl,
    f_bit,
    f_cmp,
    f_dec,
    f_eor,
    f_inc,
    f_ind_hi,
    f_lsr,
    f_lxa,
    f_nz,
    f_ora,
    f_pack_p,
    f_rol,
    f_ror,
    f_sbc,
    f_sbx,
    f_sh,
    f_unpack_p,
    f_word,
)
from rc64.cpu.decode import Instruction
from rc64.cpu.value import Machine

# ---- control results ---------------------------------------------------------------------


@dataclass(frozen=True)
class Branch:
    taken: Any  # one-bit value: 1 when the branch is taken
    flag: str
    want: int
    target: int


@dataclass(frozen=True)
class Jump:
    target: Any  # 16-bit value


Control = Branch | Jump | None

# ---- helpers over the machine -------------------------------------------------------------

W8 = (8,)


def _set_nz(m: Machine[Any], v: Any) -> None:
    m.flags["n"], m.flags["z"] = m.dom.lift(f_nz, (v,), (1, 1))


def read16_zp(m: Machine[Any], zp: Any) -> Any:
    """A little-endian pointer from zero page; the high byte wraps within page 0."""
    lo = m.read(zp)
    (hi_addr,) = m.dom.lift(f_add8, (zp, m.dom.const(1)), (16,))
    hi = m.read(hi_addr)
    (w,) = m.dom.lift(f_word, (lo, hi), (16,))
    return w


def effective_address(m: Machine[Any], ins: Instruction) -> Any:
    """The 16-bit effective address of a memory operand (shared by both domains)."""
    mode, dom = ins.mode, m.dom
    op = m.operand(ins.addr + 1, ins.length - 1, ins.operand or 0)
    if mode in ("zp", "abs"):
        return op
    if mode == "zpx":
        return dom.lift(f_add8, (op, m.x), (16,))[0]
    if mode == "zpy":
        return dom.lift(f_add8, (op, m.y), (16,))[0]
    if mode == "abx":
        return dom.lift(f_add16, (op, m.x), (16,))[0]
    if mode == "aby":
        return dom.lift(f_add16, (op, m.y), (16,))[0]
    if mode == "izx":
        (zp,) = dom.lift(f_add8, (op, m.x), (16,))
        return read16_zp(m, zp)
    if mode == "izy":
        base = read16_zp(m, op)
        return dom.lift(f_add16, (base, m.y), (16,))[0]
    if mode == "ind":
        lo = m.read(op)
        (hi_addr,) = dom.lift(f_ind_hi, (op,), (16,))
        return dom.lift(f_word, (lo, m.read(hi_addr)), (16,))[0]
    raise ValueError(f"no memory operand in mode {mode}")


def base_address(m: Machine[Any], ins: Instruction) -> Any:
    """The address before indexing (for the SHA/SHX/SHY/TAS store value)."""
    if ins.mode == "izy":
        return read16_zp(m, m.operand(ins.addr + 1, 1, ins.operand or 0))
    return m.operand(ins.addr + 1, ins.length - 1, ins.operand or 0)


def fetch(m: Machine[Any], ins: Instruction) -> Any:
    """The operand value: the immediate, the accumulator or the byte at the effective address."""
    if ins.mode == "imm":
        return m.operand(ins.addr + 1, 1, ins.operand or 0)
    if ins.mode == "acc":
        return m.a
    return m.read(effective_address(m, ins))


def _rmw(m: Machine[Any], ins: Instruction, fn: Callable[[Machine[Any], Any], Any]) -> None:
    if ins.mode == "acc":
        m.a = fn(m, m.a)
        return
    ea = effective_address(m, ins)
    m.write(ea, fn(m, m.read(ea)))


# ---- per-mnemonic executors --------------------------------------------------------------


def _shift(
    fn: Callable[..., tuple[int, ...]], with_carry: bool
) -> Callable[[Machine[Any], Any], Any]:
    def go(m: Machine[Any], v: Any) -> Any:
        args = (v, m.flags["c"]) if with_carry else (v,)
        r, c = m.dom.lift(fn, args, (8, 1))
        m.flags["c"] = c
        _set_nz(m, r)
        return r

    return go


def _incdec(fn: Callable[..., tuple[int, ...]]) -> Callable[[Machine[Any], Any], Any]:
    def go(m: Machine[Any], v: Any) -> Any:
        (r,) = m.dom.lift(fn, (v,), W8)
        _set_nz(m, r)
        return r

    return go


ASL, LSR, ROL, ROR = (
    _shift(f_asl, False),
    _shift(f_lsr, False),
    _shift(f_rol, True),
    _shift(f_ror, True),
)
INC, DEC = _incdec(f_inc), _incdec(f_dec)


def _adc(m: Machine[Any], b: Any) -> None:
    r, n, v, z, c = m.dom.lift(f_adc, (m.a, b, m.flags["c"], m.decimal()), (8, 1, 1, 1, 1))
    m.a = r
    m.flags.update(n=n, v=v, z=z, c=c)


def _sbc(m: Machine[Any], b: Any) -> None:
    r, n, v, z, c = m.dom.lift(f_sbc, (m.a, b, m.flags["c"], m.decimal()), (8, 1, 1, 1, 1))
    m.a = r
    m.flags.update(n=n, v=v, z=z, c=c)


def _cmp(m: Machine[Any], reg: Any, b: Any) -> None:
    n, z, c = m.dom.lift(f_cmp, (reg, b), (1, 1, 1))
    m.flags.update(n=n, z=z, c=c)


def _logic(fn: Callable[..., tuple[int, ...]]) -> Callable[[Machine[Any], Instruction], None]:
    def go(m: Machine[Any], ins: Instruction) -> None:
        (m.a,) = m.dom.lift(fn, (m.a, fetch(m, ins)), W8)
        _set_nz(m, m.a)

    return go


def _load(reg: str) -> Callable[[Machine[Any], Instruction], None]:
    def go(m: Machine[Any], ins: Instruction) -> None:
        v = fetch(m, ins)
        setattr(m, reg, v)
        _set_nz(m, v)

    return go


def _store(reg: str) -> Callable[[Machine[Any], Instruction], None]:
    def go(m: Machine[Any], ins: Instruction) -> None:
        m.write(effective_address(m, ins), getattr(m, reg))

    return go


def _transfer(
    src: str, dst: str, flags: bool = True
) -> Callable[[Machine[Any], Instruction], None]:
    def go(m: Machine[Any], ins: Instruction) -> None:
        v = getattr(m, src)
        setattr(m, dst, v)
        if flags:
            _set_nz(m, v)

    return go


def _flag(name: str, value: int) -> Callable[[Machine[Any], Instruction], None]:
    def go(m: Machine[Any], ins: Instruction) -> None:
        m.flags[name] = m.dom.const(value, 1)

    return go


def _regstep(
    reg: str, fn: Callable[..., tuple[int, ...]]
) -> Callable[[Machine[Any], Instruction], None]:
    def go(m: Machine[Any], ins: Instruction) -> None:
        (v,) = m.dom.lift(fn, (getattr(m, reg),), W8)
        setattr(m, reg, v)
        _set_nz(m, v)

    return go


def _rmw_op(fn: Callable[[Machine[Any], Any], Any]) -> Callable[[Machine[Any], Instruction], None]:
    def go(m: Machine[Any], ins: Instruction) -> None:
        _rmw(m, ins, fn)

    return go


def _combo(
    first: Callable[[Machine[Any], Any], Any], then: Callable[[Machine[Any], Any], None]
) -> Callable[[Machine[Any], Instruction], None]:
    """Illegal read-modify-write: modify memory, then combine the new value with A."""

    def go(m: Machine[Any], ins: Instruction) -> None:
        ea = effective_address(m, ins)
        new = first(m, m.read(ea))
        m.write(ea, new)
        then(m, new)

    return go


def _then_logic(fn: Callable[..., tuple[int, ...]]) -> Callable[[Machine[Any], Any], None]:
    def go(m: Machine[Any], v: Any) -> None:
        (m.a,) = m.dom.lift(fn, (m.a, v), W8)
        _set_nz(m, m.a)

    return go


def _then_cmp(m: Machine[Any], v: Any) -> None:
    _cmp(m, m.a, v)


def _bit(m: Machine[Any], ins: Instruction) -> None:
    n, v, z = m.dom.lift(f_bit, (m.a, fetch(m, ins)), (1, 1, 1))
    m.flags.update(n=n, v=v, z=z)


def _php(m: Machine[Any], ins: Instruction) -> None:
    f = m.flags
    (p,) = m.dom.lift(
        f_pack_p, (f["n"], f["v"], m.decimal(), f["i"], f["z"], f["c"], m.dom.const(1, 1)), W8
    )
    m.push(p)


def _plp(m: Machine[Any], ins: Instruction) -> None:
    n, v, d, i, z, c = m.dom.lift(f_unpack_p, (m.pull(),), (1,) * 6)
    m.flags.update(n=n, v=v, d=d, i=i, z=z, c=c)


def _pha(m: Machine[Any], ins: Instruction) -> None:
    m.push(m.a)


def _pla(m: Machine[Any], ins: Instruction) -> None:
    m.a = m.pull()
    _set_nz(m, m.a)


def _nop(m: Machine[Any], ins: Instruction) -> None:
    if ins.mode not in ("imp", "imm"):
        m.read(effective_address(m, ins))


def _lax(m: Machine[Any], ins: Instruction) -> None:
    v = fetch(m, ins)
    m.a = m.x = v
    _set_nz(m, v)


def _sax(m: Machine[Any], ins: Instruction) -> None:
    (v,) = m.dom.lift(f_and, (m.a, m.x), W8)
    m.write(effective_address(m, ins), v)


def _anc(m: Machine[Any], ins: Instruction) -> None:
    (m.a,) = m.dom.lift(f_and, (m.a, fetch(m, ins)), W8)
    _set_nz(m, m.a)
    m.flags["c"] = m.flags["n"]


def _alr(m: Machine[Any], ins: Instruction) -> None:
    (t,) = m.dom.lift(f_and, (m.a, fetch(m, ins)), W8)
    m.a = LSR(m, t)


def _arr(m: Machine[Any], ins: Instruction) -> None:
    r, n, v, z, c = m.dom.lift(
        f_arr, (m.a, fetch(m, ins), m.flags["c"], m.decimal()), (8, 1, 1, 1, 1)
    )
    m.a = r
    m.flags.update(n=n, v=v, z=z, c=c)


def _sbx(m: Machine[Any], ins: Instruction) -> None:
    r, n, z, c = m.dom.lift(f_sbx, (m.a, m.x, fetch(m, ins)), (8, 1, 1, 1))
    m.x = r
    m.flags.update(n=n, z=z, c=c)


def _ane(m: Machine[Any], ins: Instruction) -> None:
    (m.a,) = m.dom.lift(f_ane, (m.a, m.x, fetch(m, ins)), W8)
    _set_nz(m, m.a)


def _lxa(m: Machine[Any], ins: Instruction) -> None:
    (v,) = m.dom.lift(f_lxa, (m.a, fetch(m, ins)), W8)
    m.a = m.x = v
    _set_nz(m, v)


def _las(m: Machine[Any], ins: Instruction) -> None:
    (v,) = m.dom.lift(f_and, (fetch(m, ins), m.sp), W8)
    m.a = m.x = m.sp = v
    _set_nz(m, v)


def _sh(reg: str) -> Callable[[Machine[Any], Instruction], None]:
    def go(m: Machine[Any], ins: Instruction) -> None:
        if reg == "ax":
            (r,) = m.dom.lift(f_and, (m.a, m.x), W8)
        else:
            r = getattr(m, reg)
        (v,) = m.dom.lift(f_sh, (r, base_address(m, ins)), W8)
        m.write(effective_address(m, ins), v)

    return go


def _tas(m: Machine[Any], ins: Instruction) -> None:
    (m.sp,) = m.dom.lift(f_and, (m.a, m.x), W8)
    (v,) = m.dom.lift(f_sh, (m.sp, base_address(m, ins)), W8)
    m.write(effective_address(m, ins), v)


EXEC: dict[str, Callable[[Machine[Any], Instruction], None]] = {
    "lda": _load("a"),
    "ldx": _load("x"),
    "ldy": _load("y"),
    "sta": _store("a"),
    "stx": _store("x"),
    "sty": _store("y"),
    "tax": _transfer("a", "x"),
    "tay": _transfer("a", "y"),
    "txa": _transfer("x", "a"),
    "tya": _transfer("y", "a"),
    "tsx": _transfer("sp", "x"),
    "txs": _transfer("x", "sp", False),
    "and": _logic(f_and),
    "ora": _logic(f_ora),
    "eor": _logic(f_eor),
    "adc": lambda m, i: _adc(m, fetch(m, i)),
    "sbc": lambda m, i: _sbc(m, fetch(m, i)),
    "usbc": lambda m, i: _sbc(m, fetch(m, i)),
    "cmp": lambda m, i: _cmp(m, m.a, fetch(m, i)),
    "cpx": lambda m, i: _cmp(m, m.x, fetch(m, i)),
    "cpy": lambda m, i: _cmp(m, m.y, fetch(m, i)),
    "bit": _bit,
    "asl": _rmw_op(ASL),
    "lsr": _rmw_op(LSR),
    "rol": _rmw_op(ROL),
    "ror": _rmw_op(ROR),
    "inc": _rmw_op(INC),
    "dec": _rmw_op(DEC),
    "inx": _regstep("x", f_inc),
    "iny": _regstep("y", f_inc),
    "dex": _regstep("x", f_dec),
    "dey": _regstep("y", f_dec),
    "clc": _flag("c", 0),
    "sec": _flag("c", 1),
    "cli": _flag("i", 0),
    "sei": _flag("i", 1),
    "cld": _flag("d", 0),
    "sed": _flag("d", 1),
    "clv": _flag("v", 0),
    "pha": _pha,
    "php": _php,
    "pla": _pla,
    "plp": _plp,
    "nop": _nop,
    "slo": _combo(ASL, _then_logic(f_ora)),
    "rla": _combo(ROL, _then_logic(f_and)),
    "sre": _combo(LSR, _then_logic(f_eor)),
    "rra": _combo(ROR, lambda m, v: _adc(m, v)),
    "dcp": _combo(DEC, _then_cmp),
    "isc": _combo(INC, lambda m, v: _sbc(m, v)),
    "lax": _lax,
    "sax": _sax,
    "anc": _anc,
    "alr": _alr,
    "arr": _arr,
    "sbx": _sbx,
    "ane": _ane,
    "lxa": _lxa,
    "las": _las,
    "sha": _sh("ax"),
    "shx": _sh("x"),
    "shy": _sh("y"),
    "tas": _tas,
}

BRANCH_FLAG = {
    "bpl": ("n", 0),
    "bmi": ("n", 1),
    "bvc": ("v", 0),
    "bvs": ("v", 1),
    "bcc": ("c", 0),
    "bcs": ("c", 1),
    "bne": ("z", 0),
    "beq": ("z", 1),
}
CONTROL = {"jsr", "rts", "rti", "brk", "jam"}


def execute(m: Machine[Any], ins: Instruction) -> Control:
    """Run one non-control instruction; branches and JMP return their transfer.

    JSR, RTS, RTI, BRK and JAM must be handled by the caller.
    """
    mn = ins.mnemonic
    if mn in BRANCH_FLAG:
        flag, want = BRANCH_FLAG[mn]
        target = ins.branch_target
        assert target is not None
        return Branch(m.flags[flag], flag, want, target)
    if mn == "jmp":
        if ins.mode == "abs":
            return Jump(m.operand(ins.addr + 1, 2, ins.operand or 0))
        return Jump(effective_address(m, ins))
    if mn in CONTROL:
        raise ValueError(f"{mn} must be handled by the caller")
    EXEC[mn](m, ins)
    return None

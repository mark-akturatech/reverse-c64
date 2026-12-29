"""The 6502's arithmetic as pure integer functions (`f_*`, each returns a tuple).

`semantics` applies them through `dom.lift`, so the abstract domain evaluates exactly the
concrete arithmetic on each member of a small value set; the domains and the interpreter use a
few of them directly.
"""

from __future__ import annotations

from rc64.cpu.decode import indirect_pointer_high


def f_nz(v: int) -> tuple[int, int]:
    return (v >> 7) & 1, int(v == 0)


def f_and(a: int, b: int) -> tuple[int]:
    return (a & b,)


def f_ora(a: int, b: int) -> tuple[int]:
    return (a | b,)


def f_eor(a: int, b: int) -> tuple[int]:
    return (a ^ b,)


def f_asl(v: int) -> tuple[int, int]:
    return (v << 1) & 0xFF, v >> 7


def f_lsr(v: int) -> tuple[int, int]:
    return v >> 1, v & 1


def f_rol(v: int, c: int) -> tuple[int, int]:
    return ((v << 1) | c) & 0xFF, v >> 7


def f_ror(v: int, c: int) -> tuple[int, int]:
    return (v >> 1) | (c << 7), v & 1


def f_inc(v: int) -> tuple[int]:
    return ((v + 1) & 0xFF,)


def f_dec(v: int) -> tuple[int]:
    return ((v - 1) & 0xFF,)


def f_cmp(r: int, b: int) -> tuple[int, int, int]:
    d = (r - b) & 0xFF
    return (d >> 7) & 1, int(d == 0), int(r >= b)


def f_bit(a: int, m: int) -> tuple[int, int, int]:
    return (m >> 7) & 1, (m >> 6) & 1, int((a & m) == 0)


def f_adc(a: int, b: int, c: int, d: int) -> tuple[int, int, int, int, int]:
    """ADC on an NMOS 6502: (result, N, V, Z, C). Decimal mode per the NMOS quirks."""
    binary = a + b + c
    z = int((binary & 0xFF) == 0)
    if not d:
        r = binary & 0xFF
        v = int(((a ^ r) & (b ^ r) & 0x80) != 0)
        return r, r >> 7, v, z, int(binary > 0xFF)
    al = (a & 0x0F) + (b & 0x0F) + c
    if al >= 0x0A:
        al = ((al + 0x06) & 0x0F) + 0x10
    s = (a & 0xF0) + (b & 0xF0) + al
    n = (s >> 7) & 1
    v = int(((a ^ s) & (b ^ s) & 0x80) != 0)
    if s >= 0xA0:
        s += 0x60
    return s & 0xFF, n, v, z, int(s >= 0x100)


def f_sbc(a: int, b: int, c: int, d: int) -> tuple[int, int, int, int, int]:
    """SBC on an NMOS 6502: flags always from the binary result; decimal adjusts A only."""
    binary = a - b - (1 - c)
    r = binary & 0xFF
    n, z = (r >> 7) & 1, int(r == 0)
    v = int(((a ^ b) & (a ^ r) & 0x80) != 0)
    carry = int(binary >= 0)
    if not d:
        return r, n, v, z, carry
    al = (a & 0x0F) - (b & 0x0F) + c - 1
    if al < 0:
        al = ((al - 0x06) & 0x0F) - 0x10
    s = (a & 0xF0) - (b & 0xF0) + al
    if s < 0:
        s -= 0x60
    return s & 0xFF, n, v, z, carry


def f_arr(a: int, imm: int, c: int, d: int) -> tuple[int, int, int, int, int]:
    """ARR: AND then ROR, with the documented NMOS flag and decimal behaviour."""
    t = a & imm
    r = (t >> 1) | (c << 7)
    if not d:
        return r, r >> 7, ((r >> 6) ^ (r >> 5)) & 1, int(r == 0), (r >> 6) & 1
    n, z, v = c, int(r == 0), int(((t ^ r) & 0x40) != 0)
    ah, al = t >> 4, t & 0x0F
    if al + (al & 1) > 5:
        r = (r & 0xF0) | ((r + 6) & 0x0F)
    if ah + (ah & 1) > 5:
        return (r + 0x60) & 0xFF, n, v, z, 1
    return r, n, v, z, 0


def f_sbx(a: int, x: int, imm: int) -> tuple[int, int, int, int]:
    t = a & x
    r = (t - imm) & 0xFF
    return r, r >> 7, int(r == 0), int(t >= imm)


def f_ane(a: int, x: int, imm: int) -> tuple[int]:
    """ANE ($8B), unstable: declared choice with magic constant $EE."""
    return ((a | 0xEE) & x & imm,)


def f_lxa(a: int, imm: int) -> tuple[int]:
    """LXA ($AB), unstable: declared choice with magic constant $EE."""
    return ((a | 0xEE) & imm,)


def f_sh(reg: int, base: int) -> tuple[int]:
    """SHA/SHX/SHY/TAS store value: register AND (high byte of the base address + 1)."""
    return (reg & (((base >> 8) + 1) & 0xFF),)


def f_add16(a: int, b: int) -> tuple[int]:
    return ((a + b) & 0xFFFF,)


def f_add8(a: int, b: int) -> tuple[int]:
    return ((a + b) & 0xFF,)


def f_word(lo: int, hi: int) -> tuple[int]:
    return (lo | hi << 8,)


def f_lo(w: int) -> tuple[int]:
    return (w & 0xFF,)


def f_hi(w: int) -> tuple[int]:
    return (w >> 8,)


def f_ind_hi(ptr: int) -> tuple[int]:
    return (indirect_pointer_high(ptr),)


def f_sp_dec(sp: int) -> tuple[int]:
    return ((sp - 1) & 0xFF,)


def f_sp_inc(sp: int) -> tuple[int]:
    return ((sp + 1) & 0xFF,)


def f_pack_p(n: int, v: int, d: int, i: int, z: int, c: int, b: int) -> tuple[int]:
    return (n << 7 | v << 6 | 0x20 | b << 4 | d << 3 | i << 2 | z << 1 | c,)


def f_unpack_p(p: int) -> tuple[int, int, int, int, int, int]:
    return (p >> 7) & 1, (p >> 6) & 1, (p >> 3) & 1, (p >> 2) & 1, (p >> 1) & 1, p & 1

from __future__ import annotations

from rc64.cpu import alu, interp
from rc64.cpu import domain_abstract as d
from rc64.cpu.decode import decode
from rc64.cpu.state import AState, Env

DOM = d.ABSTRACT


def test_and_on_a_mask_keeps_known_bits() -> None:
    a = d.tnum(0b0000_0111, 0b1111_1000)
    (r,) = DOM.lift(alu.f_and, (a, d.const(0xF8)), (8,))
    assert r.kind == "tnum" and r.tv == 0 and r.tm == 0xF8


def test_set_widens_to_tnum_after_eight_members() -> None:
    v = d.of(set(range(8)))
    assert v.kind == "set"
    v = d.join(v, d.const(8))
    assert v.kind == "tnum" and all(v.contains(i) for i in range(9))


def test_branch_on_unknown_flag_has_two_arms() -> None:
    ins = decode(lambda a: {0x1000: 0xF0, 0x1001: 0x04}.get(a, 0), 0x1000)
    st = interp.step(AState(), ins, Env())
    arms = {s.taken: s for s in st.succs}
    assert set(arms) == {True, False}
    assert arms[True].state.flags["z"] == d.const(1, 1)
    assert arms[False].state.flags["z"] == d.const(0, 1)
    assert arms[True].target == 0x1006 and arms[False].target == 0x1002


def test_symbolic_increment_is_a_transform() -> None:
    v = d.symbol("$C0A0")
    (r,) = DOM.lift(alu.f_inc, (v,), (8,))
    assert r.sym == ("$C0A0", 0xFF, 0, 1, 0)
    assert str(r) == "<$C0A0>+1"


def test_symbolic_mask_composes() -> None:
    v = d.symbol("$0001")
    (r,) = DOM.lift(alu.f_and, (v, d.const(0xF8)), (8,))
    (r,) = DOM.lift(alu.f_ora, (r, d.const(0x05)), (8,))
    assert r.sym == ("$0001", 0xF8, 0x05, 0, 0)
    assert str(r) == "<$0001>&$F8|$05"


def test_partial_symbol_prints_its_unknown_bits() -> None:
    v = d.partial("$0001", 0x27, 0, 0xD8)
    assert v.sym == ("$0001", 0x27, 0, 0, 0xD8)
    assert str(v) == "<$0001>&$27|$00?$D8"
    assert str(d.symbol("$0001")) == "<$0001>"


def test_partial_with_no_entry_bit_is_a_tnum() -> None:
    v = d.partial("$0001", 0, 0x05, 0xD8)
    assert v.kind == "tnum" and v.tv == 0x05 and v.tm == 0xD8


def test_join_of_symbol_and_partial_keeps_the_entry_bits() -> None:
    full = d.symbol("$0001")
    part = d.partial("$0001", 0x27, 0, 0xD8)
    r = d.join(full, part)
    assert r.sym == ("$0001", 0x27, 0, 0, 0xD8)
    assert d.join(part, full) == r
    assert d.leq(full, r) and d.leq(part, r)
    assert not d.leq(r, full)


def test_join_of_two_locations_or_offsets_is_top() -> None:
    assert d.join(d.symbol("$0001"), d.symbol("$0002")).kind == "top"
    (inc,) = DOM.lift(alu.f_inc, (d.symbol("$0001"),), (8,))
    assert d.join(inc, d.symbol("$0001")).kind == "top"


def test_join_of_symbol_and_constant_keeps_agreeing_bits() -> None:
    (low,) = DOM.lift(alu.f_and, (d.symbol("$0001"), d.const(0x07)), (8,))
    r = d.join(low, d.const(0x05))
    # bits 3-7 are zero in both, bits 0-2 are the entry value's or $05: unknown
    assert r.kind == "tnum" and r.tv == 0 and r.tm == 0x07
    part = d.partial("$0001", 0x07, 0x20, 0xD8)
    r = d.join(part, d.const(0x20))
    assert r.kind == "tnum" and r.tv == 0x20 and r.tm == 0xDF


def test_as_tnum_of_a_symbol_gives_its_constant_bits() -> None:
    (r,) = DOM.lift(alu.f_ora, (d.partial("$0001", 0x07, 0, 0xD8), d.const(0x20)), (8,))
    assert d.as_tnum(r) == (0x20, 0xDF)
    assert d.as_tnum(d.symbol("$0001")) == (0, 0xFF)


def test_and_ora_on_a_partial_symbol_stay_symbolic() -> None:
    v = d.partial("$0001", 0x27, 0, 0xD8)
    (r,) = DOM.lift(alu.f_and, (v, d.const(0x0F)), (8,))
    assert r.sym == ("$0001", 0x07, 0, 0, 0x08)
    (r,) = DOM.lift(alu.f_ora, (r, d.const(0x08)), (8,))
    assert r.sym == ("$0001", 0x07, 0x08, 0, 0)
    (r,) = DOM.lift(alu.f_inc, (v,), (8,))
    assert r.kind != "sym"


def test_leq_of_constant_and_partial() -> None:
    part = d.partial("$0001", 0x07, 0x20, 0xD8)
    assert not d.leq(d.const(0x25), part)  # bits 0-2 are the entry value's, not a constant
    assert d.leq(part, d.tnum(0x20, 0xDF))
    assert not d.leq(part, d.tnum(0x00, 0xDF))


def test_a_havocked_state_is_not_covered_by_one_that_is_not() -> None:
    # same registers, flags and tracked cells: only the store through an unknown address differs
    plain, wiped = AState(), AState()
    wiped.havoc = True
    env = Env()
    assert not wiped.leq(plain, env)
    assert wiped.leq(wiped.copy(), env) and plain.leq(plain.copy(), env)
    assert plain.join(wiped, env).havoc


def _values(v: d.AV) -> set[int]:
    return {n for n in range(1 << v.width) if v.contains(n)}


def test_a_range_holds_exactly_its_values() -> None:
    for lo, hi in ((0, 8), (1, 9), (0x7C, 0x83), (16, 40), (0, 255), (5, 5)):
        v = d.ranged(0, 0xFF, lo, hi)
        assert _values(v) == set(range(lo, hi + 1)), (lo, hi)
        assert v.bounds() == (lo, hi)
    odd = d.ranged(1, 0xFE, 0, 40)  # odd values up to 40
    assert _values(odd) == set(range(1, 40, 2)) and odd.bounds() == (1, 39)
    assert d.ranged(0, 0x0F, 0, 200) == d.tnum(0, 0x0F)  # the range takes nothing from the mask
    assert d.ranged(0, 0xFF, 2, 6).kind == "set"
    assert d.ranged(0, 0xFF, 3, 200).is_top  # a byte with no known bit and a long range


def test_operations_on_a_range_hold_every_result() -> None:
    ranges = [d.ranged(0, 0xFF, lo, hi) for lo, hi in ((0, 9), (1, 16), (100, 130), (240, 255))]
    for v in ranges:
        mine = _values(v)
        (inc,) = DOM.lift(alu.f_inc, (v,), (8,))
        (dec,) = DOM.lift(alu.f_dec, (v,), (8,))
        assert {(n + 1) & 0xFF for n in mine} <= _values(inc)
        assert {(n - 1) & 0xFF for n in mine} <= _values(dec)
        for base in (0x31AD, 0x0A00, 0xFFF8):
            (ea,) = DOM.lift(alu.f_add16, (d.const(base, 16), v), (16,))
            assert all(ea.contains((base + n) & 0xFFFF) for n in mine)
        (zp,) = DOM.lift(alu.f_add8, (d.const(0xF8, 16), v), (16,))
        assert all(zp.contains((0xF8 + n) & 0xFF) for n in mine)
        for w in ranges:
            j = d.join(v, w)
            assert mine | _values(w) <= _values(j)
            assert d.leq(v, j) and d.leq(w, j)
            assert d.leq(v, w) == (mine <= _values(w)) or not d.leq(v, w)
    assert _values(DOM.lift(alu.f_inc, (ranges[0],), (8,))[0]) == set(range(1, 11))


def test_an_index_without_a_bound_gives_its_page_of_cells() -> None:
    (ea,) = DOM.lift(alu.f_add16, (d.const(0x31AD, 16), d.top()), (16,))
    assert ea.bounds() == (0x31AD, 0x32AC) and ea.contains(0x31AD) and ea.contains(0x32AC)
    assert not ea.contains(0x31AC) and not ea.contains(0x32AD)  # (in the mask alone before)
    (ten,) = DOM.lift(alu.f_add16, (d.const(0x31AD, 16), d.ranged(0, 0xFF, 0, 9)), (16,))
    assert _values16(ten) == set(range(0x31AD, 0x31B7))
    (zp,) = DOM.lift(alu.f_add8, (d.const(0xF0, 16), d.tnum(0x80, 0x7F)), (16,))
    assert zp.bounds()[1] <= 0xFF  # a zero-page index wraps: no carry into the high byte


def _values16(v: d.AV) -> set[int]:
    return set(v.members(256) or ())


def test_a_join_never_grows_a_range_step_by_step() -> None:
    v = d.of(set(range(9)))
    assert v.bounds() == (0, 8)  # (nine values from one operation keep their range)
    (nxt,) = DOM.lift(alu.f_inc, (v,), (8,))
    assert d.join(v, nxt) == d.tnum(0, 0x0F)  # 0..8 with 1..9: neither's range, so the mask
    assert d.join(v, d.const(3)) == v


def test_a_bounded_store_spares_every_walked_code_byte() -> None:
    class CodeEnv(Env):
        def default(self, addr: int) -> d.AV:
            return d.const(0x10)

        def walked(self, addr: int) -> bool:
            return addr == 0x118D  # (a code byte no store's operand reaches: not `patched`)

    (ea,) = DOM.lift(alu.f_add16, (d.const(0x1100, 16), d.top()), (16,))
    st = AState()
    st.weak = ((ea, d.const(0)),)
    env = CodeEnv()
    assert st.cell(0x118D, env) == d.const(0x10)  # (before: `$00` or `$10`)
    assert st.cell(0x118C, env) == d.join(d.const(0x10), d.const(0))

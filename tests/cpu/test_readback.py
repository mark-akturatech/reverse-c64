"""I/O reads follow the KB's read model (kb/tables/registers.json): written, fixed and
port-under-a-known-DDR bits are known, live and clearing bits unknown."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from rc64 import kbdata
from rc64.cpu import domain_abstract as d
from rc64.cpu.state import AMachine, AState, Env


def read(addr: int, cells: dict[int, d.AV]) -> d.AV:
    return AMachine(AState(mem=dict(cells)), Env()).read(d.const(addr, 16))


def test_colour_register_reads_its_top_nybble_set() -> None:
    assert read(0xD020, {0xD020: d.const(0x05)}) == d.const(0xF5)


def test_d011_bit7_is_unknown() -> None:
    tv, tm = d.as_tnum(read(0xD011, {0xD011: d.const(0x1B)}))
    assert tm == 0x80 and tv == 0x1B


def test_dd00_under_ddr_3f() -> None:
    v = read(0xDD00, {0xDD00: d.const(0x03), 0xDD02: d.const(0x3F)})
    tv, tm = d.as_tnum(v)
    # bits 0-1 and 3-5 are outputs reading the latch; PA2 and PA6-7 are live
    assert tm == 0xC4 and tv == 0x03


def test_dd00_with_unknown_ddr_keeps_no_port_bits() -> None:
    tv, tm = d.as_tnum(read(0xDD00, {0xDD00: d.const(0x03)}))
    assert tm == 0xFF


def test_icr_and_unlisted_io_are_unknown() -> None:
    assert d.as_tnum(read(0xDC0D, {0xDC0D: d.const(0x81)})) == (0x00, 0x9F)  # bits 5-6 read 0
    assert read(0xDE00, {0xDE00: d.const(0x12)}).is_top
    assert read(0xD040, {0xD040: d.const(0x12)}).is_top  # a mirror: not tracked


def _hardware(addr: int, w: int, ddr: int, noise: int) -> int:
    """A reference read: what the chip may return for a written value, a DDR and line noise."""
    r = kbdata.register(addr)
    assert r is not None
    out = 0
    for f in r.read:
        for b in range(f.lo, f.hi + 1):
            bit = 1 << b
            if f.source == "written" or (f.source == "port" and ddr & bit):
                out |= w & bit
            elif f.source == "fixed1":
                out |= bit
            elif f.source in ("live", "clears", "port"):
                out |= noise & bit
    return out


REGS = sorted(a for a in kbdata.registers() if 0xD000 <= a < 0xE000)


@given(st.sampled_from(REGS), st.integers(0, 255), st.integers(0, 255), st.integers(0, 255))
def test_abstract_read_contains_the_hardware_read(addr: int, w: int, ddr: int, noise: int) -> None:
    r = kbdata.register(addr)
    assert r is not None
    cells = {addr: d.const(w)}
    for f in r.read:
        if f.ddr is not None:
            cells[f.ddr] = d.const(ddr)
    got = read(addr, cells)
    hw = _hardware(addr, w, ddr, noise)
    assert got.contains(hw), (hex(addr), w, ddr, noise, str(got))

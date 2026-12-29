"""The register model in rc64.kbdata, against the test KB's register tables."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from rc64 import kbdata

TEST_KB = Path(__file__).parent / "data" / "kb"


@pytest.fixture(autouse=True)
def test_kb(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("RC64_KB", str(TEST_KB))
    for f in (kbdata.table, kbdata.registers, kbdata.io_chips):
        f.cache_clear()
    yield
    for f in (kbdata.table, kbdata.registers, kbdata.io_chips):
        f.cache_clear()


def test_address_fields_of_d018() -> None:
    r = kbdata.register(0xD018)
    assert r is not None and r.write_mode == "plain"
    vm, cb = r.field("VM"), r.field("CB")
    assert (vm.lo, vm.hi, vm.scale, vm.relative_to) == (4, 7, 0x400, "vic_bank")
    assert (cb.lo, cb.hi, cb.scale) == (1, 3, 0x800)
    assert vm.address(vm.value(0x15)) == 0x0400 and cb.address(cb.value(0x15)) == 0x1000


def test_inverted_bank_bits_of_dd00() -> None:
    f = kbdata.register(0xDD00).field("VA14-15")  # type: ignore[union-attr]
    assert [f.address(v) for v in range(4)] == [0xC000, 0x8000, 0x4000, 0x0000]


def test_write_modes() -> None:
    modes = {a: kbdata.register(a).write_mode for a in (0xDD0D, 0xD019, 0xD41B)}  # type: ignore[union-attr]
    assert modes == {0xDD0D: "set_clear_mask", 0xD019: "ack_on_1", 0xD41B: "read_only"}


def test_strobe_bit_of_dc0e() -> None:
    assert kbdata.register(0xDC0E).field("LOAD").strobe  # type: ignore[union-attr]


def test_readback_of_d020_and_d011() -> None:
    b = kbdata.readback(0xD020)
    assert b is not None and (b.written, b.fixed1, b.live) == (0x0F, 0xF0, 0)
    b = kbdata.readback(0xD011)
    assert b is not None and (b.written, b.live) == (0x7F, 0x80)


def test_readback_of_a_port_and_a_clearing_register() -> None:
    b = kbdata.readback(0xDD00)
    assert b is not None and b.ports == ((0x03, 0xDD02), (0x38, 0xDD02)) and b.live == 0xC4
    b = kbdata.readback(0xDD0D)
    assert b is not None and b.clears == 0x9F and b.fixed0 == 0x60 and b.live == 0x9F


def test_unknown_register_and_chips() -> None:
    assert kbdata.register(0x0801) is None and kbdata.readback(0x0801) is None
    vic = next(c for c in kbdata.io_chips() if c["id"] == "vic")
    assert (vic["span"], vic["period"], vic["registers"]) == ("$D000-$D3FF", "$40", 47)

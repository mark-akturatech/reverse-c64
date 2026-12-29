"""The register-write decoder, against the test KB's register tables."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from rc64 import kbdata
from rc64.analyze.finish.decode import TEXT_MAX, decode
from rc64.cpu import domain_abstract as d

TEST_KB = Path(__file__).resolve().parents[1] / "data" / "kb"


@pytest.fixture(autouse=True)
def test_kb(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("RC64_KB", str(TEST_KB))
    for f in (kbdata.table, kbdata.registers, kbdata.io_chips):
        f.cache_clear()
    yield
    for f in (kbdata.table, kbdata.registers, kbdata.io_chips):
        f.cache_clear()


def text(addr: int, value: object, rmw: bool = False) -> str:
    r = kbdata.register(addr)
    assert r is not None
    got = decode(r, value, rmw)  # type: ignore[arg-type]
    assert got is not None
    return got.text


def test_clear_all_cia2_masks() -> None:
    assert text(0xDD0D, 0x7F) == "CI2ICR = $7F: clear all masks (TA, TB, ALRM, SP, FLAG)"


def test_set_one_mask() -> None:
    assert text(0xDD0D, 0x81) == "CI2ICR = $81: set mask TA"


def test_acknowledge_every_vic_flag() -> None:
    assert text(0xD019, 0xFF) == "VICIRQ = $FF: acknowledge all (IRST, IMBC, IMMC, ILP)"


def test_force_load_and_start() -> None:
    t = text(0xDC0E, 0x11)
    assert t.startswith("CIACRA = $11: force load latch to timer (strobe), Timer A start")


def test_write_to_a_read_only_register() -> None:
    assert text(0xD41B, 0x00).endswith(": no effect (read-only)")


def test_constant_d016() -> None:
    assert text(0xD016, 0x18) == "SCROLX = $18: MCM on, 40 columns, XSCROLL 0"


def test_value_set_states_shared_fields_once() -> None:
    t = text(0xD016, d.of({0xC8, 0xD8}))
    assert t == "SCROLX in {$C8, $D8}: 40 columns, XSCROLL 0, $C8: MCM off, $D8: MCM on"


def test_known_bits_after_ora() -> None:
    t = text(0xD016, d.tnum(0x10, 0xEF))
    assert t == "SCROLX = %...1....: MCM on, CSEL, XSCROLL unknown"


def test_unknown_value_is_not_decoded() -> None:
    r = kbdata.register(0xD016)
    assert r is not None and decode(r, d.top()) is None


def test_inc_d019_acknowledges_what_it_read() -> None:
    assert text(0xD019, d.top(), rmw=True) == "VICIRQ: acknowledge the pending flags it read"


def test_sid_voice_control() -> None:
    assert text(0xD404, 0x21) == "VCREG1 = $21: sawtooth, gate on (attack)"


def test_colour_and_cap() -> None:
    assert text(0xD020, 0x00) == "EXTCOL = $00: black"
    assert all(len(text(0xDC0E, v)) <= TEXT_MAX for v in range(256))


def test_cli_decode(capsys: pytest.CaptureFixture[str]) -> None:
    from rc64 import cli

    assert cli.main(["kb", "decode", "DD0D", "7F"]) == 0
    assert capsys.readouterr().out.strip() == (
        "CI2ICR = $7F: clear all masks (TA, TB, ALRM, SP, FLAG)"
    )
    assert cli.main(["kb", "decode", "0801", "00"]) != 0
    assert "$0801 has no write mode" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("value", "says", "never"),
    [
        (0x37, ("BASIC ROM in", "KERNAL ROM in", "I/O visible"), "out"),
        (0x35, ("BASIC ROM out", "KERNAL ROM out", "I/O visible"), "ROM in"),  # BASIC goes too
        (0x34, ("BASIC ROM out", "KERNAL ROM out", "RAM at $D000"), "visible"),
        (0x33, ("BASIC ROM in", "char ROM visible"), "I/O"),
        (0x30, ("RAM at $D000",), "char ROM"),
    ],
)
def test_the_port_map_bits_are_read_together(value: int, says: tuple[str, ...], never: str) -> None:
    t = text(0x0001, value)
    assert all(x in t for x in says) and never not in t, t


def test_a_map_bit_whose_meaning_rests_on_an_unknown_bit_is_the_bit() -> None:
    t = text(0x0001, d.tnum(0x01, 0xFE))  # LORAM set, the rest unknown
    assert "BASIC" not in t and "LORAM 1" in t
    assert "BASIC ROM out" in text(0x0001, d.tnum(0x00, 0xFE))

"""The unpacker's stage rule and refusals on hand-built PRGs: each case is a way a decruncher
(or a program that is not one) can lead a naive rule to a wrong snapshot."""

from __future__ import annotations

import pytest

from rc64.load import roms, vsf
from rc64.trace import unpack as up


@pytest.fixture(autouse=True)
def _no_roms(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(roms, "search_dirs", list)  # (the same result on every machine)


def _stub(addr: int = 2061) -> bytes:
    """A PRG header and `10 SYS<addr>`; the code after it starts at $080D."""
    line = bytes([0x0A, 0x00]) + b"\x9e" + str(addr).encode() + b"\0"
    nxt = 0x0801 + 2 + len(line)
    return bytes([1, 8, nxt & 0xFF, nxt >> 8]) + line + b"\0\0"


def _prg(code: list[int], total: int = 0) -> bytes:
    b = _stub() + bytes(code)
    return b + bytes((i * 37) & 0xFF for i in range(max(0, total - len(b))))


def _fill(dst: int, pages: int, val: int) -> list[int]:
    body: list[int] = []
    for i in range(pages):
        body += [0x9D, 0x00, (dst >> 8) + i]
    return [0xA9, val, 0xA2, 0x00, *body, 0xE8, 0xD0, 256 - (len(body) + 3)]


def _copy(src: int, dst: int, pages: int) -> list[int]:
    body: list[int] = []
    for i in range(pages):
        body += [0xBD, 0x00, (src >> 8) + i, 0x9D, 0x00, (dst >> 8) + i]
    return [0xA2, 0x00, *body, 0xE8, 0xD0, 256 - (len(body) + 3)]


JMP_2000 = [0x4C, 0x00, 0x20]


def _err(prg: bytes, **kw: object) -> up.UnpackError:
    with pytest.raises(up.UnpackError) as exc:
        up.unpack(prg, max_steps=200_000, **kw)  # type: ignore[arg-type]
    return exc.value


def test_a_relocated_copy_of_the_input_is_not_the_program() -> None:
    # the stub moves 5 pages (a decruncher and its packed data) to $C000 and jumps there
    e = _err(_prg(_copy(0x0900, 0xC000, 5) + [0x4C, 0x00, 0xC0], 0x700))
    assert [s.dst for s in e.stages][:1] == [0xC000]  # a stage, but never taken as the program


def test_a_jump_into_rom_over_written_ram_is_not_a_stage() -> None:
    e = _err(_prg(_fill(0xA000, 8, 0xEA) + [0x4C, 0x74, 0xA4]))
    assert e.stages == [] and e.reason == "rom_missing"


def test_a_call_into_written_code_does_not_hide_the_program() -> None:
    code = _fill(0x2000, 8, 0xEA) + [0xA9, 0x60, 0x8D, 0x00, 0xC0, 0x20, 0x00, 0xC0] + JMP_2000
    res = up.unpack(_prg(code), max_steps=200_000)
    assert [s.dst for s in res.stages] == [0xC000, 0x2000]
    assert res.chosen.dst == 0x2000 and res.rule == "size"


def test_a_decruncher_with_its_own_stack_is_not_a_return_to_basic() -> None:
    # LDX #$FF / TXS / JSR $0816 / JMP $0813 (forever) / $0816: RTS
    e = _err(_prg([0xA2, 0xFF, 0x9A, 0x20, 0x16, 0x08, 0x4C, 0x13, 0x08, 0x60]))
    assert e.reason == "no_stage" and "busiest" in e.detail


def test_returning_to_basic_is_refused() -> None:
    e = _err(_prg([0x60]))
    assert e.reason == "no_stage" and "returned to BASIC" in e.detail


def test_the_snapshot_keeps_the_machine_basic_leaves() -> None:
    code = [0xA9, 0x7F, 0x8D, 0x0D, 0xDC] + _fill(0x2000, 8, 0xEA) + JMP_2000  # all CIA 1 IRQs off
    res = up.unpack(_prg(code), max_steps=200_000)
    seed = vsf.parse(up.snapshot(res)).seed()
    assert seed["restore"]["cia1"]["icr_mask"] == 0  # (not $7F, the byte written)
    assert seed["restore"]["cia1"]["ta_latch"] == 0x4025
    assert seed["cpu"]["p"] & 0x04 == 0  # no SEI ran: interrupts are enabled, as BASIC left them
    assert seed["restore"]["vic"][0x20:0x22] == [0x0E, 0x06]
    assert set(seed["colour"]) == {0x0E}
    ram = res.machine.mem
    assert (ram[0x0326], ram[0x0327], ram[0x0286]) == (0xCA, 0xF1, 0x0E)


def test_a_cia_port_mirror_is_a_device_read() -> None:
    e = _err(_prg([0xAD, 0x10, 0xDC] + _fill(0x2000, 8, 0xEA) + JMP_2000))
    assert e.reason == "device_read" and "$DC10" in e.detail


def test_assumed_reads_are_noted() -> None:
    code = [0xAD, 0x00, 0xDD, 0xAD, 0x12, 0xD0] + _fill(0x2000, 8, 0xEA) + JMP_2000
    res = up.unpack(_prg(code), max_steps=200_000)
    assert any("$D012" in n for n in res.notes)


def test_bytes_written_count_rewrites() -> None:
    code = _fill(0x2000, 8, 0x00) + _fill(0x2000, 8, 0xEA) + JMP_2000
    assert up.unpack(_prg(code), max_steps=200_000).chosen.written >= 2048


def test_a_jump_into_memory_nothing_loaded_is_refused() -> None:
    assert _err(_prg([0x4C, 0x00, 0x90])).reason == "unloaded"


def test_a_sys_out_of_range_is_refused() -> None:
    assert _err(_stub(99999) + b"\x60").reason == "no_sys"


def test_a_device_entry_address_in_ram_is_not_a_device_call() -> None:
    code = [0x78, 0xA9, 0x34, 0x85, 0x01] + _fill(0xFF00, 1, 0xEA) + [0x4C, 0xD5, 0xFF]
    assert _err(_prg(code)).reason != "device_read"


def test_a_load_past_the_top_of_memory_is_refused() -> None:
    assert _err(bytes([0x00, 0xFF]) + bytes(300), entry=0xFF00).reason == "no_program"


def test_calling_a_relocated_decruncher_again_and_a_second_entry_are_one_stage() -> None:
    # the stub copies a page to $0100 (an RTS at $0100, the decruncher at $0110), calls $0100
    # twice and jumps to $0110, which writes the program and jumps to it (as Exomizer's does)
    stub = _copy(0x0A00, 0x0100, 1) + [0x20, 0x00, 0x01, 0x20, 0x00, 0x01, 0x4C, 0x10, 0x01]
    head = _prg(stub)
    page = bytearray(256)
    page[0] = 0x60
    dec = _fill(0x2000, 8, 0xEA) + JMP_2000
    page[0x10 : 0x10 + len(dec)] = bytes(dec)
    prg = head + bytes(0x0A00 - (0x0801 + len(head) - 2)) + bytes(page)
    res = up.unpack(prg, max_steps=200_000)
    assert [s.dst for s in res.stages] == [0x0100, 0x2000]
    assert res.chosen.dst == 0x2000 and res.rule == "size"
    assert up.unpack(prg, exit_stage=2, packer="T", max_steps=200_000).chosen.dst == 0x2000

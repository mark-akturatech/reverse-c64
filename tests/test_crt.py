"""Cartridge inputs: the CRT container (type 0) and raw 8K/16K dumps, built in-test."""

from __future__ import annotations

import struct

import pytest

from rc64.load import crt


def _rom(size: int, base: int = 0x8000) -> bytes:
    rom = bytearray(range(256)) * (size // 256)
    if base == 0x8000:
        rom[0:4] = bytes([0x09, 0x80, 0x09, 0x80])  # cold and warm start at $8009
        rom[4:9] = crt.CBM80
    return bytes(rom)


def _crt(
    chips: list[tuple[int, bytes]], exrom: int, game: int, hw: int = 0, bank: int = 0
) -> bytes:
    head = crt.MAGIC + struct.pack(">IHHBB", 0x40, 0x0100, hw, exrom, game)
    head += bytes(6) + b"TEST".ljust(32, b"\0")
    body = b""
    for addr, rom in chips:
        body += b"CHIP" + struct.pack(">IHHHH", 16 + len(rom), 0, bank, addr, len(rom)) + rom
    return head + body


def test_8k_crt_loads_at_8000_with_its_lines() -> None:
    rom = _rom(0x2000)
    img = crt.load_crt(_crt([(0x8000, rom)], exrom=0, game=1))
    assert img.cart is not None and (img.cart["exrom"], img.cart["game"]) == (0, 1)
    assert img.load_address == 0x8000
    assert all(img.loaded(a) for a in (0x8000, 0x9FFF)) and not img.loaded(0xA000)
    assert bytes(img.read(a) for a in range(0x8000, 0xA000)) == rom


def test_16k_crt_in_one_chip_and_rebuild_round_trips() -> None:
    rom = _rom(0x4000)
    data = _crt([(0x8000, rom)], exrom=0, game=0)
    img = crt.load_crt(data)
    assert img.loaded(0xBFFF)
    mem = bytearray(0x10000)
    mem[0x8000:0xC000] = rom
    assert crt.rebuild(img.cart, data, bytes(mem)) == data  # type: ignore[arg-type]
    mem[0x8100] ^= 0xFF
    assert crt.rebuild(img.cart, data, bytes(mem)) != data  # type: ignore[arg-type]


def test_ultimax_crt_puts_romh_at_e000() -> None:
    rom = _rom(0x2000, base=0xE000)
    img = crt.load_crt(_crt([(0xE000, rom)], exrom=1, game=0))
    assert img.loaded(0xFFFF) and not img.loaded(0x8000)
    assert img.cart is not None and img.cart["game"] == 0


def test_banked_type_is_refused_by_name() -> None:
    with pytest.raises(crt.CartError, match="type 5"):
        crt.parse_crt(_crt([(0x8000, _rom(0x2000))], exrom=0, game=1, hw=5))


def test_truncated_chip_and_bad_window_are_refused() -> None:
    data = _crt([(0x8000, _rom(0x2000))], exrom=0, game=1)
    with pytest.raises(crt.CartError, match="truncated"):
        crt.parse_crt(data[:-100])
    with pytest.raises(crt.CartError, match="leaves the cartridge windows"):
        crt.parse_crt(_crt([(0x4000, _rom(0x2000, base=0x4000))], exrom=0, game=1))
    with pytest.raises(crt.CartError, match="bank 1"):
        crt.parse_crt(_crt([(0x8000, _rom(0x2000))], exrom=0, game=1, bank=1))


def test_raw_dump_lines_follow_from_size() -> None:
    for size, game in ((0x2000, 1), (0x4000, 0)):
        rom = _rom(size)
        assert crt.is_raw_dump(rom)
        img = crt.load_cartrom(rom)
        assert img.cart is not None and img.cart["game"] == game and img.cart["exrom"] == 0
    with pytest.raises(crt.CartError):
        crt.load_cartrom(bytes(0x2000))

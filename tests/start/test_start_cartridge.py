"""A cartridge that was copied to a file gives the cartridge back."""

from __future__ import annotations

from pathlib import Path

import pytest

from rc64.cli import main
from rc64.load import roms
from rc64.load.crt import CBM80, parse_crt
from rc64.start import cartridge
from rc64.start.path import Route
from rc64.start.scout import Scout
from rc64.store.workspace import Workspace

pytestmark = pytest.mark.skipif(
    not {"basic", "kernal", "chargen"} <= set(roms.locate().images), reason="needs the C64 ROMs"
)

TEXT = bytes(range(1, 27)) * 4


def cart(cold: int = 0x8009, outside: bool = False) -> bytes:
    """8K that sets the machine up, writes a text on the screen and waits for a key. `outside`:
    it takes the text from `$C100`, which only the file fills."""
    code = bytes.fromhex("78a2ff9a 2084ff 2087ff 208aff 2081ff a200")
    at = 0x8009 + len(code)
    source = 0xC100 if outside else at + 19
    code += bytes([0xBD, source & 0xFF, source >> 8, 0x9D, 0x00, 0x04, 0xA9, 0x01, 0x9D, 0x00,
                   0xD8, 0xE8, 0xE0, len(TEXT), 0xD0, 0xF0])  # fmt: skip
    here = 0x8009 + len(code)
    code += bytes([0x4C, here & 0xFF, here >> 8]) + TEXT
    body = cold.to_bytes(2, "little") + b"\x09\x80" + CBM80 + code
    return body.ljust(0x2000, b"\0")


def copied(body: bytes) -> bytes:
    """A program that puts the cartridge at `$8000`, a text at `$C100`, and enters it."""
    line = bytes.fromhex("0b08 0a00 9e 32303631 00 0000")
    code = bytes.fromhex("a200 a020 bd0009 9d0080 e8 d0f7 ee1308 ee1608 88 d0ee")
    code += bytes.fromhex("a200 bd0029 9d00c1 e8 e068 d0f5 4c0980")
    head = (line + code).ljust(0x0900 - 0x0801, b"\0")
    return b"\x01\x08" + head + body + TEXT


def route(prg: bytes) -> Route:
    r = Route(prg, "prg")
    r.follow([])
    return r


def test_the_cartridge_comes_back_with_its_cold_start() -> None:
    got = cartridge.take(route(copied(cart(0x7F00))), "My Game (1983)(Someone).prg")
    assert got is not None
    c, proof = got
    assert proof["ok"] and c.cold == (0x7F00, 0x8009) and c.size == 0x2000
    head, chips = parse_crt(c.image)
    assert head["name"] == "MY GAME" and (head["game"], head["exrom"]) == (1, 0)
    assert chips == [(0x8000, cart())]


def test_a_program_that_needs_other_memory_is_no_cartridge() -> None:
    assert cartridge.find(route(copied(cart(outside=True))), "x.prg") is None


def test_the_cartridge_becomes_the_input(tmp_path: Path) -> None:
    f = tmp_path / "game.prg"
    f.write_bytes(copied(cart()))
    assert main(["init", str(tmp_path / "ws"), str(f)]) == 0
    assert main(["start", str(tmp_path / "ws")]) == 0
    ws = Workspace(tmp_path / "ws")
    proj = ws.project()
    assert proj["format"] == "crt" and proj["provenance"]["route"] == "cartridge"
    assert (ws.dir / proj["provenance"]["original"]["path"]).read_bytes() == f.read_bytes()
    assert "copy of a 8K cartridge" in (ws.docs_dir / "start.md").read_text()
    assert main(["analyze", str(ws.root)]) == 0
    assert main(["build", str(ws.root)]) == 0
    assert main(["verify", str(ws.root)]) == 0


def machine(code: str) -> Scout:
    m = Scout(roms.locate().images)
    body = bytes.fromhex(code)
    m.ram[0x1000 : 0x1000 + len(body)] = body
    m.loaded[:] = b"\x01" * 0x10000
    m._view()
    m.pc, m.sp, m.flags["i"] = 0x1000, 0xFF, 1
    return m


def test_an_indexed_store_reads_an_interrupt_register_first() -> None:
    for code, left in (("a005 a900 9908dc 4c0710", 0), ("a900 8d0ddc 4c0510", 0x81)):
        m = machine(code)
        m.ticking = False
        m.icr[1] = 0x81
        m.go(1)
        assert m.icr[1] == left


def test_the_kernals_memory_test_uses_nothing() -> None:
    m = machine("2050fd 4c0310")
    m.mark = 1
    m.go(200)
    assert m.pc == 0x1003
    assert not any(m.need[0x2000:0x8000]) and not any(m.stamp[0x2000:0x8000])

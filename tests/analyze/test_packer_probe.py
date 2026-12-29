"""packer_probe: a packer signature at the SYS address is `derived`, the stub + short code +
high-entropy payload shape is `inferred` (with an open question naming `rc64 unpack`), and an
ordinary program gets no record."""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import DATA, needs_kickass
from programs import assemble, run
from rc64.analyze.load import packer

pytestmark = needs_kickass
TABLE = DATA / "packed" / "signatures.json"


def _image(prg: bytes) -> bytearray:
    load = prg[0] | prg[1] << 8
    data = bytearray(0x10000)
    data[load : load + len(prg) - 2] = prg[2:]
    return data


@pytest.mark.parametrize("name", ["packed_xor", "packed_reloc"])
def test_the_shape_gives_an_inferred_record(name: str) -> None:
    r = run(name)
    (rec,) = r.of("packed_input")
    assert rec.authority == "inferred"
    assert rec.data["basis"] == "shape" and rec.data["packer"] is None
    assert rec.data["entropy"] >= packer.MIN_ENTROPY
    (u,) = r.unknowns("packed")
    assert "rc64 unpack" in u.data["settle"]
    assert r.gate == "PASS"  # (an inferred record does not stop the analysis)


def test_a_signature_at_the_entry_gives_the_packer(monkeypatch: pytest.MonkeyPatch) -> None:
    prg = assemble("packed_reloc")
    monkeypatch.setenv("RC64_SIGNATURES", str(TABLE))
    table = [e for e in packer.packer_signatures(None)[0] if e["source"] == "user"]
    entry = packer.sys_entry(prg)
    assert entry is not None
    hit = packer.signature_at(table, bytes(_image(prg)), entry)
    assert hit is not None and hit["name"] == "TestReloc"
    # the same pattern elsewhere is not a match at the entry
    assert packer.signature_at(table, bytes(_image(prg)), entry + 1) is None


PLAIN = ["copy_code_c000", "calls_three", "charset_tiles", "bitmap_koala", "detectors", "dex_bpl"]


@pytest.mark.parametrize("name", PLAIN)
def test_an_unpacked_program_gets_no_record(name: str) -> None:
    assert run(name).of("packed_input") == []


def test_entropy() -> None:
    assert packer.entropy(b"") == 0.0
    assert packer.entropy(bytes(range(256)) * 4) == pytest.approx(8.0)
    assert packer.entropy(b"\0" * 100) == 0.0


def test_sys_entry() -> None:
    assert packer.sys_entry(assemble("packed_xor")) == 0x080E
    assert packer.sys_entry(bytes([0x00, 0x10, 0xEA])) is None
    # a letter after a complete number ends the argument (a cruncher's `SYS2066 V5.0`)
    line = bytes([0x0E, 0x08, 0xC4, 0x07, 0x9E]) + b"2066 V5.0" + bytes(3)
    assert packer.sys_entry(bytes([0x01, 0x08]) + line) == 2066
    var = bytes([0x0E, 0x08, 0xC4, 0x07, 0x9E]) + b"2066\xaaV" + bytes(3)  # (+ is token $AA)
    assert packer.sys_entry(bytes([0x01, 0x08]) + var) is None
    assert Path(TABLE).is_file()

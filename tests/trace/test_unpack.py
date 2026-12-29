"""rc64 unpack: stages, the size rule, the overrides and the refusals, on the packed test
programs (a keystream decruncher over a 2 KB payload, plain and relocating)."""

from __future__ import annotations

import pytest

from conftest import needs_kickass
from programs import assemble
from rc64.load import vsf
from rc64.trace import unpack as up

pytestmark = needs_kickass


def _ref() -> bytes:
    return assemble("packed_ref")[2:]


def test_one_stage_and_the_program_bytes() -> None:
    res = up.unpack(assemble("packed_xor"))
    assert [s.dst for s in res.stages] == [0x2000]
    assert res.rule == "size" and res.chosen.run == (0x2000, 0x2800)
    assert bytes(res.machine.mem[0x2000:0x2800]) == _ref()


def test_a_relocating_decruncher_is_two_stages_and_the_second_is_taken() -> None:
    res = up.unpack(assemble("packed_reloc"))
    assert [s.dst for s in res.stages] == [0x0100, 0x2000]
    assert res.chosen.number == 2 and res.rule == "size"
    assert bytes(res.machine.mem[0x2000:0x2800]) == _ref()


def test_stage_and_stop_at_override() -> None:
    prg = assemble("packed_reloc")
    one = up.unpack(prg, stage=1)
    assert one.chosen.dst == 0x0100 and one.rule == "user"
    assert up.unpack(prg, stop_at=0x2000).chosen.number == 2


def test_a_signature_names_the_exit_stage() -> None:
    res = up.unpack(assemble("packed_reloc"), exit_stage=1, packer="TestReloc")
    assert res.chosen.number == 1 and res.rule == "signature:TestReloc"
    with pytest.raises(up.UnpackError) as exc:
        up.unpack(assemble("packed_xor"), exit_stage=2, packer="TestReloc", max_steps=100_000)
    assert exc.value.reason == "exit_not_reached"


def test_an_unpacked_program_has_no_stage() -> None:
    with pytest.raises(up.UnpackError) as exc:
        up.unpack(assemble("calls_three"), max_steps=100_000)
    assert exc.value.reason == "no_stage"


def test_a_joystick_read_is_refused() -> None:
    reader = bytes([0x01, 0x08]) + _basic_sys(2061) + bytes([0xAD, 0x00, 0xDC, 0x60])
    with pytest.raises(up.UnpackError) as exc:
        up.unpack(reader, max_steps=10_000)
    assert exc.value.reason == "device_read" and exc.value.pc == 0x080D


def test_the_snapshot_records_its_origin() -> None:
    res = up.unpack(assemble("packed_xor"))
    snap = vsf.parse(up.snapshot(res))
    assert snap.cpu["pc"] == 0x2000
    assert snap.ram[0x2000:0x2800] == _ref()
    origin = snap.seed()["origin"]
    assert origin["tool"] == "rc64 unpack" and origin["rule"] == "size"
    assert origin["input_sha256"] == res.input_sha256


def _basic_sys(addr: int) -> bytes:
    """`10 SYS<addr>` at $0801; with a 4-digit address the code after it starts at $080D."""
    text = b"\x9e" + str(addr).encode()
    line = bytes([0x0A, 0x00]) + text + b"\0"
    nxt = 0x0801 + 2 + len(line)
    return bytes([nxt & 0xFF, nxt >> 8]) + line + b"\0\0"

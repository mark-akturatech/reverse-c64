"""The snapshots rc64 writes are VICE 3.10's: every module of the template
VICE itself dumped, at its length, with rc64's values in the fields `vsf.parse` reads; an
older rc64 snapshot (short modules) is completed the same way. Proved live once by an undump
of each kind (`tmp/vcap/undump.txt`); here without an emulator."""

from __future__ import annotations

import struct

import pytest

from rc64.load import vsf, vsf_template
from rc64.probe.machine import Machine, split
from snapshots import CIA1, CIA2, COLOUR, CPU, RAM, SID, VIC, old_snapshot

# module -> (version, length) as VICE 3.10 x64sc writes them (tmp/owner/probe/diag/archon_orig.vsf)
VICE_310 = {
    "MAINCPU": ((1, 4), 103),
    "C64MEM": ((0, 1), 65555),
    "CIA1": ((2, 5), 77),
    "CIA2": ((2, 5), 77),
    "SID": ((1, 5), 36),
    "VIC-II": ((1, 3), 123415),
    "GLUE": ((1, 0), 3),
    "DRIVECPU0": ((1, 3), 2152),
    "KEYBOARD": ((1, 1), 96),
}


def built() -> bytes:
    return vsf.build(RAM, CPU, (0x35, 0x2F), VIC, CIA2, CIA1, None, COLOUR, SID)


def test_every_module_vice_writes_at_its_length() -> None:
    _head, mods = split(built())
    got = {n: ((a, b), len(body)) for n, a, b, body in mods}
    assert len(mods) == 26 and [n for n, *_ in mods][:2] == ["MAINCPU", "C64MEM"]
    for name, want in VICE_310.items():
        assert got[name] == want, name
    assert built()[len(vsf.MAGIC) + 2 + 16 + len(vsf.VERSION_MAGIC) :][:8] == vsf_template.VERSION


def test_the_values_written_are_read_back() -> None:
    s = vsf.parse(built())
    assert (s.ram, s.cpu, s.port_data, s.port_dir) == (RAM, CPU, 0x35, 0x2F)
    assert (s.vic, s.cia1, s.cia2, s.sid) == (VIC, CIA1[:20], CIA2[:20], SID)
    assert s.colour == COLOUR


def test_a_chip_not_given_keeps_the_power_on_machines() -> None:
    s = vsf.parse(vsf.build(RAM, CPU))
    assert s.cia1[:4] == bytes.fromhex("7f00ff00")  # (CIA 1 as the KERNAL leaves it at READY.)
    assert len(s.sid) == 32


def test_an_older_snapshot_is_completed_and_keeps_its_own_modules() -> None:
    old = old_snapshot()
    full = vsf.complete(old)
    _h, mods = split(full)
    names = [n for n, *_ in mods]
    assert len(full) > len(old) and names[-1] == vsf.ORIGIN and "GLUE" in names
    a, b = vsf.parse(old), vsf.parse(full)
    for part in ("ram", "cpu", "port_data", "port_dir", "vic", "cia1", "cia2", "sid", "colour"):
        assert getattr(a, part) == getattr(b, part), part
    assert vsf.complete(full) == full and vsf.complete(built()) == built()


def test_a_real_snapshot_of_other_versions_is_left_alone() -> None:
    head = vsf.MAGIC + bytes([1, 1]) + b"C64".ljust(16, b"\0")
    cpu = bytes(4) + bytes([1, 2, 3, 0xF0, 0x00, 0x10, 0x20]) + bytes(20)
    old_vice = (
        head
        + vsf.module("MAINCPU", 1, 1, cpu)
        + vsf.module("C64MEM", 0, 0, bytes([0x37, 0x2F, 0, 0]) + RAM)
    )
    assert vsf.complete(old_vice) == old_vice


def test_a_probe_machine_from_an_older_snapshot_saves_a_full_one() -> None:
    m = Machine.from_snapshot(old_snapshot())
    m.ram[0x4000] = 0x99
    saved = m.to_snapshot()
    assert vsf.complete(saved) == saved and len(split(saved)[1]) == 27  # (and RC64ORIGIN)
    again = Machine.from_snapshot(saved)
    assert again.to_snapshot() == saved and again.ram[0x4000] == 0x99


def test_a_cartridge_snapshot_is_still_refused() -> None:
    with pytest.raises(vsf.SnapshotError, match="cartridge"):
        vsf.parse(vsf.build(RAM, CPU, cart=b"\x01"))


def test_released_lets_go_of_keys_and_sticks_only() -> None:
    """A probe step hands VICE the machine with nothing held: F7 left in VICE's matrix by the
    step before (keyarr[0] bit 3, rev_keyarr[3] bit 0) and a port left on the I/O simulation
    are reset; every other module is as it was."""
    snap = vsf.build(bytes(0x10000), {"pc": 0x1234})
    mods = vsf._modules(snap)[1]
    kb = bytearray(mods["KEYBOARD"][2])
    kb[0], kb[76] = 0x08, 0x01
    port = bytearray(mods["JOYPORT1"][2])
    port[0] = 37
    held = vsf.without(snap, "KEYBOARD", "JOYPORT1")
    held += vsf.module("KEYBOARD", *mods["KEYBOARD"][:2], bytes(kb))
    held += vsf.module("JOYPORT1", *mods["JOYPORT1"][:2], bytes(port))
    got = vsf._modules(vsf.released(held))[1]
    assert got == mods  # (the two reset, the rest as they were)
    assert vsf.released(snap) == snap


def test_held_puts_keys_and_port_2_into_the_matrix_modules() -> None:
    """Keys go to VICE's `keyarr` (by the `$DC00` bit driving them) and `rev_keyarr` (by the
    `$DC01` bit they pull), port 2's stick to `JOYSTICK0` (the module VICE 3.10 reads into
    port 2's lines); every other module is as it was."""
    snap = vsf.build(bytes(0x10000), {"pc": 0x1234})
    got = vsf._modules(vsf.held(snap, [(7, 4), (1, 7)], 0x18))[1]  # space, left shift
    rows = struct.unpack("<16I", got["KEYBOARD"][2][:64])
    cols = struct.unpack("<8I", got["KEYBOARD"][2][64:])
    assert rows[7] == 1 << 4 and rows[1] == 1 << 7 and sum(rows) == 0x90
    assert cols[4] == 1 << 7 and cols[7] == 1 << 1 and sum(cols) == 0x82
    assert got["JOYSTICK0"][2] == b"\x18\x00"
    mods = vsf._modules(snap)[1]
    assert {n: v for n, v in got.items() if n not in ("KEYBOARD", "JOYSTICK0")} == {
        n: v for n, v in mods.items() if n not in ("KEYBOARD", "JOYSTICK0")
    }
    assert vsf.held(vsf.held(snap, [(7, 4)], 1), [], 0) == snap  # (let go: as before)
    with pytest.raises(vsf.SnapshotError, match="no KEYBOARD module"):
        vsf.held(vsf.without(snap, "KEYBOARD"), [], 0)


def test_graft_takes_the_machine_and_keeps_the_chips() -> None:
    """A build's machine grafted into the original snapshot: its RAM, port, registers and
    colour RAM; the original's chips, clocks and pending interrupts."""
    base = vsf.build(RAM, CPU, (0x35, 0x2F), VIC, CIA2, CIA1, None, COLOUR, SID)
    ram = bytes((i * 7) & 0xFF for i in range(0x10000))
    cpu = {"a": 1, "x": 2, "y": 3, "sp": 0xF0, "pc": 0x4321, "p": 0x24}
    colour = bytes((i * 3 + 5) % 16 for i in range(1024))
    got = vsf.graft(base, ram, cpu, (0x37, 0x2F), colour)
    snap = vsf.parse(got)
    assert (snap.ram, snap.cpu, snap.port_data, snap.colour) == (ram, cpu, 0x37, colour)
    old = vsf.parse(base)
    assert (snap.vic, snap.cia1, snap.cia2, snap.sid) == (old.vic, old.cia1, old.cia2, old.sid)
    a, b = vsf._modules(got)[1], vsf._modules(base)[1]
    assert a["MAINCPU"][2][:4] == b["MAINCPU"][2][:4]  # (the original's clock)
    assert [n for n in a if a[n] != b[n]] == ["MAINCPU", "C64MEM", "VIC-II"]


def _vic_module(data: bytes) -> bytes:
    (body,) = [b for n, _a, _b, b in split(data)[1] if n == "VIC-II"]
    return body


def test_the_vic_compares_against_its_own_raster_line_and_latch() -> None:
    """VICE keeps the raster compare line and the interrupt latch beside the
    registers. The template's (line 311, raster latch set, line low) would block every raster
    interrupt of a program that enables one (`raster_irq_wait.asm`, live: `tmp/play21j/`)."""
    from programs import assembled  # noqa: PLC0415

    prg, syms = assembled("raster_irq_wait")
    ram = bytearray(0x10000)
    ram[0xC000 : 0xC000 + len(prg) - 2] = prg[2:]
    vic = bytearray(64)
    vic[0x11], vic[0x12], vic[0x1A] = 0x9B, 0x28, 0x01
    body = _vic_module(vsf.build(bytes(ram), {"pc": syms["wait"]}, (0x35, 0x2F), bytes(vic)))
    assert struct.unpack("<I", body[79:83]) == (0x128,)
    assert body[78] == 0  # nothing pending: the next compare raises it
    low = vsf.build(bytes(ram), {}, (0x35, 0x2F), bytes(vic), vic_irq=1)
    assert _vic_module(low)[78] == 0x81  # pending and enabled: VICE raises the line on loading
    (cpu,) = [b for n, _a, _b, b in split(low)[1] if n == "MAINCPU"]
    assert struct.unpack("<I", cpu[75:79]) == (1,) and cpu[83] & vsf.IK_IRQ  # and the CPU sees it
    vic[0x1A] = 0
    masked = vsf.build(bytes(ram), {}, (0x35, 0x2F), bytes(vic), vic_irq=1)
    assert _vic_module(masked)[78] == 0x01
    (cpu,) = [b for n, _a, _b, b in split(masked)[1] if n == "MAINCPU"]
    assert struct.unpack("<I", cpu[75:79]) == (0,)


def test_a_probe_machine_keeps_the_compare_line_with_its_registers() -> None:
    m = Machine.from_snapshot(built())
    m.vic[0x11], m.vic[0x12] = 0x1B, 0x40
    assert struct.unpack("<I", _vic_module(m.to_snapshot())[79:83]) == (0x40,)
    again = Machine.from_snapshot(m.to_snapshot())
    assert again.to_snapshot() == m.to_snapshot()

"""VICE snapshot (.vsf) reader for the modules the analysis needs, and the writer of the
snapshots rc64 makes (`build`, from VICE 3.10's own modules: `vsf_template.py`).

Layout (checked against a VICE 3.10 x64sc snapshot): the 19-byte magic, version major/minor,
16-byte machine name, then optionally "VICE Version\\x1a" with 8 bytes of version, then modules:
16-byte name, major, minor, 32-bit size including the 22-byte header. Field offsets per module
version are pinned below; a version newer than any pinned one is refused.
"""

from __future__ import annotations

import functools
import json
import struct
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

MAGIC = b"VICE Snapshot File\x1a"
VERSION_MAGIC = b"VICE Version\x1a"

# module -> {(major, minor): layout}
PINNED: dict[str, dict[tuple[int, int], dict[str, int]]] = {
    # MAINCPU 1.4: the interrupt controller's IRQ count (`nirq`) and pending kinds follow
    "MAINCPU": {(1, 1): {"clock": 4}, (1, 4): {"clock": 8, "nirq": 75, "pending": 83}},
    "C64MEM": {(0, 0): {"prefix": 4}, (0, 1): {"prefix": 4}},
    # CIA 2.2 and VIC-II 1.1: older VICE (checked against a real snapshot whose PC, CIA2 bank
    # bits and $D011-$D021 values are known; VIC-II 1.1 is 1.3 less 4 bytes before colour RAM)
    "CIA1": {(2, 5): {"regs": 0}, (2, 4): {"regs": 0}, (2, 2): {"regs": 0}},
    "CIA2": {(2, 5): {"regs": 0}, (2, 4): {"regs": 0}, (2, 2): {"regs": 0}},
    "SID": {(1, 5): {"regs": 4}},
    # VIC-II 1.3: the interrupt latch (`irq_status`) and the raster compare line VICE compares
    # against (`raster_irq_line`) are kept beside the registers, not derived from them
    "VIC-II": {
        (1, 3): {"regs": 1, "colour": 761, "irq_status": 78, "irq_line": 79},
        (1, 1): {"regs": 1, "colour": 757},
    },
}
REQUIRED = ("MAINCPU", "C64MEM")
ORIGIN = "RC64ORIGIN"  # the module `rc64 unpack` and `rc64 load` add: tool, route, input SHA-256
# CIA module bytes the restore needs: ports, DDRs, timers, TOD, SDR, interrupt mask, control
# registers and the two timer latches (the same offsets in every pinned layout)
CIA_RESTORE = 20
IK_IRQ = 2  # VICE's interrupt kind bit for an IRQ in MAINCPU's pending kinds


class SnapshotError(ValueError):
    pass


@dataclass
class Snapshot:
    machine: str
    modules: dict[str, tuple[int, int, bytes]] = field(default_factory=dict)
    ram: bytes = b""
    port_data: int = 0x37
    port_dir: int = 0x2F
    cpu: dict[str, int] = field(default_factory=dict)
    cia1: bytes = b""
    cia2: bytes = b""
    sid: bytes = b""
    vic: bytes = b""
    colour: bytes = b""

    @property
    def effective_port(self) -> int:
        """`(data & ddr) | (~ddr & pullups)`: input lines read high through the pull-ups."""
        return (self.port_data & self.port_dir) | (~self.port_dir & 0xFF & 0x17)

    def seed(self) -> dict[str, Any]:
        cells: dict[int, int] = {0x00: self.port_dir, 0x01: self.effective_port}
        for i, v in enumerate(self.vic[:0x2F]):
            cells[0xD000 + i] = v
        for i, v in enumerate(self.sid[:0x20]):
            cells[0xD400 + i] = v
        if self.cia1:
            cells.update(
                {
                    0xDC00: self.cia1[0],
                    0xDC01: self.cia1[1],
                    0xDC02: self.cia1[2],
                    0xDC03: self.cia1[3],
                }
            )
        if self.cia2:
            cells.update(
                {
                    0xDD00: self.cia2[0],
                    0xDD01: self.cia2[1],
                    0xDD02: self.cia2[2],
                    0xDD03: self.cia2[3],
                }
            )
        for a in list(range(0x0314, 0x031A)) + list(range(0xFFFA, 0x10000)):
            cells[a] = self.ram[a]
        pc = self.cpu.get("pc", 0)
        restore: dict[str, Any] = {
            "port": {"data": self.port_data, "dir": self.port_dir},
            "vic": list(self.vic[:0x2F]),
            "sid": list(self.sid[:0x20]),
        }
        for name, regs in (("cia1", self.cia1), ("cia2", self.cia2)):
            if len(regs) >= CIA_RESTORE:
                restore[name] = {
                    "pra": regs[0],
                    "prb": regs[1],
                    "ddra": regs[2],
                    "ddrb": regs[3],
                    "ta": regs[4] | regs[5] << 8,
                    "tb": regs[6] | regs[7] << 8,
                    "icr_mask": regs[13],
                    "cra": regs[14],
                    "crb": regs[15],
                    "ta_latch": regs[16] | regs[17] << 8,
                    "tb_latch": regs[18] | regs[19] << 8,
                }
        out: dict[str, Any] = {
            "restore": restore,
            "cpu": dict(self.cpu),
            "cells": {f"${k:04X}": v for k, v in sorted(cells.items())},
            "colour": list(self.colour[:1000]),
            "pc_in_rom": self._pc_in_rom(pc),
            "machine": self.machine,
        }
        if ORIGIN in self.modules:  # made by `rc64 unpack`, not saved by an emulator
            try:
                out["origin"] = json.loads(self.modules[ORIGIN][2])
            except ValueError:
                out["origin"] = {"tool": "unknown", "error": "the origin module is not JSON"}
        return out

    def _pc_in_rom(self, pc: int) -> bool:
        port = self.effective_port & 7
        if pc >= 0xE000 and port & 2:
            return True
        return 0xA000 <= pc < 0xC000 and (port & 3) == 3


def _modules(data: bytes) -> tuple[str, dict[str, tuple[int, int, bytes]]]:
    if not data.startswith(MAGIC):
        raise SnapshotError("not a VICE snapshot")
    off = len(MAGIC) + 2
    machine = data[off : off + 16].rstrip(b"\0").decode("ascii", "replace")
    off += 16
    if data[off : off + len(VERSION_MAGIC)] == VERSION_MAGIC:
        off += len(VERSION_MAGIC) + 8
    mods: dict[str, tuple[int, int, bytes]] = {}
    while off + 22 <= len(data):
        name = data[off : off + 16].rstrip(b"\0").decode("ascii", "replace")
        major, minor = data[off + 16], data[off + 17]
        (size,) = struct.unpack("<I", data[off + 18 : off + 22])
        if size < 22 or off + size > len(data):
            raise SnapshotError(f"module {name} has a bad size {size}")
        mods[name] = (major, minor, data[off + 22 : off + size])
        off += size
    return machine, mods


def _layout(
    name: str, mods: dict[str, tuple[int, int, bytes]]
) -> tuple[dict[str, int], bytes] | None:
    if name not in mods:
        if name in REQUIRED:
            raise SnapshotError(f"snapshot has no {name} module")
        return None
    major, minor, body = mods[name]
    versions = PINNED[name]
    if (major, minor) not in versions:
        newest = max(versions)
        raise SnapshotError(
            f"{name} module version {major}.{minor} is not supported "
            f"(newest pinned {newest[0]}.{newest[1]})"
        )
    return versions[(major, minor)], body


def has_cart(mods: dict[str, tuple[int, int, bytes]]) -> bool:
    got = mods.get("C64CART")
    return got is not None and got[2][:1] not in (b"", b"\x00")


def parse(data: bytes, cart: bool = False) -> Snapshot:
    """`cart`: the reader takes a snapshot with a cartridge attached (a probe, which gives it
    back to VICE whole); nothing else knows what such a cartridge shows the CPU."""
    machine, mods = _modules(data)
    if not machine.startswith("C64"):
        raise SnapshotError(f"snapshot is for {machine}, not a C64")
    snap = Snapshot(machine, mods)
    if not cart and has_cart(mods):
        raise SnapshotError(
            "the snapshot has a cartridge attached: snapshots with cartridges are not supported"
        )
    lay = _layout("C64MEM", mods)
    assert lay is not None
    m, body = lay
    p = m["prefix"]
    snap.port_data, snap.port_dir = body[0], body[1]
    snap.ram = body[p : p + 0x10000]
    if len(snap.ram) != 0x10000:
        raise SnapshotError("C64MEM module is too short for 64 KB of RAM")
    lay = _layout("MAINCPU", mods)
    assert lay is not None
    m, body = lay
    c = m["clock"]
    a, x, y, sp, pclo, pchi, p_ = body[c : c + 7]
    snap.cpu = {"a": a, "x": x, "y": y, "sp": sp, "pc": pclo | pchi << 8, "p": p_}
    for name, attr in (("CIA1", "cia1"), ("CIA2", "cia2")):
        got = _layout(name, mods)
        if got:
            setattr(snap, attr, got[1][got[0]["regs"] : got[0]["regs"] + CIA_RESTORE])
    got = _layout("SID", mods)
    if got:
        snap.sid = got[1][got[0]["regs"] : got[0]["regs"] + 32]
    got = _layout("VIC-II", mods)
    if got:
        snap.vic = got[1][got[0]["regs"] : got[0]["regs"] + 64]
        snap.colour = bytes(v & 0x0F for v in got[1][got[0]["colour"] : got[0]["colour"] + 1024])
    return snap


def without(data: bytes, *names: str) -> bytes:
    """The snapshot with the modules `names` left out (VICE gets no module it does not know:
    rc64's own `RC64ORIGIN` and `RC64TIMED`)."""
    _machine, _mods = _modules(data)  # (checks the header and every module's size)
    off = _first_module(data)
    out = bytearray(data[:off])
    while off + 22 <= len(data):
        name = data[off : off + 16].rstrip(b"\0").decode("ascii", "replace")
        (size,) = struct.unpack("<I", data[off + 18 : off + 22])
        if name not in names:
            out += data[off : off + size]
        off += size
    return bytes(out)


INPUT_MODULES = ("KEYBOARD", "JOYPORT0", "JOYSTICK0", "JOYPORT1", "JOYSTICK1")


def released(data: bytes) -> bytes:
    """The snapshot with nothing held: VICE's keyboard matrix and control ports as the
    template's power-on machine has them, where both modules are of the template's version. A
    key or stick held when a probe step saved the machine is not held in the next step: a step's
    input is its own, as on the timed machine (VICE keeps the matrix in `KEYBOARD`, and no key
    release would come for it)."""
    idle = {n: (a, b, body) for n, a, b, body in _template_modules() if n in INPUT_MODULES}
    return _replace(data, idle)


KEYBOARD_ROWS, KEYBOARD_COLS = 16, 8  # VICE's `keyarr` and `rev_keyarr`, 32-bit words each
HELD_STICK = "JOYSTICK0"  # VICE 3.10 reads this module into control port 2's lines


def held(data: bytes, keys: Iterable[tuple[int, int]], joy2: int) -> bytes:
    """The snapshot (VICE 3.10's own, a dump) with exactly `keys` held in VICE's keyboard
        matrix (`(column, row)`: the `$DC00` bit that drives it and the `$DC01` bit it pulls low,
        `inputs.KEYS`) and the stick `joy2` (`inputs.DIRECTIONS` bits) held on control port 2.
    VICE 3.10 writes control port 1's stick as `JOYSTICK0` but reads that
        module into port 2's lines, and no module reaches port 1's: port 1 stays on the joyport
        command. Refused when the modules are not the template's versions."""
    rows, cols = [0] * KEYBOARD_ROWS, [0] * KEYBOARD_COLS
    for col, row in keys:
        rows[col] |= 1 << row
        cols[row] |= 1 << col
    tpl = {n: (a, b) for n, a, b, _x in _template_modules()}
    _machine, mods = _modules(data)
    for name in ("KEYBOARD", HELD_STICK):
        if name not in mods or mods[name][:2] != tpl[name]:
            raise SnapshotError(f"the machine VICE saved has no {name} module of version "
                                f"{tpl[name][0]}.{tpl[name][1]}")  # fmt: skip
    matrix = struct.pack(f"<{KEYBOARD_ROWS}I", *rows) + struct.pack(f"<{KEYBOARD_COLS}I", *cols)
    return _replace(
        data,
        {
            "KEYBOARD": (*tpl["KEYBOARD"], matrix),
            HELD_STICK: (*tpl[HELD_STICK], struct.pack("<H", joy2 & 0x1F)),
        },
    )


def unchanged(data: bytes) -> bytes:
    """The snapshot whose origin no longer says that an earlier stage changed something."""
    _machine, mods = _modules(data)
    if ORIGIN not in mods:
        return data
    major, minor, body = mods[ORIGIN]
    origin = {k: v for k, v in json.loads(body).items() if k != "changes"}
    return _replace(data, {ORIGIN: (major, minor, json.dumps(origin).encode())})


def _replace(data: bytes, bodies: dict[str, tuple[int, int, bytes]]) -> bytes:
    """`data` with the modules named in `bodies` replaced where they are of the same version."""
    _machine, _mods = _modules(data)  # (checks the header and every module's size)
    off = _first_module(data)
    out = bytearray(data[:off])
    while off + 22 <= len(data):
        name = data[off : off + 16].rstrip(b"\0").decode("ascii", "replace")
        (size,) = struct.unpack("<I", data[off + 18 : off + 22])
        got = bodies.get(name)
        if got is not None and (data[off + 16], data[off + 17]) == got[:2]:
            out += module(name, *got)
        else:
            out += data[off : off + size]
        off += size
    return bytes(out)


def module(name: str, major: int, minor: int, body: bytes) -> bytes:
    """One snapshot module: its name, version, length and body."""
    return (
        name.encode().ljust(16, b"\0")
        + bytes([major, minor])
        + struct.pack("<I", 22 + len(body))
        + body
    )


@functools.cache
def _template_modules() -> tuple[tuple[str, int, int, bytes], ...]:
    """The template's modules (`vsf_template.py`), each body laid out at its full length."""
    from rc64.load import vsf_template  # noqa: PLC0415

    out: list[tuple[str, int, int, bytearray]] = []
    at = 0
    for line in vsf_template.MODULES.strip().splitlines():
        head, _, rest = line.partition(" ")
        if line.startswith("+"):
            more = bytes.fromhex(line[1:])
            out[-1][3][at : at + len(more)] = more
            at += len(more)
        elif head.isdigit():
            run = bytes.fromhex(rest)
            at = int(head)
            out[-1][3][at : at + len(run)] = run
            at += len(run)
        else:
            version, size = rest.split()
            major, minor = (int(v) for v in version.split("."))
            out.append((head, major, minor, bytearray(int(size))))
    return tuple((n, a, b, bytes(body)) for n, a, b, body in out)


def _template() -> list[tuple[str, int, int, bytearray]]:
    return [(n, a, b, bytearray(body)) for n, a, b, body in _template_modules()]


def build(
    ram: bytes,
    cpu: dict[str, int],
    port: tuple[int, int] = (0x37, 0x2F),
    vic: bytes = bytes(64),
    cia2: bytes = b"\x97\x00\x3f\x00" + bytes(20),
    cia1: bytes | None = None,
    cart: bytes | None = None,
    colour: bytes = bytes(1024),
    sid: bytes | None = None,
    vic_irq: int = 0,
) -> bytes:
    """A snapshot VICE 3.10 loads: every module of the template
    (`vsf_template.py`, VICE's own power-on machine at `READY.`) at its full length, with the
    fields `parse` reads written in. A CIA1 or SID not given keeps the template's; only the
    first `CIA_RESTORE` bytes of a CIA are written (the rest is the chip's internal state).
    The VIC-II's raster compare line follows `vic`'s `$D011`/`$D012` and its interrupt latch
    is `vic_irq` (the sources pending, bits 0-3), not the template's (`vic_interrupt`)."""
    from rc64.load import vsf_template  # noqa: PLC0415

    head = MAGIC + bytes([2, 0]) + b"C64SC".ljust(16, b"\0") + VERSION_MAGIC + vsf_template.VERSION
    out = bytearray(head)
    line_low = bool(vic_irq & 0x0F & vic.ljust(64, b"\0")[0x1A])
    for name, major, minor, b in _template():
        lay = PINNED.get(name, {}).get((major, minor), {})
        if name == "MAINCPU":
            c = lay["clock"]
            pc = cpu.get("pc", 0)
            axys = (cpu.get("a", 0), cpu.get("x", 0), cpu.get("y", 0), cpu.get("sp", 0xF6))
            b[c : c + 7] = bytes([*axys, pc & 0xFF, pc >> 8 & 0xFF, cpu.get("p", 0x20)])
            if line_low:  # the VIC holds the IRQ line low: one source, an IRQ pending
                n, k = lay["nirq"], lay["pending"]
                b[n : n + 4] = struct.pack("<I", 1)
                b[k] |= IK_IRQ
        elif name == "C64MEM":
            p = lay["prefix"]
            b[0], b[1] = port
            b[p : p + 0x10000] = ram[:0x10000].ljust(0x10000, b"\0")
        elif name in ("CIA1", "CIA2"):
            regs = cia1 if name == "CIA1" else cia2
            if regs is not None:
                r, n = lay["regs"], min(len(regs), CIA_RESTORE)
                b[r : r + n] = regs[:n]
        elif name == "SID" and sid:
            r = lay["regs"]
            b[r : r + 32] = sid.ljust(32, b"\0")[:32]
        elif name == "VIC-II":
            r, c = lay["regs"], lay["colour"]
            b[r : r + 64] = vic.ljust(64, b"\0")[:64]
            for i, v in enumerate(colour.ljust(1024, b"\0")[:1024]):
                b[c + i] = (b[c + i] & 0xF0) | (v & 0x0F)
            vic_interrupt(b, lay, vic_irq)
        elif name == "C64CART" and cart is not None:
            b = bytearray(cart)
        out += module(name, major, minor, bytes(b))
    return bytes(out)


def complete(data: bytes) -> bytes:
    """`data` as VICE 3.10 loads it. A snapshot rc64 wrote before `build` took the template
    has modules of the template's versions but shorter (MAINCPU 19 bytes, not 103) and lacks
    most of the others: it is built again from what `parse` reads, keeping the modules the
    template does not name (rc64's own). Any other snapshot (VICE's, `build`'s, an older
    VICE's with other module versions) is returned unchanged."""
    _machine, mods = _modules(data)
    tpl = _template()
    short = [
        n
        for n, a, b, body in tpl
        if n in mods and mods[n][:2] == (a, b) and len(mods[n][2]) < len(body)
    ]
    if not short:
        return data
    snap = parse(data)
    names = {n for n, _a, _b, _x in tpl}
    cart = mods.get("C64CART")
    out = build(
        snap.ram,
        snap.cpu,
        (snap.port_data, snap.port_dir),
        snap.vic,
        snap.cia2 if snap.cia2 else b"\x97\x00\x3f\x00" + bytes(20),
        snap.cia1 or None,
        cart[2] if cart is not None else None,
        snap.colour,
        snap.sid or None,
    )
    return out + b"".join(module(n, a, b, x) for n, (a, b, x) in mods.items() if n not in names)


def graft(
    base: bytes, ram: bytes, cpu: dict[str, int], port: tuple[int, int], colour: bytes
) -> bytes:
    """`base` (a snapshot of pinned module versions) with another machine's RAM, `$00`/`$01`
    latch and direction (`port`: data, dir), CPU registers and colour RAM written in; every
    other field (the chips' internal state, the clocks, pending interrupts) stays `base`'s.
    The VICE comparison starts a build's run from the original's phase this way."""
    _machine, mods = _modules(base)
    out = bytearray(base[: _first_module(base)])
    for name, (major, minor, body) in mods.items():
        b = bytearray(body)
        lay = PINNED.get(name, {}).get((major, minor))
        if name in ("MAINCPU", "C64MEM", "VIC-II") and lay is None:
            raise SnapshotError(f"{name} module version {major}.{minor} is not supported")
        if name == "MAINCPU" and lay is not None:
            c, pc = lay["clock"], cpu["pc"]
            axys = (cpu["a"], cpu["x"], cpu["y"], cpu["sp"])
            b[c : c + 7] = bytes([*axys, pc & 0xFF, pc >> 8 & 0xFF, cpu["p"]])
        elif name == "C64MEM" and lay is not None:
            b[0], b[1] = port
            b[lay["prefix"] : lay["prefix"] + 0x10000] = ram[:0x10000]
        elif name == "VIC-II" and lay is not None:
            c = lay["colour"]
            for i, v in enumerate(colour[:1024]):
                b[c + i] = (b[c + i] & 0xF0) | (v & 0x0F)
        out += module(name, major, minor, bytes(b))
    return bytes(out)


def vic_interrupt(body: bytearray, lay: dict[str, int], pending: int | None) -> None:
    """The VIC-II module `body` (laid out as `lay`) with its raster compare line taken from its
    own `$D011`/`$D012` and, when `pending` is given, its interrupt latch set to `pending`'s
    bits 0-3, with bit 7 (the IRQ line VICE raises on loading) where an enabled source is
    pending. VICE compares the raster against the line it keeps, not the registers, and raises
    a raster interrupt only when the latch's bit 0 is clear: a module that keeps another
    machine's latch and line takes no raster interrupt at all."""
    if "irq_line" not in lay:
        return
    r = lay["regs"]
    line = body[r + 0x12] | (body[r + 0x11] & 0x80) << 1
    body[lay["irq_line"] : lay["irq_line"] + 4] = struct.pack("<I", line)
    if pending is not None:
        status = pending & 0x0F
        body[lay["irq_status"]] = status | (0x80 if status & body[r + 0x1A] & 0x0F else 0)


def _first_module(data: bytes) -> int:
    off = len(MAGIC) + 2 + 16
    if data[off : off + len(VERSION_MAGIC)] == VERSION_MAGIC:
        off += len(VERSION_MAGIC) + 8
    return off

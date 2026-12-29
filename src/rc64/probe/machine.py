"""A probe's machine: the parts of a VICE snapshot rc64 models, and the snapshot they are saved in.

RAM, the CPU registers, the processor port, the VIC-II, SID and CIA registers and colour RAM are
held here. A machine read from a real snapshot keeps that snapshot as its template: saving
writes the modelled parts back into the template's own modules and keeps every other module and
byte as the emulator wrote it; a snapshot rc64 wrote before `vsf.build` took VICE's
modules is completed first (`vsf.complete`). A machine with no template is written by
`vsf.build`. Reading a saved machine and saving it again gives the same bytes.

`timed` is the body of rc64's own module `RC64TIMED`: what the timed machine needs to resume
exactly and a snapshot has no field for (its clock, a pending interrupt, the chips' interrupt
latches; `rc64.probe.sim_machine`). VICE does not read it.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

from rc64.load import vsf

FLAG_BITS = {"n": 7, "v": 6, "d": 3, "i": 2, "z": 1, "c": 0}
REGS = ("a", "x", "y", "sp", "pc", "p")
# I/O space: (first address, size, machine attribute); the CIA spans are the module's bytes
IO_PARTS = (
    (0xD000, 0x40, "vic"),
    (0xD400, 0x20, "sid"),
    (0xDC00, vsf.CIA_RESTORE, "cia1"),
    (0xDD00, vsf.CIA_RESTORE, "cia2"),
)
COLOUR = (0xD800, 0x400)
LATCH = 12  # a CIA module's timer latches: 12 bytes after its timer registers
TIMED = "RC64TIMED"
CART, CART_ROM = "C64CART", "CARTGENERIC"  # VICE's modules of an attached cartridge
# a plain cartridge's type in the first (VICE counts them below zero) -> (the GAME and EXROM
# lines, where its two 8 KB ROM halves stand)
CART_TYPES: dict[int, tuple[tuple[int, int], tuple[int, int | None]]] = {
    -2: ((0, 0), (0x8000, 0xA000)),
    -3: ((1, 0), (0x8000, None)),
    -6: ((0, 1), (0x8000, 0xE000)),
}
_HEADER = len(vsf.MAGIC) + 2 + 16


class MachineError(ValueError):
    pass


@dataclass
class Machine:
    ram: bytearray = field(default_factory=lambda: bytearray(0x10000))
    cpu: dict[str, int] = field(default_factory=lambda: {r: 0 for r in REGS})
    port_data: int = 0x37
    port_dir: int = 0x2F
    vic: bytearray = field(default_factory=lambda: bytearray(0x40))
    sid: bytearray = field(default_factory=lambda: bytearray(0x20))
    cia1: bytearray = field(default_factory=lambda: bytearray(vsf.CIA_RESTORE))
    cia2: bytearray = field(default_factory=lambda: bytearray(vsf.CIA_RESTORE))
    colour: bytearray = field(default_factory=lambda: bytearray(0x400))
    template: bytes | None = None  # the snapshot this machine was read from
    timed: bytes | None = None  # the `RC64TIMED` module's body

    # ---- the address spaces ------------------------------------------------------------------

    def io_get(self, addr: int) -> int:
        part, i = io_part(addr)
        return int(getattr(self, part)[i])

    def io_set(self, addr: int, value: int) -> None:
        part, i = io_part(addr)
        getattr(self, part)[i] = value & 0xFF
        if part in ("cia1", "cia2") and 4 <= i < 8:
            getattr(self, part)[i + LATCH] = value & 0xFF  # (a timer write sets its latch)

    def timers_latched(self) -> None:
        """Each CIA's timer latches set to its timer registers: rc64's timed machine takes a
        timer register to hold its latch, and VICE runs a timer from the latch it is given (a
        latch of 0 would interrupt at every cycle)."""
        for regs in (self.cia1, self.cia2):
            regs[4 + LATCH : 8 + LATCH] = regs[4:8]

    def flag(self, name: str) -> int:
        return self.cpu["p"] >> FLAG_BITS[name] & 1

    def set_flag(self, name: str, value: int) -> None:
        bit = 1 << FLAG_BITS[name]
        self.cpu["p"] = (self.cpu["p"] | bit) if value & 1 else (self.cpu["p"] & ~bit & 0xFF)

    def copy(self) -> Machine:
        return Machine(
            bytearray(self.ram),
            dict(self.cpu),
            self.port_data,
            self.port_dir,
            bytearray(self.vic),
            bytearray(self.sid),
            bytearray(self.cia1),
            bytearray(self.cia2),
            bytearray(self.colour),
            self.template,
            self.timed,
        )

    # ---- the cartridge ------------------------------------------------------------------------

    def cart(self) -> tuple[tuple[int, int], tuple[int, int | None]] | None:
        """The lines and ROM places of the plain cartridge attached, None without one."""
        if self.template is None:
            return None
        mods = {name: body for name, _a, _b, body in split(self.template)[1]}
        if CART_ROM not in mods or len(mods.get(CART, b"")) < 5:
            return None
        return CART_TYPES.get(struct.unpack("<i", mods[CART][1:5])[0])

    def cart_set(self, addr: int, value: int) -> bool:
        """Change a byte of the cartridge's ROM; False when `addr` is none of its."""
        got = self.cart()
        half = next((n for n, at in enumerate(got[1] if got else ())
                     if at is not None and at <= addr < at + 0x2000), None)  # fmt: skip
        if got is None or half is None:
            return False
        assert self.template is not None
        head, mods = split(self.template)
        out = bytearray(head)
        for name, major, minor, body in mods:
            if name == CART_ROM:
                b = bytearray(body)
                b[half * 0x2000 + (addr & 0x1FFF)] = value & 0xFF
                body = bytes(b)
            out += vsf.module(name, major, minor, body)
        self.template = bytes(out)
        return True

    # ---- snapshots ---------------------------------------------------------------------------

    @staticmethod
    def from_snapshot(data: bytes) -> Machine:
        try:
            snap = vsf.parse(data, cart=True)
        except vsf.SnapshotError as exc:
            raise MachineError(str(exc)) from exc
        m = Machine(template=vsf.complete(bytes(data)))  # (an older rc64 snapshot: completed)
        m.ram[:] = snap.ram
        m.cpu = {r: int(snap.cpu.get(r, 0)) for r in REGS}
        m.port_data, m.port_dir = snap.port_data, snap.port_dir
        for part, size in (("vic", 0x40), ("sid", 0x20), ("cia1", 20), ("cia2", 20)):
            got = getattr(snap, part)[:size]
            getattr(m, part)[: len(got)] = got
        m.colour[: len(snap.colour)] = snap.colour[:0x400]
        got = snap.modules.get(TIMED)
        if got is not None:
            m.timed = bytes(got[2])
        return m

    def to_snapshot(self) -> bytes:
        own = vsf.module(TIMED, 1, 0, self.timed) if self.timed is not None else b""
        if self.template is None:
            return (
                vsf.build(
                    bytes(self.ram),
                    self.cpu,
                    port=(self.port_data, self.port_dir),
                    vic=bytes(self.vic),
                    cia1=bytes(self.cia1),
                    cia2=bytes(self.cia2),
                    colour=bytes(self.colour),
                    sid=bytes(self.sid),
                )
                + own
            )
        head, mods = split(self.template)
        seen = {name for name, _major, _minor, _body in mods}
        out = bytearray(head)
        for name, major, minor, body in mods:
            if name == TIMED:
                out += own
            else:
                out += vsf.module(name, major, minor, self._patch(name, major, minor, body))
        # modules the template lacks, in the layout of `vsf.build`
        if "CIA1" not in seen:
            out += vsf.module("CIA1", 2, 5, bytes(self.cia1))
        if "CIA2" not in seen:
            out += vsf.module("CIA2", 2, 5, bytes(self.cia2))
        if "SID" not in seen:
            out += vsf.module("SID", 1, 5, bytes(4) + bytes(self.sid) + bytes(16))
        if "VIC-II" not in seen:
            out += vsf.module("VIC-II", 1, 3, _vic_body(bytes(self.vic), bytes(self.colour)))
        if TIMED not in seen:
            out += own
        return bytes(out)

    def _patch(self, name: str, major: int, minor: int, body: bytes) -> bytes:
        lay = vsf.PINNED.get(name, {}).get((major, minor))
        if lay is None:
            return body
        b = bytearray(body)
        if name == "MAINCPU":
            c = lay["clock"]
            cpu = self.cpu
            b[c : c + 7] = bytes(
                [
                    cpu["a"],
                    cpu["x"],
                    cpu["y"],
                    cpu["sp"],
                    cpu["pc"] & 0xFF,
                    cpu["pc"] >> 8,
                    cpu["p"],
                ]
            )
        elif name == "C64MEM":
            b[0], b[1] = self.port_data, self.port_dir
            b[lay["prefix"] : lay["prefix"] + 0x10000] = self.ram
        elif name in ("CIA1", "CIA2"):
            r = lay["regs"]
            b[r : r + vsf.CIA_RESTORE] = getattr(self, name.lower())
        elif name == "SID":
            r = lay["regs"]
            b[r : r + 0x20] = self.sid
        elif name == "VIC-II":
            r, c = lay["regs"], lay["colour"]
            b[r : r + 0x40] = self.vic
            for i, v in enumerate(self.colour):
                b[c + i] = (b[c + i] & 0xF0) | (v & 0x0F)
            vsf.vic_interrupt(b, lay, None)  # (the compare line follows $D011/$D012)
        return bytes(b)


def _vic_body(vic: bytes, colour: bytes) -> bytes:
    b = bytearray(b"\x01" + vic + bytes(761 - 65) + colour.ljust(1024, b"\0")[:1024])
    vsf.vic_interrupt(b, vsf.PINNED["VIC-II"][(1, 3)], 0)
    return bytes(b)


def split(data: bytes) -> tuple[bytes, list[tuple[str, int, int, bytes]]]:
    """A snapshot's header and its modules in file order: (name, major, minor, body)."""
    if not data.startswith(vsf.MAGIC):
        raise MachineError("not a VICE snapshot")
    off = _HEADER
    if data[off : off + len(vsf.VERSION_MAGIC)] == vsf.VERSION_MAGIC:
        off += len(vsf.VERSION_MAGIC) + 8
    head = data[:off]
    mods: list[tuple[str, int, int, bytes]] = []
    while off + 22 <= len(data):
        name = data[off : off + 16].rstrip(b"\0").decode("ascii", "replace")
        (size,) = struct.unpack("<I", data[off + 18 : off + 22])
        if size < 22 or off + size > len(data):
            raise MachineError(f"module {name} has a bad size {size}")
        mods.append((name, data[off + 16], data[off + 17], data[off + 22 : off + size]))
        off += size
    return head, mods


def io_part(addr: int) -> tuple[str, int]:
    """The machine part and index of a kept I/O register."""
    for base, size, part in IO_PARTS:
        if base <= addr < base + size:
            return part, addr - base
    raise MachineError(
        f"${addr:04X} is not an I/O register a probe keeps (VIC $D000-$D03F, SID $D400-$D41F, "
        "CIA 1 $DC00-$DC13, CIA 2 $DD00-$DD13)"
    )


def is_io(addr: int) -> bool:
    return any(base <= addr < base + size for base, size, _part in IO_PARTS)

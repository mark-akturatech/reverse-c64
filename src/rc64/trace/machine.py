"""The sandbox machine: the concrete 6510 core with C64 banking, ROM images and an I/O register
file. No timers, no video, no interrupts.

ROM and I/O are mapped from `$00/$01` and the cartridge lines through the KB PLA table
(`banking.layer`). A write under ROM lands in the RAM beneath. I/O is a register file seeded from
the seed state; a read returns what was written where the KB read model says the register reads
back, and a declared default for every other bit (`$00`, or `$FF` for the keyboard and joystick
ports). Such a read is marked assumed.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from rc64 import kbdata
from rc64.analyze.data.memory_roles import fold_io
from rc64.analyze.state import banking
from rc64.cpu.core import Core
from rc64.cpu.decode import Instruction, decode
from rc64.load import roms
from rc64.load.image import Image

# the bits of these read as 1 with nothing connected (keyboard matrix, joysticks, cassette)
PULLED_HIGH = {0xDC00, 0xDC01}


class Stop(Exception):
    """The run cannot go on: `reason` is the exit reason, `pc` where."""

    def __init__(self, reason: str, pc: int, detail: str = "") -> None:
        super().__init__(reason)
        self.reason, self.pc, self.detail = reason, pc, detail


@dataclass
class Log:
    reads: dict[int, bool] = field(default_factory=dict)  # address -> assumed
    writes: dict[int, tuple[int, int, set[int]]] = field(default_factory=dict)  # before/after
    written: set[int] = field(default_factory=set)


class Machine(Core):
    def __init__(self, img: Image, seed: dict[int, int], game: int = 1, exrom: int = 1) -> None:
        ram = bytearray(0x10000)
        self.cart: dict[int, int] = {}
        self.loaded: set[int] = set()
        cart_spans = [(c["addr"], c["addr"] + c["size"]) for c in (img.cart or {}).get("chips", [])]
        for a in range(0x10000):
            if img.loaded(a):
                self.loaded.add(a)
            if any(s <= a < e for s, e in cart_spans):
                self.cart[a] = img.read(a)
            else:
                ram[a] = img.read(a)
        super().__init__(ram)
        self.game, self.exrom = game, exrom
        self.io = bytearray(0x1000)
        for a, v in seed.items():
            if 0xD000 <= a < 0xE000:
                self.io[a - 0xD000] = v & 0xFF
            elif a not in self.cart:
                self.mem[a] = v & 0xFF
        self.roms = roms.locate().images
        self.log = Log()
        self.site = 0  # the instruction running (for write sites)
        self.quiet = False  # an opcode fetch is not a data read

    # ---- banking ----------------------------------------------------------------------------

    def port(self) -> int:
        return (self.mem[1] | ~self.mem[0]) & 0xFF

    def layer(self, addr: int, access: str = "read") -> str:
        return banking.layer(self.port(), addr, access, self.game, self.exrom)

    def _rom(self, kind: str, addr: int) -> int:
        data = self.roms.get(kind)
        if data is None:
            raise Stop("rom_missing", addr, f"no {kind} ROM image")
        return data[addr - roms.BASE[kind]]

    def peek(self, addr: int) -> tuple[int, bool]:
        """(value, assumed) of a read, with no side effect on the log."""
        addr &= 0xFFFF
        lay = self.layer(addr)
        if lay == "ram":
            return self.mem[addr], False
        if lay in ("kernal", "basic"):
            return self._rom(lay, addr), False
        if lay == "charrom":
            return self._rom("chargen", addr), False
        if lay in ("roml", "romh"):
            if addr not in self.cart:
                return 0xFF, True
            return self.cart[addr], False
        if lay == "io":
            return self._io_read(addr)
        return 0xFF, True  # open bus

    def _io_read(self, addr: int) -> tuple[int, bool]:
        base, chip = fold_io(addr)
        held = self.io[base - 0xD000]
        if chip == "colour":
            return held & 0x0F, False
        rb = kbdata.readback(base)
        if rb is None:
            return (0xFF if chip is None else 0x00), True
        fill = 0xFF if base in PULLED_HIGH else 0x00
        known = rb.written | rb.fixed1 | rb.fixed0
        value = (held & rb.written) | rb.fixed1 | (fill & ~known & 0xFF)
        return value & 0xFF, bool(0xFF & ~known)

    def read(self, addr: int) -> int:
        addr &= 0xFFFF
        v, assumed = self.peek(addr)
        if not self.quiet:
            self.log.reads[addr] = self.log.reads.get(addr, False) or assumed
        return v

    def write(self, addr: int, value: int) -> None:
        addr, value = addr & 0xFFFF, value & 0xFF
        if self.layer(addr, "write") == "io":
            base, _chip = fold_io(addr)
            before, key = self.io[base - 0xD000], base
            self.io[base - 0xD000] = value
        else:
            before, key = self.mem[addr], addr
            self.mem[addr] = value
        first = self.log.writes.get(key)
        sites = first[2] if first else set()
        sites.add(self.site)
        self.log.writes[key] = (first[0] if first else before, value, sites)
        self.log.written.add(key)

    def cell(self, addr: int) -> int:
        """The byte held at `addr`: the register file for I/O (mirrors folded), else RAM."""
        if 0xD000 <= addr < 0xE000:
            return self.io[fold_io(addr)[0] - 0xD000]
        return self.mem[addr & 0xFFFF]

    def poke(self, addr: int, value: int) -> None:
        if 0xD000 <= addr < 0xE000:
            self.io[fold_io(addr)[0] - 0xD000] = value & 0xFF
        else:
            self.mem[addr & 0xFFFF] = value & 0xFF

    def fetch(self) -> Instruction:
        self.quiet = True
        try:
            return decode(lambda a: self.peek(a)[0], self.pc)
        finally:
            self.quiet = False

    def executable(self, addr: int) -> bool:
        """A byte the run can execute: loaded, written by the run, or ROM."""
        lay = self.layer(addr)
        if addr < 2:
            return False  # the processor port, whatever was stored there
        if lay == "ram":
            return addr in self.loaded or addr in self.log.written
        return lay in ("kernal", "basic", "roml", "romh") and (
            lay in ("kernal", "basic") or addr in self.cart
        )

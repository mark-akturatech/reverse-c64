"""The concrete 6510 core: 64 KB of RAM, registers, single step and run-until.

Used by the sandbox (`rc64 run`, later), as the coverage fallback, and as the reference the
abstract interpreter is tested against. It runs the shared semantics in the concrete domain.
"""

from __future__ import annotations

from collections.abc import Callable

from rc64.cpu import alu, semantics
from rc64.cpu.decode import Instruction, decode
from rc64.cpu.domain_concrete import CONCRETE, ConcreteDomain

Hook = Callable[[int, int], None]


class Core:
    dom: ConcreteDomain

    def __init__(self, memory: bytes | bytearray | None = None) -> None:
        self.dom = CONCRETE
        self.mem = bytearray(memory) if memory is not None else bytearray(0x10000)
        if len(self.mem) != 0x10000:
            raise ValueError("memory must be 64 KB")
        self.a = self.x = self.y = 0
        self.sp = 0xFD
        self.pc = 0
        self.flags: dict[str, int] = {"n": 0, "v": 0, "d": 0, "i": 1, "z": 0, "c": 0}
        self.halted = False
        self.steps = 0
        self.on_read: Hook | None = None
        self.on_write: Hook | None = None
        self.on_exec: Callable[[Instruction], None] | None = None

    # ---- the Machine protocol ----------------------------------------------------------------

    def read(self, addr: int) -> int:
        v = self.mem[addr & 0xFFFF]
        if self.on_read is not None:
            self.on_read(addr & 0xFFFF, v)
        return v

    def write(self, addr: int, value: int) -> None:
        self.mem[addr & 0xFFFF] = value & 0xFF
        if self.on_write is not None:
            self.on_write(addr & 0xFFFF, value & 0xFF)

    def push(self, value: int) -> None:
        self.write(0x100 + self.sp, value)
        self.sp = (self.sp - 1) & 0xFF

    def pull(self) -> int:
        self.sp = (self.sp + 1) & 0xFF
        return self.read(0x100 + self.sp)

    def operand(self, addr: int, length: int, raw: int) -> int:
        return raw

    def decimal(self) -> int:
        return self.flags["d"]

    # ---- status register ---------------------------------------------------------------------

    @property
    def p(self) -> int:
        f = self.flags
        return f["n"] << 7 | f["v"] << 6 | 0x20 | f["d"] << 3 | f["i"] << 2 | f["z"] << 1 | f["c"]

    @p.setter
    def p(self, value: int) -> None:
        n, v, d, i, z, c = alu.f_unpack_p(value)
        self.flags.update(n=n, v=v, d=d, i=i, z=z, c=c)

    # ---- execution ---------------------------------------------------------------------------

    def fetch(self) -> Instruction:
        return decode(self.mem.__getitem__, self.pc)

    def step(self) -> Instruction:
        """Execute one instruction and return it. A JAM halts the core."""
        ins = self.fetch()
        if self.on_exec is not None:
            self.on_exec(ins)
        self.steps += 1
        mn = ins.mnemonic
        if ins.info.jam:
            self.halted = True
            return ins
        if mn == "jsr":
            # The CPU reads the high operand byte after pushing the return address.
            lo = (ins.operand or 0) & 0xFF
            ret = (self.pc + 2) & 0xFFFF
            self.push(ret >> 8)
            self.push(ret & 0xFF)
            self.pc = self.read(ret) << 8 | lo
        elif mn == "rts":
            lo = self.pull()
            hi = self.pull()
            self.pc = ((hi << 8 | lo) + 1) & 0xFFFF
        elif mn == "rti":
            self.p = self.pull()
            lo = self.pull()
            hi = self.pull()
            self.pc = hi << 8 | lo
        elif mn == "brk":
            ret = (self.pc + 2) & 0xFFFF
            self.push(ret >> 8)
            self.push(ret & 0xFF)
            self.push(self.p | 0x10)
            self.flags["i"] = 1
            self.pc = self.read(0xFFFE) | self.read(0xFFFF) << 8
        else:
            ctl = semantics.execute(self, ins)
            if isinstance(ctl, semantics.Branch):
                self.pc = ctl.target if ctl.taken == ctl.want else ins.next
            elif isinstance(ctl, semantics.Jump):
                self.pc = int(ctl.target)
            else:
                self.pc = ins.next
        return ins

    def run_until(self, stop: Callable[[Core], bool], max_steps: int = 10_000_000) -> bool:
        """Step until `stop(core)` is true (returns True), the core halts or the budget ends."""
        for _ in range(max_steps):
            if stop(self):
                return True
            if self.halted:
                return False
            self.step()
        return stop(self)

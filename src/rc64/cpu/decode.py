"""Decode one instruction at any offset. Decoding never rejects."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from rc64.cpu.opcodes import OpInfo, info


def branch_target(addr: int, operand: int) -> int:
    """Where the branch at `addr` leads: its operand is a distance from the next instruction."""
    return (addr + 2 + (operand - 0x100 if operand >= 0x80 else operand)) & 0xFFFF


@dataclass(frozen=True, slots=True)
class Instruction:
    addr: int
    info: OpInfo
    operand: int | None  # raw operand value: byte for 2-byte forms, word for 3-byte forms
    raw: bytes

    @property
    def length(self) -> int:
        return len(self.raw)

    @property
    def mnemonic(self) -> str:
        return self.info.mnemonic

    @property
    def mode(self) -> str:
        return self.info.mode

    @property
    def next(self) -> int:
        return (self.addr + self.length) & 0xFFFF

    @property
    def branch_target(self) -> int | None:
        if self.info.mode != "rel" or self.operand is None:
            return None
        return branch_target(self.addr, self.operand)

    @property
    def abs_target(self) -> int | None:
        """The target of JMP abs / JSR abs."""
        if self.info.mnemonic in ("jmp", "jsr") and self.info.mode == "abs":
            return self.operand
        return None

    @property
    def ends_path(self) -> bool:
        m = self.info.mnemonic
        return m in ("rts", "rti", "brk") or self.info.jam or (m == "jmp")


def decode(read: Callable[[int], int], addr: int) -> Instruction:
    """Decode at `addr`, reading bytes through `read` (addresses wrap at $FFFF).

    BRK decodes as two bytes: the opcode and its signature byte, as the CPU skips both.
    """
    op = read(addr & 0xFFFF)
    oi = info(op)
    length = 2 if oi.mnemonic == "brk" else oi.length
    raw = bytes([op] + [read((addr + i) & 0xFFFF) for i in range(1, length)])
    operand: int | None
    if oi.mnemonic == "brk" or length == 2:
        operand = raw[1]
    elif length == 3:
        operand = raw[1] | raw[2] << 8
    else:
        operand = None
    return Instruction(addr & 0xFFFF, oi, operand, raw)


def indirect_pointer_high(ptr: int) -> int:
    """Address the CPU reads the high byte of `JMP (ptr)` from: the page wraps at $xxFF."""
    return (ptr & 0xFF00) | ((ptr + 1) & 0xFF)

"""Programs of any size written as raw 6502 bytes, for tests that count an analysis' work as the
program grows. No assembler.

`program(n)`: a main line that calls a chain of `n` routines; each steps one shared cell ($02),
sets a chip register ($D018) and, every tenth, installs its own interrupt handler; then one long
routine with `n` branches, each testing a cell ($03) set once at its top.
"""

from __future__ import annotations

LOAD = 0x1000
CELL, TESTED = 0x02, 0x03


def program(n: int) -> bytes:
    """The PRG (load address first); the entry is `LOAD`."""
    handlers = max(1, n // 10)
    size_h = 9  # asl $d019 / inc $d020 / jmp $ea81
    at_h = LOAD + 16
    at_r = at_h + handlers * size_h
    code = bytearray()

    def routine(i: int) -> bytes:
        out = bytes([0xA5, CELL, 0x18, 0x69, 1, 0x85, CELL, 0xA9, 0x10 | i & 14, 0x8D, 0x18, 0xD0])
        if i % 10 == 0 and i // 10 < handlers:
            h = at_h + i // 10 * size_h
            out += bytes([0x78, 0xA9, h & 255, 0x8D, 0x14, 3, 0xA9, h >> 8, 0x8D, 0x15, 3, 0x58])
        return out

    starts, a = [], at_r
    for i in range(n):
        starts.append(a)
        a += len(routine(i)) + (4 if i < n - 1 else 1)
    long_at = a
    code += bytes([0x20, starts[0] & 255, starts[0] >> 8, 0x20, long_at & 255, long_at >> 8])
    code += bytes([0x4C, LOAD & 255, LOAD >> 8])
    code += bytes(at_h - LOAD - len(code))
    for _ in range(handlers):
        code += bytes([0x0E, 0x19, 0xD0, 0xEE, 0x20, 0xD0, 0x4C, 0x81, 0xEA])
    for i in range(n):
        code += routine(i)
        if i < n - 1:
            code += bytes([0x20, starts[i + 1] & 255, starts[i + 1] >> 8])
        code += bytes([0x60])
    code += bytes([0xA5, CELL, 0x85, TESTED])
    for _ in range(n):
        code += bytes([0xA5, TESTED, 0xF0, 3, 0xEE, 0x00, 0x04])
    code += bytes([0x60])
    return bytes([LOAD & 255, LOAD >> 8]) + bytes(code)

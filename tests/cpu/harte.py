"""Run single-step test cases (Tom Harte's format) against the concrete core."""

from __future__ import annotations

from typing import Any

from rc64.cpu.core import Core


def run_case(case: dict[str, Any]) -> list[str]:
    """Execute one case; return the differences from the expected final state (empty = pass)."""
    ini, fin = case["initial"], case["final"]
    core = Core()
    for addr, val in ini["ram"]:
        core.mem[addr] = val
    core.pc, core.sp, core.a, core.x, core.y = ini["pc"], ini["s"], ini["a"], ini["x"], ini["y"]
    core.p = ini["p"]
    core.step()
    errs = []
    for reg, got in (("pc", core.pc), ("s", core.sp), ("a", core.a), ("x", core.x), ("y", core.y)):
        if got != fin[reg]:
            errs.append(f"{reg}: got {got:#04x} want {fin[reg]:#04x}")
    if (core.p | 0x30) != (fin["p"] | 0x30):
        errs.append(f"p: got {core.p:08b} want {fin['p']:08b}")
    for addr, val in fin["ram"]:
        if core.mem[addr] != val:
            errs.append(f"ram[{addr:#06x}]: got {core.mem[addr]:#04x} want {val:#04x}")
    return errs

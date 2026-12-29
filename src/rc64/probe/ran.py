"""What a step ran (probe-vice design V5), the same on every backend: the instruction starts with
their lengths, the indirect transfers taken and the zero-page pointers used.

A backend calls `note` before each instruction it runs and `went` after a `JMP ()`, `RTS` or
`RTI` with where it went (not after an interrupt taken in between: the VICE backend reads that
off the stack pointer, the simulated backends take interrupts only between instructions).
`to_json` gives the result's `executed` (byte ranges with the `starts` in them), `transfers`
(per site: kind, the vector cell of a `JMP ()`, the targets) and `pointers` (the cells used as
`(zp),Y` or `(zp,X)` bases).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from rc64.cpu.opcodes import table

LENGTH = bytes(o.length for o in table())
IZY = frozenset(o.opcode for o in table() if o.mode == "izy")
IZX = frozenset(o.opcode for o in table() if o.mode == "izx")
JMP_IND, RTS, RTI = 0x6C, 0x60, 0x40
TRANSFERS = {JMP_IND: "jmp_ind", RTS: "rts", RTI: "rti"}


def hx(a: int) -> str:
    return f"${a:04X}"


@dataclass
class Ran:
    starts: dict[int, int] = field(default_factory=dict)  # address -> length
    transfers: dict[int, tuple[str, int | None, set[int]]] = field(default_factory=dict)
    pointers: set[int] = field(default_factory=set)

    def note(self, pc: int, op: int, operand: int, x: int) -> None:
        """The instruction at `pc` (opcode `op`, first operand byte `operand`) is about to run."""
        self.starts[pc] = LENGTH[op]
        if op in IZY:
            self.pointers.add(operand & 0xFF)
        elif op in IZX:
            self.pointers.add(operand + x & 0xFF)

    def went(self, site: int, op: int, cell: int | None, target: int) -> None:
        """The `JMP ()`, `RTS` or `RTI` at `site` went to `target`."""
        kind = TRANSFERS.get(op)
        if kind is None:
            return
        got = self.transfers.get(site)
        if got is None:
            got = self.transfers[site] = (kind, cell if op == JMP_IND else None, set())
        got[2].add(target & 0xFFFF)

    def to_json(self) -> dict[str, Any]:
        spans: list[list[int]] = []
        for a in sorted(self.starts):
            e = min(a + self.starts[a], 0x10000)
            if spans and a <= spans[-1][1]:
                spans[-1][1] = max(spans[-1][1], e)
            else:
                spans.append([a, e])
        return {
            "executed": [{"start": hx(s), "end": hx(e - 1)} for s, e in spans],
            "starts": [hx(a) for a in sorted(self.starts)],
            "transfers": [
                {
                    "site": hx(site),
                    "kind": kind,
                    **({"cell": hx(cell)} if cell is not None else {}),
                    "targets": [hx(t) for t in sorted(targets)],
                }
                for site, (kind, cell, targets) in sorted(self.transfers.items())
            ],
            "pointers": [f"${p:02X}" for p in sorted(self.pointers)],
        }

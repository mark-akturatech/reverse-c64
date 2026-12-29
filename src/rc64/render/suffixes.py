"""When an operand needs a KickAssembler mode suffix (`lda.abs`).

The source writes one only where the assembler would otherwise pick another encoding: an
absolute operand below `$0100` whose instruction has the zero-page form of that mode. A
zero-page label is a `.label` in `src/variables.asm`, imported before any use, so the
assembler knows its value in the first pass. The AI packets keep the rule they were keyed on
(`packet`: every absolute operand below `$0100`, and every zero-page label inside the
program), so a stored answer's packet does not move with the source's spelling.
"""

from __future__ import annotations

from functools import cache

from rc64.cpu import opcodes
from rc64.cpu.decode import Instruction

ZERO = {"abs": "zp", "abx": "zpx", "aby": "zpy"}


@cache
def _forms() -> frozenset[tuple[str | None, str]]:
    return frozenset((i.kick_name, i.mode) for i in opcodes.table() if i.kick_name)


def forced(ins: Instruction, op: int, internal: bool, packet: bool = False) -> bool:
    if packet:
        return (ins.mode in ("abs", "abx", "aby", "ind") and op < 0x100) or (
            ins.mode in ("zp", "zpx", "zpy", "izx", "izy") and internal)  # fmt: skip
    zp = ZERO.get(ins.mode)
    return op < 0x100 and zp is not None and (ins.info.kick_name, zp) in _forms()

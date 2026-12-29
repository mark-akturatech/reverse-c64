"""The 256-entry opcode table, loaded from kb/tables/opcodes.json (the only opcode source)."""

from __future__ import annotations

import functools
from dataclasses import dataclass

from rc64 import kbdata

MODES = ("imp", "acc", "imm", "zp", "zpx", "zpy", "abs", "abx", "aby", "ind", "izx", "izy", "rel")
BRANCHES = {"bpl", "bmi", "bvc", "bvs", "bcc", "bcs", "bne", "beq"}
READS = {
    "lda",
    "ldx",
    "ldy",
    "lax",
    "adc",
    "sbc",
    "usbc",
    "and",
    "ora",
    "eor",
    "cmp",
    "cpx",
    "cpy",
    "bit",
    "nop",
    "las",
}
WRITES = {"sta", "stx", "sty", "sax", "sha", "shx", "shy", "tas"}
MODIFIES = {"asl", "lsr", "rol", "ror", "inc", "dec", "slo", "rla", "sre", "rra", "dcp", "isc"}
MEMORY_MODES = {"zp", "zpx", "zpy", "abs", "abx", "aby", "izx", "izy"}


@dataclass(frozen=True, slots=True)
class OpInfo:
    opcode: int
    mnemonic: str
    mode: str
    length: int
    cycles: int
    flags: str
    documented: bool
    stable: bool
    jam: bool
    kick_name: str | None  # plain KickAssembler spelling that emits these bytes
    kick_suffix: str | None  # forced-mode suffix KickAssembler accepts (".abs", ".zp", ...)

    @property
    def access(self) -> str | None:
        """'read', 'write' or 'modify' for an instruction that touches memory, else None."""
        if self.mode not in MEMORY_MODES:
            return None
        if self.mnemonic in WRITES:
            return "write"
        if self.mnemonic in MODIFIES:
            return "modify"
        return "read"

    @property
    def is_branch(self) -> bool:
        return self.mnemonic in BRANCHES


@functools.cache
def table() -> tuple[OpInfo, ...]:
    rows = kbdata.table("opcodes")["opcodes"]
    out = []
    for r in rows:
        k = r.get("kickass") or {}
        out.append(
            OpInfo(
                int(r["opcode"][1:], 16),
                r["mnemonic"],
                r["mode"],
                int(r["length"]),
                int(r["cycles"]),
                r["flags"],
                bool(r["documented"]),
                bool(r["stable"]),
                bool(r["jam"]),
                k.get("name"),
                k.get("suffix"),
            )
        )
    if len(out) != 256 or any(o.opcode != i for i, o in enumerate(out)):
        raise kbdata.KBMissing("opcode table must hold 256 entries in order")
    return tuple(out)


def info(opcode: int) -> OpInfo:
    return table()[opcode & 0xFF]

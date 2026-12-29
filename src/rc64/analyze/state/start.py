"""The program's start for `state_propagation`: the seed's cells and flags, what a booted PRG
(`rc64.trace.boot`) or a snapshot adds, and the start values of the zero-page cells the program
writes.

- The seed's cells (post-boot, cartridge reset or snapshot) are tracked in every program
  entry's state; a booted PRG's cells are the memory's start values instead (read where no
  state tracks them, as a snapshot's RAM is), so the states do not carry them.
- A snapshot's flags are its status register's (all six); the post-boot seed fixes D and I.
- The program's first instruction (a booted `SYS`, a snapshot's PC) starts with the registers
  and flags the boot left there, and every zero-page cell the program writes holds its start
  value: elsewhere a written cell no state tracks reads as unknown, so a pointer the program
  steps would start unknown.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.util import parse_hex
from rc64.load.image import Image

FLAG_BITS = {"n": 7, "v": 6, "d": 3, "i": 2, "z": 1, "c": 0}  # in the status register


@dataclass
class Start:
    cells: dict[int, int] = field(default_factory=dict)  # tracked in every program entry
    memory: dict[int, int] = field(default_factory=dict)  # start values read through the env
    flags: dict[str, int] = field(default_factory=dict)
    at: int | None = None  # the first instruction
    regs: dict[str, int] = field(default_factory=dict)  # registers and flags there


def start_of(seed: dict[str, Any], img: Image) -> Start:
    out = Start()
    out.cells = {
        parse_hex(k) if isinstance(k, str) else int(k): int(v)
        for k, v in seed.get("cells", {}).items()
    }
    out.flags = {k.lower(): int(v) for k, v in seed.get("flags", {}).items()}
    boot = seed.get("boot") or {}
    out.memory = {parse_hex(k): int(v) for k, v in (boot.get("cells") or {}).items()}
    cpu = seed.get("cpu") or {}
    if boot.get("reached"):
        out.at = parse_hex(boot["entry"])
        flags = {k.lower(): int(v) for k, v in (boot.get("flags") or {}).items()}
        out.regs = {**(boot.get("cpu") or {}), **flags}
    elif img.format == "vsf" and "pc" in cpu and not seed.get("pc_in_rom"):
        out.at = int(cpu["pc"])
    if "p" in cpu:  # (a snapshot: the flags are as its status register has them)
        for f, bit in FLAG_BITS.items():
            out.flags.setdefault(f, int(cpu["p"]) >> bit & 1)
    return out


def start_cells(st: Start, env: Any, written: set[int]) -> dict[int, int]:
    """The start value of every zero-page cell the program writes (none without a start)."""
    out: dict[int, int] = {}
    if st.at is None:
        return out
    for c in sorted(x for x in written if 2 <= x < 0x100 and x not in st.cells):
        v = env.initial(c)
        if v is not None and v.const is not None:
            out[c] = v.const
    return out

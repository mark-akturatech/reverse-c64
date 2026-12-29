"""What an access to `$D000-$DFFF` reaches, and the name of the register it reaches.

An address there is a chip register or the RAM beneath it, by the banking at the instruction. Every
consumer that turns such an address into bytes of the program asks the xref's `io`: `yes` (I/O is
mapped), `no` (the RAM or character ROM beneath is) or `mixed` (one way on some paths, the other on
others; the access is named as the chip's). Where the machine state leaves the port open the stores
that name the port decide (`named_port`), from I/O in at the start, and the answer is a guess: the
xref then has `named_port`, the banking patterns they allow.
"""

from __future__ import annotations

import functools
from collections.abc import Iterable, Mapping
from typing import Any

from rc64 import kbdata
from rc64.analyze.state.banking import layer

IO, IO_END = 0xD000, 0xE000
CHIP = frozenset({"yes", "mixed"})  # the access is named as the chip's


def view_of(pats: Iterable[int], access: str) -> str:
    """`yes`, `no` or `mixed` for an access under every banking pattern in `pats`."""
    lays = {layer(p, IO, access) for p in pats}
    return "yes" if lays == {"io"} else "mixed" if "io" in lays else "no"


def guessed(x: Mapping[str, Any]) -> bool:
    """The xref's `io` rests on the stores that name the port, not on the machine state."""
    return "named_port" in x


def in_io(a: int) -> bool:
    return IO <= a < IO_END


def chip_site(x: Mapping[str, Any]) -> bool:
    """The xref (its data) reaches the chips wherever it touches `$D000-$DFFF`."""
    return x.get("io") in CHIP


def program_cells(x: Mapping[str, Any], cells: Iterable[int]) -> list[int]:
    """`cells` without those the access reaches a chip at."""
    return [a for a in cells if not in_io(a)] if chip_site(x) else list(cells)


@functools.cache
def _io_chips() -> tuple[tuple[int, int, int | None, str], ...]:
    """(start, end, mirror period, id) of the chips in the I/O area that have registers
    (kb/tables/io_chips.json): the VIC-II, SID, colour RAM and both CIAs."""
    out = []
    for c in kbdata.io_chips():
        lo, _, hi = str(c["span"]).partition("-")
        s, e = kbdata.hexaddr(lo), kbdata.hexaddr(hi) + 1
        if IO <= s < IO_END and c["registers"]:
            period = kbdata.hexaddr(c["period"]) if c.get("period") else None
            out.append((s, e, period, str(c["id"])))
    return tuple(out)


def fold_io(a: int) -> tuple[int, str | None]:
    """(base address, chip) with the chips' mirrors folded by their period. The unused slots
    (VIC-II `$D02F-$D03F`, SID `$D41D-$D41F`) mirror like the registers do."""
    for s, e, period, chip in _io_chips():
        if s <= a < e:
            return (a if period is None else s + (a - s) % period), chip
    return a, None


def register_name(op: int, ranges: Iterable[Iterable[str]] = ()) -> tuple[int, str, int] | None:
    """(register address, its KB symbol, `op` less that address) for an operand `op` that reaches
    the chips: the register at `op`, the one `op` mirrors, the start of colour RAM, or, where the
    index steps past the base (`STA $D3FF,X` with X from 1), the first one it touches."""
    firsts = [kbdata.hexaddr(str(next(iter(r))).lstrip("$")) for r in ranges]
    tries = [op] if in_io(op) else []
    tries += sorted(a for a in firsts if in_io(a) and 0 < a - op < 0x100)[:1]
    syms = kbdata.symbols()
    for at in tries:
        base, chip = fold_io(at)
        if chip == "colour":
            base = next(s for s, _e, _p, c in _io_chips() if c == chip)
        reg = at if at in syms else base
        if reg in syms and (reg == at or chip is not None):
            return reg, syms[reg], op - reg
    return None


def operand_text(name: str, offset: int) -> str:
    if offset == -0x80:  # (an index with its top bit set)
        return f"{name} - $80"
    return name if not offset else f"{name}{'+' if offset > 0 else '-'}{abs(offset)}"


__all__ = [
    "CHIP", "IO", "IO_END", "chip_site", "fold_io", "guessed", "in_io", "operand_text",
    "program_cells", "register_name", "view_of",
]  # fmt: skip

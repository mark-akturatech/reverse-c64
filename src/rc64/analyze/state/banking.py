"""Banking visibility from the KB PLA table (kb/tables/memory_config.json).

No pass re-derives visibility from single bits: they all ask `layer(port, addr, access)`.
"""

from __future__ import annotations

import functools
from typing import Any

from rc64 import kbdata
from rc64.cpu import domain_abstract as d
from rc64.cpu.domain_abstract import AV, as_tnum


@functools.cache
def areas() -> tuple[tuple[int, int, str], ...]:
    """(start, end, name) of the PLA table's areas; below the first, memory is always RAM."""
    out = []
    for name, span in kbdata.table("memory_config")["areas"].items():
        lo, _, hi = span.partition("-")
        out.append((kbdata.hexaddr(lo), kbdata.hexaddr(hi) + 1, name))
    return tuple(sorted(out))


@functools.cache
def _rows() -> dict[tuple[int, int, int], dict[str, str]]:
    out = {}
    for r in kbdata.table("memory_config")["rows"]:
        out[(int(r["port"][1:], 2), int(r["game"]), int(r["exrom"]))] = r["areas"]
    return out


# The cartridge lines of the program being analysed: (GAME, EXROM), 1/1 with no cartridge. The
# load pass sets them at the start of every run, so a run never sees another input's lines.
LINES = {"game": 1, "exrom": 1}


def set_lines(game: int, exrom: int) -> None:
    LINES["game"], LINES["exrom"] = game, exrom


def area(addr: int) -> str | None:
    for lo, hi, name in areas():
        if lo <= addr < hi:
            return name
    return None


def layer(
    port: int, addr: int, access: str = "read", game: int | None = None, exrom: int | None = None
) -> str:
    """'ram', 'basic', 'kernal', 'io', 'charrom', 'roml', 'romh' or 'open' at addr.

    Writes to a ROM area land in the RAM beneath; I/O takes reads and writes.
    """
    game = LINES["game"] if game is None else game
    exrom = LINES["exrom"] if exrom is None else exrom
    a = area(addr & 0xFFFF)
    if a is None:
        return "ram"
    got = _rows()[(port & 7, game, exrom)][a]
    if access == "write" and got not in ("io",):
        return "ram"
    return got


def effective(port: AV, ddr: AV) -> AV:
    """The port lines the PLA sees: `($01 | ~$00) & $FF`, an input line pulled high."""
    pm, dm = port.members(8), ddr.members(8)
    if pm is not None and dm is not None:
        return d.of({(p | ~q) & 0xFF for p in pm for q in dm})
    pv, pk = as_tnum(port)
    dv, dk = as_tnum(ddr)
    ones = (pv & ~pk | ~dv & ~dk) & 0xFF
    zeros = ~pv & ~pk & dv & ~dk & 0xFF
    unknown = 0xFF & ~(ones | zeros)
    return d.tnum(ones & ~unknown, unknown)


def seed_port(cells: dict[str, Any]) -> int:
    """The effective port of a seed's cells (`$37` and `$2F` when it holds none)."""
    return (int(cells.get("$0001", 0x37)) | ~int(cells.get("$0000", 0x2F))) & 0xFF


def patterns(port: AV | None) -> set[int]:
    """The banking bits (LORAM, HIRAM, CHAREN) an abstract port value can have."""
    if port is None:
        return set(range(8))
    m = port.members(8)
    if m is not None:
        return {v & 7 for v in m}
    tv, tm = as_tnum(port)
    return {p for p in range(8) if (p & ~tm & 7) == (tv & ~tm & 7)}


def layers(port: AV | None, addr: int, access: str = "read") -> set[str]:
    """Every layer the address can reach under an abstract (effective) port value (unknown = all
    eight)."""
    # only bits 0-2 (LORAM, HIRAM, CHAREN) select the map: concretise just those
    pats = patterns(port)
    # a cartridge's ROM is the program image itself: for the walk it is loaded code like RAM
    got = {layer(p, addr, access) for p in pats}
    return {"ram" if x in ("roml", "romh") else x for x in got}

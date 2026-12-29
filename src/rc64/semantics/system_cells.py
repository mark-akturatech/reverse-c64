"""KB system cells the program uses as such.

A cell of the system area (zero page and $0200-$03FF, the stack page left out) or a hardware
vector ($FFFA-$FFFF) that the KB names (a symbol, not a free or unused byte) keeps the KB's name
and is never a variable of the program when:
- it is a vector (the KERNAL RAM vectors $0314-$0333, the hardware vectors): whatever the program
  stores there, the KERNAL or the CPU jumps through it;
- or the ROM that owns it runs (the program calls into the KERNAL for a KERNAL cell, into BASIC
  for a BASIC cell) and the program only reads it or only writes it. A cell the program both
  reads and writes may be one it took over for its own use, and stays a variable.

The name is the KB symbol on the entry's first byte, `<symbol>_hi` on the second byte of a
two-byte entry and `<symbol>_<n>` on byte n of a longer one. Facts and the KB only; no model.
"""

from __future__ import annotations

import functools
import re
from typing import Any

from rc64 import kbdata
from rc64.analyze.util import parse_hex
from rc64.facts import Facts

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
VECTORS = (range(0x0314, 0x0334), range(0xFFFA, 0x10000))
KERNAL_ROM = range(0xE000, 0x10000)
BASIC_ROM = range(0xA000, 0xC000)


def _area(a: int) -> bool:
    return a < 0x0100 or 0x0200 <= a < 0x0400 or a >= 0xFFFA


@functools.cache
def kb_names() -> dict[int, tuple[str, str, str]]:
    """Address -> (name, owner `kernal` | `basic` | `vector`, the KB's description) for every
    named system byte."""
    out: dict[int, tuple[str, str, str]] = {}
    for r in kbdata.records("c64"):
        sym, name = r.get("symbol"), str(r.get("name") or "")
        if not sym or r.get("alias_of") or not IDENT.match(sym):
            continue
        if r.get("subgroup") == "free" or re.search(r"\b(unused|free)\b", name, re.I):
            continue
        if r.get("group") == "stack":
            continue
        lo, _, hi_s = str(r["key"]).partition("-")
        lo_a, hi_a = int(lo, 16), int(hi_s or lo, 16)
        for a in range(lo_a, hi_a + 1):
            if not _area(a) or a in out:
                continue
            n = sym if a == lo_a else (f"{sym}_hi" if hi_a == lo_a + 1 else f"{sym}_{a - lo_a}")
            vec = any(a in v for v in VECTORS)
            owner = (
                "vector" if vec else ("basic" if "basic" in str(r.get("subgroup")) else "kernal")
            )
            out[a] = (n, owner, name)
    return out


def _live(facts: Facts) -> set[str]:
    out = set()
    for e in facts.of("edge"):
        if not e.data.get("external"):
            continue
        t = parse_hex(e.data["dst"])
        if t in KERNAL_ROM:
            out.add("kernal")
        elif t in BASIC_ROM:
            out.add("basic")
    return out


def system_cells(facts: Facts) -> dict[int, str]:
    """Cell -> KB name for the profiled cells the program uses as the KB describes them."""
    names = kb_names()
    live = _live(facts)
    out: dict[int, str] = {}
    for p in facts.of("cell_profile"):
        d: dict[str, Any] = p.data
        a = parse_hex(d["cell"])
        if a not in names:
            continue
        name, owner, _ = names[a]
        one_way = not d.get("readers") or not d.get("writers")
        if owner == "vector" or (owner in live and one_way):
            out[a] = name
    return out

"""What a KERNAL call may change besides the registers and flags (KB table `kernal_effects`).

A call that runs the ROM leaves memory alone in the oracle, except the chip bits the KB lists
for the entry: the serial-bus entries (`LOAD`, `OPEN`, `CHROUT` ...) rewrite ATN, CLK and DATA
in CIA 2 port A (`$DD00`) and keep its VIC bank bits. After such a call those bits are unknown
and the rest keep each value the state had. Shared by the oracle and the finish stage's call
walks.
"""

from __future__ import annotations

from functools import cache

from rc64 import kbdata
from rc64.analyze.util import parse_hex
from rc64.cpu import domain_abstract as d
from rc64.cpu.state import AState, Env

WIDEST = 64  # more values than this after the bits are freed: the known bits only


@cache
def table() -> dict[int, tuple[tuple[int, int], ...]]:
    """Entry address -> ((register, mask of the bits that may change), ...)."""
    try:
        rows = kbdata.table("kernal_effects")["entries"]
    except kbdata.KBMissing:
        return {}
    return {
        parse_hex(a): tuple((parse_hex(c), parse_hex(m)) for c, m in e["writes"].items())
        for a, e in rows.items()
    }


def kernal_writes(out: AState, before: AState, target: int | None, env: Env) -> AState:
    """`out` (the state after a call to `target` that runs the ROM) with the bits the entry
    may change unknown in each register it lists."""
    for cell, mask in table().get(target, ()) if target is not None else ():
        v = before.cell(cell, env)
        sym = d.sym_bits(v)
        if sym is not None:  # (a summary's entry value: its bits outside the mask kept)
            loc, a, o, u = sym
            out.mem[cell] = d.partial(loc, a & ~mask, o & ~mask, u | mask)
            continue
        vals = v.members(256)
        free = [1 << b for b in range(8) if mask >> b & 1]
        kept = None if vals is None else {x & ~mask & 0xFF for x in vals}
        if kept is None or len(kept) << len(free) > WIDEST:
            tv, tm = d.as_tnum(v)  # (too many values: the known bits outside the mask)
            out.mem[cell] = d.tnum(tv & ~mask, tm | mask)
            continue
        for bit in free:
            kept |= {x | bit for x in kept}
        out.mem[cell] = d.of(frozenset(kept))
    return out

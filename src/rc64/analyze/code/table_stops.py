"""Where a table read with an index nothing bounds can end (`idioms`' table-backed state
machines): before a table the same code indexes beside it (`parallel`), and before any other
table the code indexes from its own base (two dispatch tables side by side are two tables,
not one running into the other), and before code another table or vector
jumps to.
"""

from __future__ import annotations

import bisect

from rc64.analyze.base import StoreView
from rc64.analyze.util import hx, parse_hex


def index_bases(view: StoreView) -> list[int]:
    """The bases the code indexes tables from (`LDA base,X` / `,Y`), sorted."""
    return sorted(
        {
            parse_hex(x.data["base"])
            for x in view.of("xref")
            if x.data["mode"] in ("abx", "aby") and x.data["mn"] not in ("jmp", "jsr")
        }
    )


def next_base(bases: list[int], t: int, other: int) -> int:
    """The first base above `t` the code indexes another table from (not `other`, the table's
    own other half); `$10000` when there is none."""
    i = bisect.bisect_right(bases, t)
    while i < len(bases) and bases[i] == other:
        i += 1
    return bases[i] if i < len(bases) else 0x10000


def parallel_start(view: StoreView, lo_t: int, hi_t: int) -> int | None:
    """The nearest start above the table of a table its accessor lists as `parallel` (indexed
    by the same code beside it), other than the table's own high bytes."""
    starts: set[int] = set()
    for acc in view.of("accessor"):
        if parse_hex(acc.data["start"]) != lo_t:
            continue
        for pid in acc.data.get("parallel", []):
            other = view.get(pid)
            if other is not None:
                starts.add(parse_hex(other.data["start"]))
    above = [x for x in starts if x > max(lo_t, hi_t)]
    return min(above) if above else None


def entered(view: StoreView) -> dict[int, set[str]]:
    """Each address a vector value jumps to -> the tables that give it (`""` for a value no
    table gives): code entered there, so no table runs over it."""
    out: dict[int, set[str]] = {}
    for v in view.of("vector_value"):
        out.setdefault(parse_hex(v.data["target"]), set()).add(str(v.data.get("table") or ""))
    return out


def entered_by_other(targets: dict[int, set[str]], a: int, lo_t: int) -> bool:
    """`a` is code a jump enters through anything but the table at `lo_t` itself."""
    own = f"dispatch_table:{hx(lo_t)}:"
    return any(not t.startswith(own) for t in targets.get(a, ()))

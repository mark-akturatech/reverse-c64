"""Address ranges: where a store whose address no run lists can land (its reach). A reach is a
sorted tuple of disjoint, inclusive `(lo, hi)` ranges of 16-bit addresses."""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterable

from rc64.cpu.domain_abstract import AV
from rc64.cpu.weak import BOUNDED_WRITE

Reach = tuple[tuple[int, int], ...]
EVERY: Reach = ((0, 0xFFFF),)  # every cell


def holds(reach: Reach | None, addr: int) -> bool:
    """`addr` is in `reach` (None: nothing says yet, it holds nothing)."""
    if reach is None:
        return False
    if len(reach) <= 4:
        return any(lo <= addr <= hi for lo, hi in reach)
    i = bisect_right(reach, (addr, 0x10000)) - 1  # (the last range that starts at or below)
    return i >= 0 and reach[i][1] >= addr


def spans(pairs: Iterable[tuple[int, int]]) -> Reach:
    """The ranges of `pairs` (`lo` to `hi`, either past `$FFFF` when it wraps), merged."""
    cut: list[tuple[int, int]] = []
    for lo, hi in pairs:
        if hi - lo >= 0xFFFF:
            return EVERY
        lo &= 0xFFFF
        hi &= 0xFFFF
        cut += [(lo, hi)] if lo <= hi else [(lo, 0xFFFF), (0, hi)]
    out: list[tuple[int, int]] = []
    for lo, hi in sorted(cut):
        if out and lo <= out[-1][1] + 1:
            out[-1] = (out[-1][0], max(out[-1][1], hi))
        else:
            out.append((lo, hi))
    return tuple(out)


def width(reach: Reach) -> int:
    """How many cells `reach` holds."""
    return sum(hi - lo + 1 for lo, hi in reach)


def unbounded(addr: AV) -> bool:
    """A store to `addr` is one to an unknown address (`AMachine.write` havocs)."""
    if addr.members(16) is not None:
        return False
    if addr.kind not in ("set", "tnum"):
        return True
    lo, hi = addr.bounds()
    return hi - lo >= BOUNDED_WRITE

"""Bounded stores a state keeps as a list: (address set, value) pairs for stores whose cells are
not tracked one by one (`AState.weak`). The lists are shared by many states, so what is asked of
them is kept under the lists themselves."""

from __future__ import annotations

from rc64.cpu import domain_abstract as d
from rc64.cpu.domain_abstract import AV

_HITS: dict[int, tuple[object, dict[int, tuple[AV, ...]]]] = {}


def hits(weak: tuple[tuple[AV, AV], ...], addr: int) -> tuple[AV, ...]:
    """The values of the bounded stores in `weak` whose address set holds `addr`, in order.
    The lists are shared by many states and asked of the same cells: kept under the list."""
    got = _HITS.get(id(weak))
    if got is None or got[0] is not weak:
        if len(_HITS) >= 20_000:
            _HITS.clear()
        got = _HITS[id(weak)] = (weak, {})
    vals = got[1].get(addr)
    if vals is None:
        vals = got[1][addr] = tuple(wv for aa, wv in weak if aa.contains(addr))
    return vals


BOUNDED_WRITE = 0x200  # widest address range a store weakly updates instead of havocking
MAX_WEAK = 24  # distinct bounded-store address sets one state keeps before it havocs


def merge_weak(
    a: tuple[tuple[AV, AV], ...], b: tuple[tuple[AV, AV], ...]
) -> tuple[tuple[AV, AV], ...] | None:
    """Union of two weak-write lists, one entry per address set (values joined); None when the
    union is too long to keep (the caller havocs instead)."""
    if a is b or not b:
        return a
    if not a:
        return b
    # the same two lists meet again and again (a loop's states): the answer is kept, under
    # the lists themselves (held, so no other list can take their place)
    key = (id(a), id(b))
    kept = _MERGED.get(key)
    if kept is not None and kept[0] is a and kept[1] is b:
        return kept[2]
    # (and lists equal to two that met before, which most are: the answer by value)
    try:
        got = _BY_VALUE[a, b]
    except KeyError:
        if len(_BY_VALUE) >= 100_000:
            _BY_VALUE.clear()
        got = _BY_VALUE[a, b] = _merge_weak(a, b)
    if len(_MERGED) >= 100_000:
        _MERGED.clear()
    _MERGED[key] = (a, b, got)
    return got


_Weak = tuple[tuple[AV, AV], ...]
_MERGED: dict[tuple[int, int], tuple[_Weak, _Weak, _Weak | None]] = {}
_BY_VALUE: dict[tuple[_Weak, _Weak], _Weak | None] = {}


def _merge_weak(a: _Weak, b: _Weak) -> _Weak | None:
    if a == b:
        return a
    out = dict(a)
    for aa, v in b:
        out[aa] = v if aa not in out else d.join(out[aa], v)
    if len(out) > MAX_WEAK and not _share(out):
        return None
    return tuple(sorted(out.items(), key=lambda kv: kv[0].bounds()))


def _share(out: dict[AV, AV]) -> bool:
    """Too many bounded stores to keep: an address set that lies inside another one joins the
    narrowest entry that holds it, which then stands for both stores (the values joined), the
    narrowest sets first, until MAX_WEAK entries are left. Still too many: a window (`base` to
    `base + 255`) becomes the aligned block that holds it, where that is the mask an unknown
    index gave before windows, and the sets are shared again. False when that does not do."""

    def span(aa: AV) -> tuple[int, int, int]:
        lo, hi = aa.bounds()
        return hi - lo, lo, aa.tm

    def fold() -> bool:
        for aa in sorted(out, key=span):
            if len(out) <= MAX_WEAK:
                break
            over = [bb for bb in out if bb is not aa and d.leq(aa, bb)]
            if over:
                bb = min(over, key=span)
                out[bb] = d.join(out[bb], out.pop(aa))
        return len(out) <= MAX_WEAK

    if fold():
        return True
    for aa in [aa for aa in out if aa.hi >= 0]:
        vary = (1 << (aa.lo ^ aa.hi).bit_length()) - 1
        if vary >= BOUNDED_WRITE:  # (a block that wide was a store to an unknown address)
            continue
        bb, v = d.tnum(aa.lo & ~vary, vary, aa.width), out.pop(aa)
        out[bb] = v if bb not in out else d.join(out[bb], v)
    return fold()

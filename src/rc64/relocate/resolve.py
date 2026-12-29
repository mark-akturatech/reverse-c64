"""Which of a used address's origins are the address.

A pointer's byte may be made from several image bytes: `lda #<row / clc / adc #40` joins the
address and the step. The address is the pair (low byte, high byte) of origins whose value is at
or a little below every address used, chosen to explain the most uses of the instruction; a step
or an index never does.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from rc64.trace.origins import Compare, Use

REACH = 0x2000  # a pointer that walks: how far above its first address it is still that pointer


@dataclass(frozen=True)
class Half:
    """The image byte at `at` holds the low or high half of `target`."""

    at: int
    half: str  # lo | hi
    target: int


@dataclass
class Found:
    halves: dict[int, Half]
    pairs: dict[tuple[int, int, int], set[int]]  # (low byte, high byte, target) -> users
    last: dict[tuple[int, int, int], int]  # the furthest address used through each
    unresolved: list[Use]


def pairs(uses: Iterable[Use], read: Callable[[int], int], inside: Callable[[int], bool]) -> Found:
    by_site: dict[int, list[Use]] = defaultdict(list)
    for u in uses:
        by_site[u.site].append(u)
    out = Found({}, defaultdict(set), {}, [])
    votes: dict[int, dict[tuple[str, int], int]] = defaultdict(lambda: defaultdict(int))
    for site, group in by_site.items():
        left = list(group)
        while left:
            best: tuple[int, int, int, int, int] | None = None
            seen: dict[tuple[int, int], list[Use]] = defaultdict(list)
            for u in left:
                for lo in _lows(u):
                    for hi in u.hi or (-1,):
                        if _reaches(u, lo, hi, read, inside) is not None:
                            seen[lo, hi].append(u)
            for (lo, hi), us in seen.items():
                off = min(_reaches(u, lo, hi, read, inside) or 0 for u in us)
                rank = (len(us), -off, -abs(hi - lo), -lo, -hi)
                if best is None or rank > best:
                    best = rank
            if best is None:
                out.unresolved += left
                break
            lo, hi = -best[3], -best[4]
            target = _target(lo, hi, read)
            key = lo, hi, target
            out.pairs[key].add(site)
            out.last[key] = max(out.last.get(key, 0), *(u.last for u in seen[lo, hi]))
            for at, half in ((lo, "lo"), (hi, "hi")):
                if at >= 0:
                    votes[at][half, target] += len(seen[lo, hi])
            done = {id(u) for u in seen[lo, hi]}
            left = [u for u in left if id(u) not in done]
    for at, v in votes.items():
        (half, target), _n = max(v.items(), key=lambda kv: (kv[1], -kv[0][1]))
        out.halves[at] = Half(at, half, target)
    return out


def _lows(u: Use) -> Iterable[int]:
    """The bytes a low half may come from; -1 (none) also where the program writes the low byte of
    an operand and leaves its page: it counts inside the page, whatever it counts with."""
    if u.kind == "operand" and u.hi == {u.site + 2} and u.site + 1 not in u.lo:
        return (-1,)
    return u.lo or (-1,)


def _target(lo: int, hi: int, read: Callable[[int], int]) -> int:
    return (read(hi) << 8 if hi >= 0 else 0) | (read(lo) if lo >= 0 else 0)


def _reaches(
    u: Use, lo: int, hi: int, read: Callable[[int], int], inside: Callable[[int], bool]
) -> int | None:
    """How far above the pair's address the use starts, or None when it is no such address."""
    if hi < 0:
        return None  # (the page is made up at run time: no byte of the image names it)
    t = _target(lo, hi, read)
    off = min(u.bases) - t
    return off if inside(t) and 0 <= off < REACH else None


def compared(compares: Iterable[Compare], halves: dict[int, Half]) -> list[tuple[Compare, Half]]:
    """Comparisons of an address half with a byte of the image that is none (`cmp #>end`)."""
    out = []
    for c in compares:
        for a, b in ((c.left, c.right), (c.right, c.left)):
            hit = [halves[x] for x in a if x in halves]
            if hit and len(b) == 1 and not any(x in halves for x in b):
                out.append((c, hit[0]))
    return out

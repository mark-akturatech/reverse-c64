"""Tables of address halves written as the addresses they are.

A table of low bytes and one of high bytes, `X_lo_list` and `X_hi_list`, that give a labelled
address in every entry are `.byte <first,<second` and `.byte >first,>second`: the reader sees
what each entry leads to. One entry without a label and both tables stay plain bytes.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping

LOW, HIGH = "_lo_list", "_hi_list"
WIDTH = 96  # of a statement; as many entries to a line as fit


def pairs(named: Mapping[int, str], end: Callable[[int], int | None]) -> dict[int, tuple[int, str]]:
    """The start of each half table -> (its other half, its mark). `end` gives where the data
    object that starts at an address ends."""
    at = {n: a for a, n in named.items()}
    out = {}
    for name, lo in at.items():
        hi = at.get(name[: -len(LOW)] + HIGH) if name.endswith(LOW) else None
        if hi is None:
            continue
        a, b = end(lo), end(hi)
        if a is not None and b is not None and a - lo == b - hi >= 2:
            out[lo], out[hi] = (hi, "<"), (lo, ">")
    return out


def lines(
    read: Callable[[int], int], s: int, e: int, half: tuple[int, str], names: Mapping[int, str]
) -> Iterator[tuple[int, int, str]]:
    """(start, end, statement) over the half table [s, e); nothing when an entry has no label."""
    other, mark = half
    lo, hi = (s, other) if mark == "<" else (other, s)
    to = [names.get(read(lo + i) | read(hi + i) << 8) for i in range(e - s)]
    if not all(to):
        return
    at, row = s, ".byte "
    for i, n in enumerate(to):
        item = f"{mark}{n}"
        if row != ".byte " and len(row) + len(item) + 1 > WIDTH:
            yield at, s + i, row
            at, row = s + i, ".byte "
        row += item if row == ".byte " else "," + item
    yield at, e, row

"""Plain bytes as source lines: sixteen to a `.byte` line, and a long run of one value as a
`.fill`."""

from __future__ import annotations

from collections.abc import Callable, Iterator

ROW = 16
RUN_MIN = 16  # a shorter run of one value stays in its `.byte` line


def split(read: Callable[[int], int], s: int, e: int) -> Iterator[tuple[int, int, str]]:
    """(start, end, statement) over the bytes [s, e)."""
    a = at = s  # `at`: the first byte not written yet
    while a < e:
        b = a + 1
        while b < e and read(b) == read(a):
            b += 1
        if b - a >= RUN_MIN:
            yield from _bytes(read, at, a)
            yield a, b, f".fill {b - a}, ${read(a):02X}"
            at = b
        a = b
    yield from _bytes(read, at, e)


def _bytes(read: Callable[[int], int], s: int, e: int) -> Iterator[tuple[int, int, str]]:
    for a in range(s, e, ROW):
        b = min(a + ROW, e)
        yield a, b, ".byte " + ",".join(f"${read(x):02X}" for x in range(a, b))


def table(
    read: Callable[[int], int], s: int, e: int, width: int | None
) -> Iterator[tuple[int, int, str]]:
    """The bytes of one table, a row of it to a line; rows of one value at its end, and a run of
    `RUN_MIN` or more of them inside it, are one `.fill`."""
    w = width or ROW
    rows = [(a, min(a + w, e)) for a in range(s, e, w)]
    even = [read(a) if len({read(x) for x in range(a, b)}) == 1 else None for a, b in rows]
    i = 0
    while i < len(rows):
        n = i + 1
        while even[i] is not None and n < len(rows) and even[n] == even[i]:
            n += 1
        a, b = rows[i][0], rows[n - 1][1]
        if n - i >= RUN_MIN or (n - i > 1 and n == len(rows)):
            whole = width and (b - a) % w == 0
            size = f"{n - i} * {w}" if whole and n - i < len(rows) else str(b - a)
            yield a, b, f".fill {size}, ${even[i]:02X}"
        else:
            n, b = i + 1, rows[i][1]
            yield a, b, ".byte " + ",".join(f"${read(x):02X}" for x in range(a, b))
        i = n

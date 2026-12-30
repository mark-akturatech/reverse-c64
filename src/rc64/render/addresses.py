"""Bytes that hold half of an address, written from the address's label:
`lda #>row_table`, `.byte <row_1, <row_2`, `.word handler`. The `address_byte` facts say which
bytes and which address; a byte whose address no label reaches stays a number."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

from rc64.analyze.util import parse_hex
from rc64.render import byte_rows, layout, page_tables

PER_LINE = 4


def of(facts: Any) -> dict[int, dict[str, Any]]:
    got: dict[int, dict[str, Any]] | None = facts.memo.get("address_bytes")
    if got is None:
        got = facts.memo["address_bytes"] = {
            parse_hex(r.data["at"]): r.data for r in facts.of("address_byte")
        }
    return got


def within(facts: Any, s: int, e: int) -> bool:
    """The bytes [s, e) hold halves of addresses that may move."""
    got = of(facts)
    return bool(got) and any(
        a in got and not layout.stays(facts, parse_hex(got[a]["target"])) for a in range(s, e)
    )


def half(r: Any, at: int) -> str | None:
    """`<label` or `>label+$2000` for the byte at `at`, or None."""
    d = of(r.f).get(at)
    if d is None or r.packet:
        return None
    target = parse_hex(d["target"])
    if layout.stays(r.f, target) and r.tiers.get(target) in ("auto", "derived"):
        return None  # (it cannot move, and a tool's name says less than the number)
    plus = int(d.get("plus") or 0)
    if target in r.inside:
        name, off = r.q(r.inside[target][0]), r.inside[target][1]
        known, plus = True, plus + off
    else:
        name, known = r.ref(target)
    if not known:
        return None
    text: str = name + _plus(plus)
    return ("<" if d["half"] == "lo" else ">") + text


def table(r: Any, s: int, e: int, row: int | None) -> Iterator[tuple[int, int, str]]:
    """The rows of a joined table: as its bytes are written, or by name where they are addresses."""
    if named := [] if r.packet else list(page_tables.rows(r, s, e)):
        yield from named
        return
    if not within(r.f, s, e):
        yield from byte_rows.table(r.img.read, s, e, row)
        return
    for a in range(s, e, row or e - s):
        yield from split(r, a, min(e, a + (row or e - s)))


def split(
    r: Any, s: int, e: int, plain: Callable[..., Iterator[tuple[int, int, str]]] = byte_rows.split
) -> Iterator[tuple[int, int, str]]:
    """(start, end, statement) over [s, e): `.word` where both halves of one address lie side by
    side, `.byte` of halves, and `plain` rows for everything else."""
    got = of(r.f)
    if named := [] if r.packet else list(page_tables.rows(r, s, e)):
        yield from named
        return
    if r.packet or not within(r.f, s, e):
        yield from plain(r.img.read, s, e)
        return
    a = at = s
    while a < e:
        first = _unit(r, got, a, e)
        if first is None:
            a += 1
            continue
        yield from plain(r.img.read, at, a)
        kind, texts, b = first[0], [first[1]], a + first[2]
        while len(texts) < PER_LINE and b < e:
            more = _unit(r, got, b, e)
            if more is None or more[0] != kind:
                break
            texts.append(more[1])
            b += more[2]
        yield a, b, f".{kind} " + ", ".join(texts)
        a = at = b
    yield from plain(r.img.read, at, e)


def _unit(r: Any, got: dict[int, dict[str, Any]], a: int, e: int) -> tuple[str, str, int] | None:
    text = half(r, a)
    if text is None:
        return None
    d, n = got[a], got.get(a + 1)
    if (
        n is not None and a + 1 < e and d.get("plus") == n.get("plus")
        and (d["half"], n["half"]) == ("lo", "hi") and d["target"] == n["target"]
    ):  # fmt: skip
        return "word", text[1:], 2
    return "byte", text, 1


def _plus(n: int) -> str:
    return "" if not n else f"+${n:X}" if n > 0 else str(n)

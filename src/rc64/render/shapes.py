"""Character shapes and other pictures kept in tables, written so that a reader sees them: a
character one byte a line in binary with its picture beside it, as sprites are, and a picture of
several bytes a line with the picture behind the bytes.

What is a character shape an answer settled (its kind), and how its pixels are read. A picture in
a joined table is one by its name and by what is said of it. Texts asked about (`flat`) keep their
bytes, so no earlier question moves.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

from rc64.analyze.util import parse_hex
from rc64.render import addresses, constants, datafiles, settled
from rc64.semantics import tables
from rc64.values import pictures, strips

HIGH = 8  # lines of a character
BLANK = 4  # empty characters in a row that are one line
LONGEST = 20  # plain numbers that fit on a line
WIDEST = 10  # bytes a line, to stay within the source's width
MULTI = "multicolour"
PICTURE = re.compile(r"(?:^|_)(?:shape|pattern|picture|image)s?(?:_|$)")
VALUES = re.compile(
    r"_(?:hi|lo|idx|index|color|code|col|pos|number|ptr|addr|step|count)s?(?:_list)?$"
)
PIXELS = re.compile(r"\bpixel|\bmulticolou?r\b", re.I)

Piece = tuple[int, int, str]
Row = tuple[int, int, str, str]


def split(r: Any, oid: str, s: int, e: int, said: str = "") -> Iterator[Row]:
    """The rows of [s, e), a piece of the object `oid`."""
    rows = None if r.packet or r.flat else _characters(r, oid, s, e)
    if rows is not None:
        yield from rows
        return
    for a, b, text in addresses.split(r, s, e):
        yield a, b, text, said


def addressed(r: Any, oid: str, s: int, e: int) -> bool:
    """[s, e) of a laid out object is written by `split`: it holds addresses."""
    return addresses.within(r.f, s, e)


def table(r: Any, oid: str, s: int, e: int) -> Iterator[Row]:
    """The rows of a joined table."""
    width = tables.width(r.f, oid)
    rows = None if r.packet or r.flat else _characters(r, oid, s, e)
    if rows is not None:
        yield from rows
        return
    multi = None if r.packet or r.flat else lines(r.f, oid, s, e)
    turned = "" if multi is None else strips.above(r, s, e, width or 1, multi)
    for a, b, text in _fitting(r, addresses.table(r, s, e, width)):
        row = [r.img.read(x) for x in range(a, b)]
        note = (
            "" if multi is None else datafiles.picture(row[::-1] if "h" in turned else row, multi)
        )
        yield a, b, text, note


def _fitting(r: Any, rows: Iterator[Piece]) -> Iterator[Piece]:
    """The rows, one that is too long for a line cut to fit."""
    for a, b, text in rows:
        cuts = constants.pieces(r.constants, a, b) if text.startswith(".byte $") else []
        if len(cuts) < 2 and b - a > LONGEST and text.startswith(".byte $") and not r.flat:
            cuts = [(x, min(x + datafiles.ROW, b)) for x in range(a, b, datafiles.ROW)]
        if len(cuts) < 2:
            yield a, b, text
            continue
        vals = text.removeprefix(".byte ").split(",")
        for x, y in cuts:
            yield x, y, ".byte " + ",".join(vals[x - a : y - a])


def origin(facts: Any, oid: str) -> int | None:
    """Where the character set begins that the object goes on with, when it was cut in the middle
    of a character: the lines of a character are counted from there, and so are its codes."""
    at = {}
    for o in facts.of("object"):
        said = settled.kind(facts.semantics, o.id, None) or o.data.get("kind")
        if o.data["class"] == "data" and said == "charset":
            at[parse_hex(o.data["end"])] = parse_hex(o.data["start"]), o.id
    mine = next((s for s, i in at.values() if i == oid), None)
    if mine is None or mine % HIGH == 0:
        return None
    first = mine
    while first in at:
        first = at[first][0]
    return first if first < mine and first % HIGH == 0 else None


def is_characters(facts: Any, oid: str) -> bool:
    said = settled.kind(facts.semantics, oid, None)
    return said == "charset" or (said is None and origin(facts, oid) is not None)


def _characters(r: Any, oid: str, s: int, e: int) -> list[Row] | None:
    if not is_characters(r.f, oid) or addresses.within(r.f, s, e):
        return None
    start = min((parse_hex(o.data["start"]) for o in r.objects if o.id == oid), default=s)
    multi = mode(r.f, oid) == MULTI
    pictures.above(r, start, multi)
    where, modes = pictures.places(r.f), pictures.modes(r.f)
    if not any(s <= a < e for a in where):
        start = origin(r.f, oid) or start
    out: list[Row] = []
    a = s
    while a < e:
        b = _empty(r, a, s, e, start)
        if b > a:
            whole = (b - a) % HIGH == 0 and (a - start) % HIGH == 0
            out.append((a, b, f".fill {b - a}, $00",
                        f"{(b - a) // HIGH} empty characters" if whole else ""))  # fmt: skip
            a = b
            continue
        v = r.img.read(a)
        n, line = divmod(a - start, HIGH)
        note = datafiles.picture([v], modes.get(a - line, multi))
        if line == 0:
            note += f"   shape {n}" + (f": {where[a]}" if where.get(a) else "")
        elif a == s:
            note += f"   shape {n}, from its line {line + 1}"
        out.append((a, a + 1, f".byte %{v:08b}", note))
        a += 1
    return out


def _empty(r: Any, a: int, s: int, e: int, start: int) -> int:
    """Where a run of empty characters from `a` ends (`a`: none begins there). They are space for
    characters the program makes, or unused codes: nothing to look at."""
    if a != s and (a - start) % HIGH:
        return a
    b = a
    while b < e and r.img.read(b) == 0 and (b == a or b not in r.strings):
        b += 1
    if b < e:
        b = max(a, b - (b - start) % HIGH)
    return b if b - a >= BLANK * HIGH else a


def mode(facts: Any, oid: str) -> str:
    """The object's own, or the one every other character set of the program has."""
    mine = ((facts.semantics.get(oid) or {}).get("asset") or {}).get("mode")
    if mine:
        return str(mine)
    others = {str(x["asset"]["mode"]) for x in facts.semantics.values()
              if isinstance(x, dict) and isinstance(x.get("asset"), dict)
              and x["asset"].get("kind") == "charset" and x["asset"].get("mode")}  # fmt: skip
    return next(iter(others)) if len(others) == 1 else "hires"


def lines(facts: Any, oid: str, s: int, e: int) -> bool | None:
    """Whether the lines of a joined table are multicolor pixels, None when it is no picture."""
    width = tables.width(facts, oid)
    rec = facts.semantics.get(oid) or {}
    name = str(rec.get("label") or "").rpartition("__")[2]
    if not tables.is_joined(facts, oid) or not width or not 1 < width <= WIDEST:
        return None
    if not PICTURE.search(name) or VALUES.search(name) or addresses.within(facts, s, e):
        return None
    # (a group's first table speaks for the ones behind it)
    said = " ".join(str(rec.get(k) or "") for k in ("purpose", "header", "section_header"))
    family = name.rstrip("0123456789").rstrip("_")
    if not PIXELS.search(said):
        said = " ".join(
            str(x.get(k) or "") for x in facts.semantics.values()
            if isinstance(x, dict) and family in str(x.get("label") or "")
            for k in ("purpose", "header", "section_header"))  # fmt: skip
    if not PIXELS.search(said):
        return None
    return "multicolo" in said.lower() or mode(facts, oid) == MULTI

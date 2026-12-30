"""Pictures put together from several characters: an answer says which characters of a table make
one and how they lie (`pictures` of `_program.values`), and the source shows the picture whole
above its first character, drawn from the program's own bytes. One character at a time nobody sees
the frog. A character may stand there upside down or mirrored, as a program that makes the other
half of a picture itself shows it. Texts asked about (`flat`) never show them.
"""

from __future__ import annotations

import bisect
import re
from collections import Counter
from collections.abc import Iterator
from typing import Any

from rc64.ai.overview import Finding
from rc64.analyze.util import hx, parse_hex
from rc64.render import datafiles
from rc64.style import wording

HIGH = 8  # bytes of a character
WIDEST = 12  # characters, to stay within the source's width
SHEET = 10  # characters beside each other in the packet
BLANK = "."  # no character at that place
CELL = re.compile(r"(\$[0-9A-F]{4}|\d+)(v?h?)")  # its number or address, upside down, mirrored
DOWN = {1: ("",), 2: ("top", "bottom"), 3: ("top", "middle", "bottom")}
ACROSS = {1: ("",), 2: ("left", "right"), 3: ("left", "middle", "right")}

Cell = tuple[int, bool, bool]  # address, upside down, mirrored


def of(facts: Any) -> list[dict[str, Any]]:
    rec = (facts.semantics.get("_program") or {}).get("values") or {}
    return list(rec.get("pictures") or [])


def cells(p: dict[str, Any]) -> list[list[Cell | None]]:
    """The characters of a picture, a row of them for each row; ValueError for no such place."""
    start = parse_hex(p["at"])

    def cell(text: str) -> Cell | None:
        if text == BLANK:
            return None
        m = CELL.fullmatch(text)
        if m is None:
            raise ValueError(text)
        a = parse_hex(m[1]) if m[1][0] == "$" else start + int(m[1]) * HIGH
        return a, "v" in m[2], "h" in m[2]

    return [[cell(x) for x in row.split()] for row in p["rows"]]


def line(v: int, multi: bool, back: int = 0) -> str:
    """A byte of a character, eight columns wide, the background left blank."""
    text = datafiles.picture([v], multi)
    return text.replace(datafiles.INK[back] if multi else ".", " ")


def _multi(p: dict[str, Any], multi: bool) -> bool:
    return p["pixels"] == "multicolor" if p.get("pixels") else multi


def modes(facts: Any) -> dict[int, bool]:
    """Address of a character -> multicolor or not, where its pictures say it."""
    out: dict[int, bool] = {}
    for p in of(facts):
        if p.get("pixels"):
            for c in (c for row in cells(p) for c in row if c is not None):
                out[c[0]] = p["pixels"] == "multicolor"
    return out


def mirrored(v: int, multi: bool) -> int:
    if multi:
        return (v & 3) << 6 | (v & 12) << 2 | (v & 48) >> 2 | v >> 6
    return int(f"{v:08b}"[::-1], 2)


def draw(read: Any, p: dict[str, Any], multi: bool) -> list[str]:
    """The picture, a line of text for each of its lines. `multi`: how its table is shown, for a
    picture that says nothing else."""
    multi = _multi(p, multi)

    def part(c: Cell | None, y: int) -> str:
        if c is None:
            return " " * 8
        v = read(c[0] + (HIGH - 1 - y if c[1] else y))
        return line(mirrored(v, multi) if c[2] else v, multi, p["back"])

    return ["".join(part(c, y) for c in row).rstrip() for row in cells(p) for y in range(HIGH)]


def place(high: int, wide: int, y: int, x: int) -> str:
    """Where a character lies in its picture: `top left`, `column 4`, `bottom, column 4`."""
    down = DOWN[high][y] if high in DOWN else f"row {y + 1}"
    across = ACROSS[wide][x] if wide in ACROSS else f"column {x + 1}"
    plain = high in DOWN and wide in ACROSS
    return (" " if plain else ", ").join(t for t in (down, across) if t)


def places(facts: Any) -> dict[int, str]:
    """Address of a character -> where it lies, for those that are in one place of one picture
    (a turned copy is no place of its own)."""
    got = facts.memo.get("picture_places")
    if got is None:
        seen: Counter[int] = Counter()
        got = {}
        for p in of(facts):
            rows = cells(p)
            for y, row in enumerate(rows):
                for x, c in enumerate(row):
                    if c is not None and not (c[1] or c[2]):
                        seen[c[0]] += 1
                        got[c[0]] = place(len(rows), len(row), y, x)
        got = {a: t for a, t in got.items() if seen[a] == 1}
        facts.memo["picture_places"] = got
    out: dict[int, str] = got
    return out


def above(r: Any, start: int, multi: bool) -> None:
    """Put the pictures of the table at `start` above their first characters (through the
    renderer's comment lines for bytes, `strings`)."""
    for p in of(r.f):
        if parse_hex(p["at"]) != start:
            continue
        used = {c[0] for row in cells(p) for c in row if c is not None}
        mine = sorted((a - start) // HIGH for a in used if a >= start)
        at = start + mine[0] * HIGH
        drawn = "\n".join(draw(r.img.read, p, multi)).strip("\n").split("\n")
        text = [f"// {p['what']}:", *(f"//   {t}".rstrip() for t in drawn)]
        key, had = "\n".join(text), r.strings.get(at)
        if had is not None and key in had:
            continue
        r.strings[at] = f"{had}\n{key}" if had else key
        if had is None:
            bisect.insort(r.string_starts, at)


# ---- the question --------------------------------------------------------------------------------


def sheet(read: Any, s: int, e: int, multi: bool) -> Iterator[str]:
    """Every character of a table with its number, several beside each other."""
    n = (e - s) // HIGH
    for a in range(0, n, SHEET):
        row = range(a, min(a + SHEET, n))
        if not any(read(s + i * HIGH + y) for i in row for y in range(HIGH)):
            continue  # (nothing to see)
        yield "    " + " ".join(f"{i:<8}" for i in row).rstrip()
        for y in range(HIGH):
            yield "    " + "|".join(line(read(s + i * HIGH + y), multi) for i in row) + "|"


def check(answer: dict[str, Any], shapes: dict[int, tuple[int, str]]) -> list[Finding]:
    """Every picture is made of characters of the tables, and no table is passed over."""
    out = []
    told = {a for x in answer["kept"] for a in x["at"]}
    seen: set[int] = set()
    for i, p in enumerate(answer["pictures"]):
        where = f"pictures[{i}]"
        if not re.fullmatch(r"\$[0-9A-F]{4}", p["at"]) or parse_hex(p["at"]) not in shapes:
            out.append(Finding("no_number", where, f"{p['at']}: no table of characters is there"))
            continue
        try:
            rows = cells(p)
        except ValueError as exc:
            out.append(
                Finding("schema", where, f"{exc}: a character is 7, 7v, 7h, 7vh, $9D40 or .")
            )
            continue
        used = {c[0] for row in rows for c in row if c is not None}
        within = {a: s for a in used for s, (e, _n) in shapes.items()
                  if s <= a <= e - HIGH and (a - s) % HIGH == 0}  # fmt: skip
        seen |= set(within.values())
        if not rows or not rows[0] or len({len(row) for row in rows}) != 1:
            out.append(Finding("schema", where, "rows of the same length, none empty"))
        elif len(rows[0]) > WIDEST:
            out.append(Finding("wide", where, f"at most {WIDEST} characters a row"))
        elif lost := sorted(used - set(within)):
            out.append(Finding("wrong_value", where, f"{hx(lost[0])}: no character of a table"))
        elif parse_hex(p["at"]) not in within.values():
            out.append(Finding("wrong_value", where, f"no character of the table at {p['at']}"))
        elif sum(c is not None for row in rows for c in row) < 2:  # noqa: PLR2004
            out.append(Finding("empty", where, "a picture has two characters or more"))
        out += caption(p, where)
    out += [Finding("not_answered", name, f"the characters at {hx(s)}: say in `pictures` which "
                    "make a picture together, or in `kept` why none do")
            for s, (_e, name) in sorted(shapes.items())
            if s not in seen and hx(s) not in told]  # fmt: skip
    return out


def caption(p: dict[str, Any], where: str) -> list[Finding]:
    """What is wrong with the words and the background of a picture."""
    out = []
    if not 0 <= p["back"] <= 3:  # noqa: PLR2004
        out.append(Finding("value", where, "`back` is the background's pixel value, 0 to 3"))
    if "\n" in p["what"] or p["what"].rstrip().endswith((".", ":")):
        out.append(Finding("schema", where, "`what`: a few words on one line, no full stop"))
    return out + [Finding("tool_word", f"{where}.what", f"{w!r} speaks of the tool")
                  for w in wording.tool_words(p["what"])]  # fmt: skip

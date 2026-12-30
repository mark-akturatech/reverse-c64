"""Pictures kept as rows of bytes in a table of the program's own (mountains, a wreck, a title): an
answer says what one is and how its rows lie (`strips` of `_program.values`), since a program may
keep the lowest line first or the bytes of a line from right to left. The source then shows it as
the screen does, above its rows, and each row's pixels the way round they are seen.
"""

from __future__ import annotations

import bisect
from collections.abc import Iterator
from typing import Any

from rc64.ai.overview import Finding
from rc64.analyze.util import hx, parse_hex
from rc64.values import pictures

Table = tuple[int, str, int, bool]  # end, name, bytes a row, multicolor


def of(facts: Any) -> dict[int, dict[str, Any]]:
    rec = (facts.semantics.get("_program") or {}).get("values") or {}
    return {parse_hex(x["at"]): x for x in rec.get("strips") or []}


def draw(read: Any, s: int, e: int, wide: int, multi: bool, p: dict[str, Any]) -> list[str]:
    turned = p.get("turned") or ""
    rows = [[read(b) for b in range(a, min(a + wide, e))] for a in range(s, e, wide)]
    return ["".join(pictures.line(v, multi, p["back"])
                    for v in (row[::-1] if "h" in turned else row)).rstrip()
            for row in (rows[::-1] if "v" in turned else rows)]  # fmt: skip


def above(r: Any, s: int, e: int, wide: int, multi: bool) -> str:
    """Put the picture of the table at `s` above it (through the renderer's comment lines for
    bytes, `strings`); how its rows are turned."""
    p = of(r.f).get(s)
    if p is None:
        return ""
    drawn = "\n".join(draw(r.img.read, s, e, wide, multi, p)).strip("\n").split("\n")
    text = "\n".join([f"// {p['what']}:", *(f"//   {t}".rstrip() for t in drawn)])
    had = r.strings.get(s)
    if had is None:
        bisect.insort(r.string_starts, s)
        r.strings[s] = text
    elif text not in had:
        r.strings[s] = f"{had}\n{text}"
    return str(p.get("turned") or "")


# ---- the question --------------------------------------------------------------------------------


def question(tables: dict[int, Table], read: Any) -> Iterator[str]:
    for s, (e, name, wide, multi) in sorted(tables.items()):
        yield from ("", f"{hx(s)} {name}: {(e - s) // wide} rows of {wide} bytes")
        yield from (f"    |{t}" for t in draw(read, s, e, wide, multi, {"back": 0}))


def check(answer: dict[str, Any], tables: dict[int, Table]) -> list[Finding]:
    out = []
    told = {a for x in answer["kept"] for a in x["at"]}
    seen: set[str] = set()
    for i, p in enumerate(answer["strips"]):
        where = f"strips[{i}]"
        if p["at"] not in {hx(s) for s in tables}:
            out.append(Finding("no_number", where, f"{p['at']}: no picture in rows is there"))
        if p["at"] in seen:
            out.append(Finding("twice", where, f"{p['at']} has a picture already"))
        seen.add(p["at"])
        out += pictures.caption(p, where)
    out += [Finding("not_answered", name, f"the picture at {hx(s)}: say in `strips` what it is and "
                    "how it lies, or in `kept` why it is none")
            for s, (_e, name, _w, _m) in sorted(tables.items())
            if hx(s) not in seen and hx(s) not in told]  # fmt: skip
    return out

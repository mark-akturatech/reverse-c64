"""Pictures the program keeps as plain bytes one behind the other (`drawn` of `_program.values`):
sprites without their empty lines, each as tall as it is, a platform of five bytes a line, a fire of
bitmap cells. Nothing in the bytes says where one ends and how wide it is; the routine that draws
them does, and so does the answer. The source then has a line of the picture to a line, or for
cells of eight bytes the whole picture above its cells.
"""

from __future__ import annotations

import bisect
import re
from collections.abc import Iterator
from itertools import pairwise
from typing import Any

from rc64.ai.overview import Finding
from rc64.analyze.util import hx, parse_hex
from rc64.values import pictures

Row = tuple[int, int, str, str]  # start, end, statement, what is said behind it
Table = tuple[int, str]  # end, name
CELL = 8  # bytes of a bitmap cell
SPRITE_LINE = 3
KINDS = ("bitmap", "sprites", "sprite")
SMALL, LARGE = 16, 2048  # a picture by its name alone has so many bytes; no whole screen
WIDEST = 16  # bytes a line
ABOUT = re.compile(r"_(?:offset|len|length|width|height|size|group|delay|init)s?(?:_list)?$")
BESIDE = 76  # columns of bytes and picture that fit on one line


def end(p: dict[str, Any]) -> int:
    return parse_hex(p["at"]) + int(p["bytes"])


def of(facts: Any) -> dict[int, dict[str, Any]]:
    rec = (facts.semantics.get("_program") or {}).get("values") or {}
    return {parse_hex(x["at"]): x for x in rec.get("drawn") or []}


def over(facts: Any, s: int, e: int) -> list[dict[str, Any]]:
    """The pictures in [s, e), one behind the other."""
    return [p for a, p in sorted(of(facts).items()) if s <= a and end(p) <= e]


def whole(facts: Any, s: int, e: int) -> bool:
    """[s, e) is such pictures and nothing else."""
    got = over(facts, s, e)
    return bool(got) and [parse_hex(p["at"]) for p in got] + [e] == [s, *map(end, got)]


def draw(read: Any, p: dict[str, Any]) -> list[str]:
    """The picture as the screen has it."""
    a, n, wide = parse_hex(p["at"]), int(p["bytes"]), int(p["wide"])
    multi = p.get("pixels") == "multicolor"
    if p["cells"]:
        rows = [
            [read(a + top + CELL * c + y) for c in range(wide) if top + CELL * c < n]
            for top in range(0, n, CELL * wide) for y in range(CELL)
        ]  # fmt: skip
    else:
        rows = [[read(x) for x in range(b, min(b + wide, a + n))] for b in range(a, a + n, wide)]
    return ["".join(pictures.line(v, multi, p["back"]) for v in row).rstrip() for row in rows]


def rows(r: Any, p: dict[str, Any]) -> Iterator[Row]:
    """The lines of the source; what does not fit beside them goes above (the renderer's comment
    lines for bytes, `strings`)."""
    from rc64.render import datafiles  # noqa: PLC0415

    read, a, e, wide = r.f.image.read, parse_hex(p["at"]), end(p), int(p["wide"])
    multi = p.get("pixels") == "multicolor"
    if p["cells"]:
        _above(r, a, p)
        for i, b in enumerate(range(a, e, CELL)):
            vals = ",".join(f"${read(x):02X}" for x in range(b, min(b + CELL, e)))
            at = f"row {i // wide + 1}, " if e - a > CELL * wide else ""
            yield b, min(b + CELL, e), f".byte {vals}", f"{at}cell {i % wide + 1}"
        return
    bits = wide <= SPRITE_LINE
    lines = []
    for b in range(a, e, wide):
        row = [read(x) for x in range(b, min(b + wide, e))]
        text = ".byte " + ",".join(f"%{v:08b}" if bits else f"${v:02X}" for v in row)
        lines.append((b, b + len(row), text, datafiles.picture(row, multi)))
    if any(len(text) + len(note) > BESIDE + len(".byte ") for _b, _e, text, note in lines):
        _above(r, a, p)
        yield from ((b, c, text, "") for b, c, text, _note in lines)
        return
    for b, c, text, note in lines:
        yield b, c, text, note + (f"   {p['what']}" if b == a else "")


def _above(r: Any, a: int, p: dict[str, Any]) -> None:
    shown = [f"// {p['what']}:", *(f"//   {t}".rstrip() for t in draw(r.f.image.read, p))]
    text, had = "\n".join(shown), r.strings.get(a)
    if had is None:
        bisect.insort(r.string_starts, a)
        r.strings[a] = text
    elif text not in had:
        r.strings[a] = f"{had}\n{text}"


# ---- the question --------------------------------------------------------------------------------


def asked(facts: Any, items: list[Any], labels: dict[int, str], others: set[int]
          ) -> dict[int, Table]:  # fmt: skip
    """The pictures the source has as plain bytes: settled as one, or called one by their name."""
    from rc64.render import graphics, settled, shapes  # noqa: PLC0415

    form = {it.obj.id: it.form for it in items if it.obj is not None and it.whole}
    out = {}
    for o in facts.of("object"):
        s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"]) or 0x10000
        name, kind = labels.get(s, hx(s)), settled.kind(facts.semantics, o.id, None)
        if o.data["class"] == "code" or s in others or not 1 < e - s <= LARGE:
            continue
        called = name.rpartition(".")[2].rpartition("__")[2]
        if shapes.VALUES.search(called) or ABOUT.search(called):
            continue  # (numbers about pictures)
        by_name = e - s >= SMALL and shapes.PICTURE.search(called)
        if kind not in KINDS and not (by_name and kind in (None, "table", "other")):
            continue
        if form.get(o.id) not in ("inline", graphics.FORM) and kind != "bitmap":
            continue
        if not any(facts.image.loaded(a) and facts.image.read(a) for a in range(s, e)):
            continue  # (space the program fills)
        if whole(facts, s, e) or graphics.kind(facts, o, name) is None:
            out[s] = e, name
    return out


def question(tables: dict[int, Table]) -> list[str]:
    if not tables:
        return []
    return ["", f"## Pictures written as plain bytes ({len(tables)}): say in `drawn` where each "
            "picture in them begins and how it lies, or in `kept` why it is none",
            *(f"- {hx(s)}-{hx(e - 1)} {name}, {e - s} bytes"
              for s, (e, name) in sorted(tables.items()))]  # fmt: skip


def missing(answer: dict[str, Any], tables: dict[int, Table]) -> list[int]:
    """The pictures that an answer from before they were asked about left as numbers."""
    if "drawn" in answer:
        return []
    return sorted({parse_hex(a) for k in answer["kept"] for a in k["at"] if a[:1] == "$"}
                  & set(tables))  # fmt: skip


def reopened(kept: list[dict[str, Any]], shown: list[int]) -> list[dict[str, Any]]:
    """`kept` of an earlier answer without these pictures."""
    left = {hx(a) for a in shown}
    return [{**k, "at": at} for k in kept if (at := [a for a in k["at"] if a not in left])]


def check(answer: dict[str, Any], d: Any, seen: dict[int, str]) -> list[Finding]:
    out = []
    held = [(parse_hex(o.data["start"]), parse_hex(o.data["end"]) or 0x10000)
            for o in d.facts.of("object") if o.data["class"] != "code"]  # fmt: skip
    told, others = {a for x in answer["kept"] for a in x["at"]}, set(seen)
    for i, p in enumerate(answer["drawn"]):
        where = f"drawn[{i}]"
        out += pictures.caption(p, where)
        a = parse_hex(p["at"]) if p["at"].startswith("$") else -1
        if not 0 < p["wide"] <= WIDEST or p["bytes"] < 1 or p["cells"] and p["bytes"] % CELL:
            out.append(Finding("value", where, f"`wide` is 1 to {WIDEST}, and cells have 8 bytes"))
            continue
        if not any(s <= a and end(p) <= e for s, e in held):
            out.append(Finding("no_number", where, f"{p['at']}: it does not lie in one table"))
            continue
        name = next((n for n, x in d.places.items() if a < x < end(p)), None)
        if name:
            out.append(Finding("label_inside", where, f"{name} begins at {hx(d.places[name])}"))
        for b in range(a, end(p)):
            if seen.setdefault(b, where) != where:
                out.append(Finding("twice", where, f"{hx(b)} is in {seen[b]} already"))
                break
    for s, (e, name) in sorted(d.drawn.items()):
        mine = sorted((parse_hex(p["at"]), end(p)) for p in answer["drawn"]
                      if p["at"][:1] == "$" and s <= parse_hex(p["at"]) < e)  # fmt: skip
        if not mine and hx(s) not in told and not others & set(range(s, e)):
            out.append(Finding("not_answered", name, f"the picture at {hx(s)}: say in `drawn` how "
                               "it lies, or in `kept` why it is none"))  # fmt: skip
        elif mine:
            gap = next((b for (_a, b), (c, _d) in pairwise([(s, s), *mine, (e, e)]) if b < c), None)
            if gap is not None:
                out.append(Finding("gap", name, f"no picture has the byte at {hx(gap)}: the table "
                                   f"goes to {hx(e - 1)}"))  # fmt: skip
    return out

"""Pictures kept as text have files of their own, beside the ones that are plain bytes: sprites the
program keeps in a form of its own or in one table, and characters. In a module they stand between
the code and hide it, and nobody looks for them there. Pictures of one kind that follow each other
in memory share a file, named after what they have in common.
"""

from __future__ import annotations

from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.render import forms, settled
from rc64.semantics import tables

FORM = "drawn"
SPRITE_ROWS = (3, 64)  # bytes an entry of a joined table of sprites has: a line, a shape
CHAR = 8
PLAIN = {
    "sprites",
    "sprite",
    "charset",
    "char",
    "chars",
    "list",
    "shape",
    "shapes",
    "width",
}  # says no more


def kind(facts: Any, o: Any, label: str) -> str | None:
    """`sprites`, `charset` or `shapes` for an object that is written as a picture, else None."""
    from rc64.render import shapes, sprite_records  # noqa: PLC0415
    from rc64.values import drawn, packed  # noqa: PLC0415

    s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"]) or 0x10000
    if o.data["class"] == "code" or not any(facts.image.read(a) for a in range(s, e)):
        return None  # (empty: space the program fills)
    said = settled.kind(facts.semantics, o.id, None)
    if (said == "charset" and e - s >= 2 * CHAR) or (
        said is None and shapes.is_characters(facts, o.id)
    ):
        return "charset"
    if (
        tables.is_joined(facts, o.id)
        and tables.width(facts, o.id) in SPRITE_ROWS
        and sprite_records.pictures(label)
    ):
        return "sprites"
    if packed.whole(facts, s, e):
        sizes = {(p["wide"], p["bytes"]) for p in packed.over(facts, s, e)}
        return "sprites" if sizes == {SPRITE_ROWS} else "shapes"
    if drawn.whole(facts, s, e):
        mine = drawn.over(facts, s, e)
        flat = all(p["wide"] == SPRITE_ROWS[0] and not p["cells"] for p in mine)
        return "sprites" if flat and said in ("sprites", "sprite") else "shapes"
    # a picture in rows of the program's own (patterns for an edge stay with what draws them)
    shown = shapes.lines(facts, o.id, s, e) is not None and hx(s) not in _no_picture(facts)
    return "shapes" if shown else None


def _no_picture(facts: Any) -> set[str]:
    rec = (facts.semantics.get("_program") or {}).get("values") or {}
    return {at for x in rec.get("kept") or [] for at in x["at"]}


def own_files(facts: Any, items: list[Any], names: dict[int, str], resources: str) -> None:
    """Give the pictures in the plan `items` their files."""
    from rc64.values import drawn  # noqa: PLC0415

    pins = [(parse_hex(p.data["start"]), parse_hex(p.data["end"]) or 0x10000)
            for p in facts.of("pin")]  # fmt: skip
    found: list[tuple[str, list[Any]]] = []
    for it in items:
        if it.form == "sprites":
            what: str | None = "sprites"
        elif it.whole and (
            it.form == "inline"
            or (
                it.form == "binary"
                and (
                    forms.few_characters(it.obj, facts.semantics)
                    or drawn.whole(facts, it.start, it.end)
                )
            )  # fmt: skip
        ):
            what = kind(facts, it.obj, names.get(it.start, ""))
        else:
            what = None
        if what is None:
            continue
        if it.form != "sprites":
            it.form, it.container, it.cls = FORM, resources, "data"
        last = found[-1][1][-1] if found and found[-1][0] == what else None
        if last is not None and last.end == it.start and _pin(pins, last) == _pin(pins, it):
            found[-1][1].append(it)
        else:
            found.append((what, [it]))
    mine = {id(it) for _what, group in found for it in group}
    taken = {it.file for it in items if id(it) not in mine}
    for what, group in found:
        stem, n = _stem(group, names, what), 2
        file = f"src/data/{stem}.asm"
        while file in taken:
            file, n = f"src/data/{stem}_{n}.asm", n + 1
        taken.add(file)
        for it in group:
            it.file = file


def _pin(pins: list[tuple[int, int]], it: Any) -> tuple[int, int] | None:
    """What keeps the item at its address: a file does not go on behind the end of that."""
    return next(((s, e) for s, e in pins if s < it.end and it.start < e), None)


def title(it: Any) -> str:
    """What the head of the item's file says."""
    if it.form != FORM:
        return str(it.form)
    return (
        "characters" if "/charset" in it.file else "shapes" if "/shapes" in it.file else "sprites"
    )


def _stem(group: list[Any], names: dict[int, str], what: str) -> str:
    """The label of one picture; of several, the words all of them have."""
    labels = [names.get(it.start) or f"d_{hx(it.start)[1:].lower()}" for it in group]
    if len(labels) == 1:
        one = labels[0]
        return one if group[0].form != FORM else f"{what}_{one.split('__')[-1]}"
    words = [x.split("__")[-1].split("_") for x in labels]
    same = [w for w in words[0] if w not in PLAIN and all(w in x for x in words[1:])]
    return "_".join(dict.fromkeys([what, *same]))

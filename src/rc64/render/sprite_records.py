"""Sprites kept as records: a few bytes that say where the picture goes and how long it is, then the
picture with its empty lines left out. An answer joins the two into one table of three bytes a row
(`semantics.tables`), and as plain numbers nobody sees the shape: its lines are written in binary
with the picture beside them, as every other sprite's are.

The analysis knows the picture of a record that was on the screen in a run; the records beside it
that never were are written like it.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator
from typing import Any

from rc64.analyze.util import parse_hex
from rc64.kickexpr import Function
from rc64.render import addresses, datafiles, shapes
from rc64.semantics import tables

LINE, FRAME = 3, 64
BANK, SHAPE = 0x4000, 0x40
SHAPES = re.compile(r"(?:SPRITE_)?SHAPE_")  # what the shapes' numbers are called (`rc64.values`)
CALL = "sprite_shape"  # `sprite_shape(119)`: where the VIC finds the shape with that number
SPRITE = re.compile(r"(?:^|_)(?:sprite|spr)s?(?:_|$)")
VALUES = re.compile(
    r"_(?:end|colou?r|shape|frame|ptr|pos|x|y|lo|hi|index|idx)s?_list$"
)  # about sprites

Row = tuple[int, int, str, str]  # start, end, statement, remark


def rows(r: Any, oid: str, s: int, e: int) -> Iterator[Row]:
    """The rows of the joined table `oid`."""
    if _whole(r, oid, s, e) or shape(r, oid, s, e):
        mode = _mode(r.f, oid, s, e)
        for i, a in enumerate(range(s, e, FRAME)):
            yield from datafiles.sprite_frame(r.img.read, a, min(a + FRAME, e), i, s, mode)
        return
    head = _head(r, oid, s, e)
    if head is None:
        yield from shapes.table(r, oid, s, e)
        return
    at, mode = s + head[0], head[1]
    yield from _place(r, s, at, e)
    whole = at + (e - at) // LINE * LINE
    if whole > at:
        for a, b, text, note in datafiles.sprite_frame(r.img.read, at, whole, 0, at, mode):
            yield a, b, text, note.split("   frame ")[0]
    if whole < e:  # (the empty end of the last line is left out as well)
        vals = [r.img.read(a) for a in range(whole, e)]
        yield whole, e, ".byte " + ",".join(f"%{v:08b}" for v in vals), \
            datafiles.picture(vals, mode == "multicolour")  # fmt: skip


def write(r: Any, out: Any, file: str, oid: str, s: int, e: int) -> None:
    for a, b, text, note in rows(r, oid, s, e):
        r.label_line(out, file, a)
        r.line(out, file, text, a, b, oid, note)


def pictures(label: str) -> bool:
    """The name is a sprite's (or several sprites'), not that of values about them."""
    name = label.rpartition(".")[2]
    if name.startswith("snd__"):
        return False
    return bool(SPRITE.search(name)) and not VALUES.search(name)


def _whole(r: Any, oid: str, s: int, e: int) -> bool:
    """A joined table of whole sprites, a sprite an entry."""
    name = str(r.names().get(s) or "").rpartition(".")[2]
    return (
        not (r.packet or r.flat)
        and tables.width(r.f, oid) == FRAME
        and pictures(name)
        and not addresses.within(r.f, s, e)
    )


def shape(r: Any, oid: str, s: int, e: int) -> bool:
    """One named sprite, kept as the bytes it is: nothing in the program shows it, so the analysis
    knows no picture there, and only its name says that it is one."""
    name = str(r.names().get(s) or "").rpartition(".")[2]
    return (
        not (r.packet or r.flat)
        and 0 < e - s <= FRAME
        and s % FRAME == 0
        and pictures(name)
        and not any(s < a < e for a in r.internal)
        and not addresses.within(r.f, s, e)
    )


def _mode(facts: Any, oid: str, s: int, e: int) -> str:
    """How the sprites of the table are shown: as a run showed them where they lie, else as the
    table's own header says (a program may copy them before it shows them)."""
    for d in facts.of("display_use"):
        if d.data["what"] == "sprites" and s <= parse_hex(d.data["start"]) < e:
            seen = str((d.data.get("readings") or [{}])[0].get("mode") or "unknown")
            if seen != "unknown":
                return seen
    rec = facts.semantics.get(oid) or {}
    said = " ".join(str(rec.get(k) or "") for k in ("purpose", "header", "section_header"))
    return shapes.MULTI if re.search(r"multicolou?r", said, re.I) else agreed(facts) or "hires"


def agreed(facts: Any) -> str | None:
    """The one mode all the sprites have that a run showed: those no run met are like them."""
    got = {str(x.get("mode")) for d in facts.of("display_use") if d.data["what"] == "sprites"
           for x in d.data.get("readings") or []} - {"unknown", "None"}  # fmt: skip
    return got.pop() if len(got) == 1 else None


def _place(r: Any, s: int, at: int, e: int) -> Iterator[Row]:
    """The bytes before the picture. Three that give the address it is copied to and its length
    say so: the shape by its number, as the VIC counts them, and the line in it."""
    to, n = r.img.read(s) | r.img.read(s + 1) << 8, r.img.read(s + 2)
    banks = {parse_hex(b.data["bank"]) for b in r.f.of("vic_layout_fact") if b.data.get("bank")}
    bank = to // BANK * BANK
    if at - s != LINE or n != e - at or bank not in banks or r.packet:
        if at > s:
            for a, b, text in addresses.table(r, s, at, LINE):
                yield a, b, text, ""
        return
    shape, off = divmod(to - bank, SHAPE)
    row, col = divmod(off, LINE)
    r.functions[CALL] = Function(CALL, ("number",), f"${bank:04x} + number * {SHAPE}")
    more = (f"+{row}*{LINE}" if row else "") + (f"+{col}" if col else "")
    names = [n for n, v in (r.constants.values if r.constants else {}).items()
             if v == shape and SHAPES.match(n)]  # fmt: skip
    note = f"goes to line {row} of the shape" if row else ""
    yield s, s + 2, f".word {CALL}({names[0] if len(names) == 1 else shape}){more}", note
    yield s + 2, at, f".byte {n}", "bytes of the picture"


def modes(r: Any, oid: str) -> list[dict[str, Any]]:
    """The layout rows of an object, a sprite's in the mode a run showed it in where the code did
    not say."""
    shown = next(
        (
            str(p.data.get("mode"))
            for p in r.f.of("preview")
            if p.data["object"] == oid and p.data.get("generator") == "sprites"
        ),
        "unknown",
    )
    if shown == "unknown" and not (r.packet or r.flat):
        shown = agreed(r.f) or shown
    return [{**x, "mode": shown} if x["format"] == "sprite" and x.get("mode") == "unknown" else x
            for x in r.layouts[oid].rows]  # fmt: skip


def _head(r: Any, oid: str, s: int, e: int) -> tuple[int, str] | None:
    """(bytes before the picture, its mode) of a sprite record, or None."""
    name = str(r.names().get(s) or "").rpartition(".")[2]
    if tables.width(r.f, oid) != LINE or not pictures(name):
        return None
    if e - s <= LINE or addresses.within(r.f, s, e):
        return None
    known = _known(r.f)
    got = known.get(oid)
    if got is None and known:  # (as most of the others are)
        got = Counter(known.values()).most_common(1)[0][0]
    return got if got is not None and e - s > got[0] else None


def _known(facts: Any) -> dict[str, tuple[int, str]]:
    """Joined table -> (where the sprite in it begins, its mode), for those a run showed."""
    if "sprite_records" not in facts.memo:
        out: dict[str, tuple[int, str]] = {}
        spans = [(o.id, parse_hex(o.data["start"]), parse_hex(o.data["end"]) or 0x10000)
                 for o in facts.of("object") if tables.width(facts, o.id) == LINE]  # fmt: skip
        for d in facts.of("display_use"):
            if d.data["what"] != "sprites" or d.data.get("width") != LINE:
                continue
            at = parse_hex(d.data["start"])
            for oid, s, e in spans:
                if s <= at < e and at - s < LINE * 2:
                    seen = d.data.get("readings") or [{}]
                    out[oid] = at - s, str(seen[0].get("mode", "unknown"))
        facts.memo["sprite_records"] = out
    got: dict[str, tuple[int, str]] = facts.memo["sprite_records"]
    return got

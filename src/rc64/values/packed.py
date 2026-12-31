"""Pictures the program keeps short and unpacks (`packed` of `_program.values`): each begins with a
byte that counts the empty bytes at its top, and the bytes behind them follow. An answer says where
each begins, how many empty bytes it stands for and what it shows; the source then has it line by
line, one line of the picture to a line, as if it were whole.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from rc64.ai.overview import Finding
from rc64.analyze.util import hx, parse_hex

Row = tuple[int, int, str, str]  # start, end, statement, what is said behind it


def end(p: dict[str, Any]) -> int:
    return parse_hex(p["at"]) + 1 + int(p["bytes"]) - int(p["empty"])


def of(facts: Any) -> dict[int, dict[str, Any]]:
    rec = (facts.semantics.get("_program") or {}).get("values") or {}
    return {parse_hex(x["at"]): x for x in rec.get("packed") or []}


def over(facts: Any, s: int, e: int) -> list[dict[str, Any]]:
    """The packed pictures in [s, e), one behind the other."""
    return [p for a, p in sorted(of(facts).items()) if s <= a and end(p) <= e]


def whole(facts: Any, s: int, e: int) -> bool:
    """[s, e) is packed pictures and nothing else."""
    at = s
    for p in over(facts, s, e):
        if parse_hex(p["at"]) != at:
            return False
        at = end(p)
    return s < at == e


def rows(read: Any, p: dict[str, Any]) -> Iterator[Row]:
    from rc64.render import datafiles  # noqa: PLC0415

    a, wide = parse_hex(p["at"]), int(p["wide"])
    empty, total = int(p["empty"]), int(p["bytes"])
    multi = p.get("pixels") == "multicolor"
    lines = empty // wide
    yield a, a + 1, f".byte {read(a)}", f"{p['what']}: {empty} empty bytes, then"
    a, at = a + 1, empty
    while at < total:
        n = min(wide - at % wide, total - at)
        vals = [read(a + i) for i in range(n)]
        if total - at < wide and at % wide == 0:  # (a sprite's last byte is no part of it)
            yield a, a + n, ".byte " + ", ".join(str(v) for v in vals), ""
        else:
            seen = [0] * (at % wide) + vals
            yield a, a + n, ".byte " + ", ".join(f"%{v:08b}" for v in vals), datafiles.picture(
                seen, multi)  # fmt: skip
        a, at = a + n, at + n
    assert lines * wide <= empty


def check(answer: dict[str, Any], d: Any, seen: dict[int, str]) -> list[Finding]:
    out = []
    held = [(parse_hex(o.data["start"]), parse_hex(o.data["end"])) for o in d.facts.of("object")
            if o.data["class"] == "data"]  # fmt: skip
    for i, p in enumerate(answer["packed"]):
        where = f"packed[{i}]"
        if not 0 < p["wide"] <= 8 or not 0 <= p["empty"] < p["bytes"] <= 512:
            out.append(Finding("value", where, "`empty` is less than `bytes`, `wide` 1 to 8"))
            continue
        a = parse_hex(p["at"]) if p["at"].startswith("$") else -1
        if not any(s <= a and end(p) <= e for s, e in held):
            out.append(Finding("no_number", where, f"{p['at']}: it does not lie in one table"))
            continue
        if not p["what"].strip() or "\n" in p["what"]:
            out.append(Finding("empty", where, "`what`: a few words, as in a caption"))
        count = d.facts.image.read(a)
        if abs(count - p["empty"]) > 1:
            out.append(Finding("wrong_value", where, f"{p['at']} holds {count}, which counts no "
                               f"{p['empty']} empty bytes"))  # fmt: skip
        if name := next((n for n, x in d.places.items() if a < x < end(p)), None):
            out.append(Finding("label_inside", where, f"{name} begins at {hx(d.places[name])}"))
        for b in range(a, end(p)):
            if seen.setdefault(b, where) != where:
                out.append(Finding("twice", where, f"{hx(b)} is in {seen[b]} already"))
                break
    return out

"""The memory outside the program that its code reaches through an index or a pointer: screens,
sprite blocks, characters copied to RAM, tables with a place per object.

A single cell out there has a name of its own (`cell_profile`). An area is named by its first
byte, and every other address in it is written from that name (`data__title_sprites+$0100`): a
reader never meets a bare address. An address belongs to the area of
- the screen it lies in, when the program shows that screen and keeps no variables there;
- the copy it is the source or target of, with the copies and page-wise fills that touch it;
- the address one below, when the same routine uses both with one index (entry N and N+1).
Every other address begins an area of its own. From the facts alone; no model.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass
from typing import Any

from rc64.analyze.data import io_view
from rc64.analyze.util import parse_hex
from rc64.facts import Facts

INDEXED = ("abx", "aby")
SCREEN = 0x400
COLUMNS, ROWS = 40, 25
FIRST = 0x100  # the zero page has names of its own
VARIABLE = ("steps", "tests")  # of a cell's profile: no place on a screen
Span = tuple[int, int]


@dataclass(frozen=True)
class Area:
    start: int
    places: tuple[int, ...]  # the addresses the code names in it
    sites: tuple[int, ...]  # the instructions that do
    end: int | None  # behind its last byte, when a copy or a screen says so
    screen: bool = False


def read(facts: Facts) -> list[Area]:
    if "areas" not in facts.memo:
        facts.memo["areas"] = _read(facts)
    out: list[Area] = facts.memo["areas"]
    return out


def distances(facts: Facts) -> dict[int, tuple[int, str]]:
    """Address -> (its area's first byte, how the source writes the distance): in a screen by its
    rows of 40 characters (`22*40+6`)."""
    return {p: (a.start, _distance(a, p)) for a in read(facts) for p in a.places if p != a.start}


def _distance(a: Area, p: int) -> str:
    row, col = divmod(p - a.start, COLUMNS)
    said = f"{row}*{COLUMNS}" + (f"+{col}" if col else "")
    return said if a.screen and row and row < ROWS else str(p - a.start)


def place(facts: Facts, p: int) -> tuple[int, str] | None:
    """The same for any address inside an area whose end is known, also one no operand names."""
    for a in read(facts):
        if a.end is not None and a.start < p < a.end:
            return a.start, _distance(a, p)
    return None


def at(facts: Facts, cell: int) -> Area | None:
    return next((a for a in read(facts) if a.start == cell), None)


def _outside(facts: Facts) -> Any:
    objs = sorted((parse_hex(o.data["start"]), parse_hex(o.data["end"]) or 0x10000)
                  for o in facts.of("object"))  # fmt: skip
    known = {parse_hex(r.data["addr"]) for r in facts.of("label") if r.data.get("tier") == "kb"}

    def outside(a: int) -> bool:
        i = bisect.bisect_right(objs, (a, 0x10000)) - 1
        held = i >= 0 and objs[i][0] <= a < objs[i][1]
        return a >= FIRST and not held and not io_view.in_io(a) and a not in known

    return outside


def _named(facts: Facts, outside: Any) -> dict[int, list[dict[str, Any]]]:
    """Address -> the uses that name it: indexed operands, and halves of it as constants."""
    from rc64.render import bases  # noqa: PLC0415

    moved = bases.operands(facts)
    code = sorted((parse_hex(o.data["start"]), parse_hex(o.data["end"]) or 0x10000)
                  for o in facts.of("object") if o.data["class"] == "code")  # fmt: skip
    out: dict[int, list[dict[str, Any]]] = {}
    for x in facts.of("xref"):
        d = x.data
        if d["mode"] not in INDEXED or not d.get("base") or parse_hex(d["site"]) in moved:
            continue
        site, a = parse_hex(d["site"]), parse_hex(d["base"])
        i = bisect.bisect_right(code, (site, 0x10000)) - 1
        if i >= 0 and code[i][0] <= site < code[i][1] and outside(a):
            out.setdefault(a, []).append(d)
    for link in facts.of("imm_link"):
        a = parse_hex(link.data["target"])
        if not link.data.get("io") and outside(a):
            out.setdefault(a, []).append({"site": link.data["site"], "index": None})
    return out


def _screens(facts: Facts, named: dict[int, Any]) -> list[Span]:
    variables = {parse_hex(p.data["cell"]) for p in facts.of("cell_profile")
                 if any(p.data.get(k) for k in VARIABLE)}  # fmt: skip
    out = set()
    for v in facts.of("vic_layout_fact"):
        s = parse_hex(v.data["screen"]) if v.data.get("screen") else 0
        here = range(s, s + SCREEN - 24)
        if (s >= FIRST and not v.data.get("seed") and not v.data.get("bitmap_mode")
                and any(a in here for a in named)
                and not any(c in here for c in variables)):  # fmt: skip
            out.add((s, s + SCREEN))
    return sorted(out)


def _spans(facts: Facts, named: dict[int, Any], outside: Any) -> list[Span]:
    spans = _screens(facts, named)
    for c in facts.of("copy"):
        for side in ("src", "dst"):
            s, e = parse_hex(c.data[side]), parse_hex(c.data[f"{side}_end"]) or 0x10000
            if outside(s) and outside(e - 1):
                spans.append((s, e))
    # (a fill clears whatever lies there, except where one loop fills page after page)
    block = {a: b.data["start"] for b in facts.of("block") for a in b.data["ins"]}
    fills = sorted((parse_hex(f.data["start"]), parse_hex(f.data["end"]) or 0x10000,
                    block.get(f.data["sites"][0])) for f in facts.of("fill"))  # fmt: skip
    for (s, e, b), (s2, e2, b2) in zip(fills, fills[1:], strict=False):
        if e == s2 and b is not None and b == b2 and outside(s) and outside(e2 - 1):
            spans.append((s, e2))
    out: list[list[int]] = []
    for s, e in sorted(spans):
        if out and s < out[-1][1]:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [(s, e) for s, e in out]


def _read(facts: Facts) -> list[Area]:
    outside = _outside(facts)
    named = _named(facts, outside)
    spans = _spans(facts, named, outside)
    owner: dict[str, set[str]] = {}
    blocks = {b.data["start"]: b.data["ins"] for b in facts.of("block")}
    for r in facts.of("routine"):
        for b in r.data["blocks"]:
            for a in blocks.get(b, []):
                owner.setdefault(a, set()).add(r.id)

    def users(a: int) -> set[tuple[str, str]]:
        return {(r, str(d["index"])) for d in named[a] if d.get("index")
                for r in owner.get(d["site"], ())}  # fmt: skip

    first: dict[int, int] = {}
    end: dict[int, int] = {}
    for a in sorted(named):
        i = bisect.bisect_right(spans, (a, 0x10000)) - 1
        if i >= 0 and spans[i][0] <= a < spans[i][1]:
            first[a] = spans[i][0]
            end[spans[i][0]] = spans[i][1]
        elif a - 1 in named and users(a) & users(a - 1):
            first[a] = first[a - 1]
        else:
            first[a] = a
    got: dict[int, list[int]] = {}
    for a, s in first.items():
        got.setdefault(s, []).append(a)
    shown = {s for s, _e in _screens(facts, named)}
    out = []
    for s, ps in sorted(got.items()):
        sites = {parse_hex(d["site"]) for p in ps for d in named[p]}
        out.append(Area(s, tuple(ps), tuple(sorted(sites)), end.get(s), s in shown))
    return out

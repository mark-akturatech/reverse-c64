"""The one reader of the splitters' records for the output side.

The source tree, the assets and the docs get layouts, preview parameters and tunes from here
and nowhere else, so a change in how the splitters record them touches this module only. A
layout whose rows do not sum to its object's extent is reported and never used.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts

Row = dict[str, Any]


@dataclass(frozen=True)
class Layout:
    object: str
    rows: tuple[Row, ...]
    source: str  # the split record the rows come from, "none" for fill-only rows
    authority: str

    @property
    def described(self) -> bool:
        return self.source != "none"

    def has(self, fmt: str) -> bool:
        return any(r["format"] == fmt for r in self.rows)


@dataclass(frozen=True)
class Tune:
    label_at: int
    start: int
    end: int
    init: int
    play: int
    player: str


@dataclass
class Splits:
    layouts: dict[str, Layout] = field(default_factory=dict)
    previews: dict[str, dict[str, Any]] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)  # layouts that were not used, and why


def rows_sum(rows: Any) -> int:
    return sum(int(r["bytes"]) * int(r.get("repeat", 1)) for r in rows)


def read(facts: Facts) -> Splits:
    out = Splits()
    extent = {
        o.id: parse_hex(o.data["end"]) - parse_hex(o.data["start"]) for o in facts.of("object")
    }
    for r in facts.of("layout"):
        oid = r.data["object"]
        rows = r.data.get("rows") or []
        total = rows_sum(rows)
        if oid not in extent or total != extent[oid]:
            out.problems.append(
                f"{oid}: layout rows sum to {total} bytes, the object has {extent.get(oid)}"
            )
            continue
        out.layouts[oid] = Layout(oid, tuple(rows), str(r.data.get("source", "none")), r.authority)
    for p in facts.of("preview"):
        out.previews[p.data["object"]] = p.data
    return out


def tunes(facts: Facts) -> list[Tune]:
    """Known-player tunes: the hull of a player's signature match and the pieces its template
    found, with the entry addresses the match gives."""
    out = []
    pieces = facts.of("piece.music")
    for m in facts.of("signature_match"):
        ent = m.data.get("entries") or {}
        if m.data.get("family") != "player" or "init" not in ent or "play" not in ent:
            continue
        mine = [p for p in pieces if m.id in p.supports]
        if not mine:
            continue
        lo = min([parse_hex(m.data["start"]), *(parse_hex(p.data["start"]) for p in mine)])
        hi = max([parse_hex(m.data["end"]), *(parse_hex(p.data["end"]) for p in mine)])
        if all(facts.image.loaded(a) for a in range(lo, hi)):
            out.append(
                Tune(
                    lo, lo, hi, parse_hex(ent["init"]), parse_hex(ent["play"]), str(m.data["name"])
                )
            )
    return out


def describe(t: Tune) -> str:
    return f"{t.player} {hx(t.start)}-{hx(t.end - 1)}, init {hx(t.init)}, play {hx(t.play)}"

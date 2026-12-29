"""How much of an entry is sent: `omit`, `card` or `full`.

The base depth comes from the record alone: `full`-eligible when it has a direction bit table,
a note with `when` tags or a write that is not a plain store; `card` otherwise; `omit` when the
core sheet covers the entry in full. The use then picks within it (a decoded write or a matching
tag gives `full`, a passing read a `card`) and the profile's ceiling caps the result.
"""

from __future__ import annotations

from typing import Any

from .normalise import Rec, Use

ORDER = {"omit": 0, "card": 1, "full": 2}
MACHINE = ("pal", "ntsc", "chip:")  # tags no fact decides: they never match by themselves


def deeper(a: str, b: str) -> str:
    return a if ORDER[a] >= ORDER[b] else b


def shallower(a: str, b: str) -> str:
    return a if ORDER[a] <= ORDER[b] else b


def notes(rec: Rec, name: str) -> list[dict[str, Any]]:
    return [n for n in rec.get(name) or [] if isinstance(n, dict) and "text" in n]


def use_tags(note: dict[str, Any]) -> set[str]:
    return {w for w in note.get("when") or [] if not w.startswith(MACHINE)}


def matches(note: dict[str, Any], uses: list[Use]) -> bool:
    want = use_tags(note)
    return bool(want) and any(want <= u.tags() for u in uses)


def base(rec: Rec, entry_id: str, covered: frozenset[str]) -> tuple[str, list[str]]:
    """(base depth, reasons for the trace)."""
    if entry_id in covered:
        return "omit", ["omit: the core sheet covers it in full"]
    why = []
    if rec.get("bits_write") or rec.get("bits_read"):
        why.append("bit table")
    tagged = [n for f in ("gotchas", "timing") for n in notes(rec, f) if use_tags(n)]
    if tagged:
        why.append("tagged notes")
    if rec.get("write_mode") not in (None, "plain"):
        why.append(f"write mode {rec['write_mode']}")
    if why:
        return "full", ["full-eligible: " + ", ".join(why)]
    reasons = ["card: no bit table, no tagged note"]
    if rec.get("gotchas"):
        reasons.append("no tagged gotchas")
    return "card", reasons


def by_use(rec: Rec, uses: list[Use]) -> tuple[str, list[str]]:
    """The depth the uses ask for, of a `full`-eligible entry."""
    if any(u.access in ("call", "jump") for u in uses):
        return "full", ["full: a ROM entry point is called"]
    if rec.get("bits_write") and any(u.decoded or u.values for u in uses if "write" in u.tags()):
        return "full", ["full: written with a decoded value"]
    hit = [n for f in ("gotchas", "timing") for n in notes(rec, f) if matches(n, uses)]
    if hit:
        return "full", [f"full: {len(hit)} tagged notes match the use"]
    if any(u.timing for u in uses) and rec.get("timing"):
        return "full", ["full: a timing trigger"]
    return "card", ["card: no decoded write and no tag matches"]

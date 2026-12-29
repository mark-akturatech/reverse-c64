"""Routine shapes for the routine library and how a routine matches an entry.

A routine's shape here is the `routine_shapes` listing (operands outside the routine masked,
immediates kept, in-routine targets relative to the entry) seen four ways: its hash (the
`routine_shape` fact's), the hash with immediates masked too, the hashes of its four-instruction
windows and its callees' hashes in call order. None of them holds a byte or an operand.

Grades, strongest first: `exact` (same hash, same callee hashes), `shape` (same hash, callees
differ), `near` (no equal hash; lengths within a quarter, both at least `NEAR_MIN` instructions,
at least `NEAR_SHARE` of the windows shared, windows read with immediates masked and
in-routine targets as a direction only). Shapes under `MIN_LENGTH` instructions never match:
`lda #0; sta *; rts` is in every program. The thresholds were read off galaga_1888 and
gypsy_juggler against paperplanes_1888.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any

from rc64.ai import routine_queue
from rc64.analyze.finish.routine_shapes import shape_hash, shape_listing
from rc64.facts import Facts

WINDOW = 4
MIN_LENGTH = 4
NEAR_MIN = 12
NEAR_SHARE = 0.6
NEAR_RATIO = 0.75
GRADES = ("exact", "shape", "near")
IMM = re.compile(r"#[0-9a-f]{2}\b")
TARGET = re.compile(r"@([+-])\d+")


@dataclass(frozen=True)
class Shape:
    routine: str
    hash: str
    loose: str
    length: int
    windows: frozenset[str]
    callees: tuple[str, ...]


@dataclass(frozen=True)
class Lead:
    entry: dict[str, Any]
    grade: str
    share: float  # windows shared (1.0 for exact and shape)
    also: tuple[str, ...] = ()  # the other labels of the same code in that program (a family)

    @property
    def id(self) -> str:
        return str(self.entry["id"])


def windows(lines: list[str]) -> frozenset[str]:
    """Hashes of each run of `WINDOW` instructions, with immediates masked and in-routine targets
    reduced to their direction: one instruction added moves every later offset, and a pointer
    loaded as two immediates differs between programs, but neither changes what the code does."""
    lines = [TARGET.sub(lambda m: "@" + m.group(1), IMM.sub("#?", x)) for x in lines]
    n = max(1, len(lines) - WINDOW + 1)
    return frozenset(
        hashlib.sha1("\n".join(lines[i : i + WINDOW]).encode()).hexdigest()[:8] for i in range(n)
    )


def shapes(facts: Facts) -> dict[str, Shape]:
    """Every routine's shape, once per facts object."""
    if "library_shapes" not in facts.memo:
        facts.memo["library_shapes"] = _shapes(facts)
    got: dict[str, Shape] = facts.memo["library_shapes"]
    return got


def _shapes(facts: Facts) -> dict[str, Shape]:
    blocks = {b.data["start"]: b.data for b in facts.of("block")}
    ins = {i.data["addr"]: i.data for i in facts.of("ins")}
    recs = {r.id: r.data for r in facts.of("routine")}
    lines = {rid: shape_listing(d, blocks, ins) for rid, d in recs.items()}
    hashes = {rid: shape_hash(ls) for rid, ls in lines.items()}
    out = {}
    for rid, ls in lines.items():
        cs = tuple(hashes[c] for c in routine_queue.callees(recs[rid], set(recs)) if c != rid)
        loose = shape_hash([IMM.sub("#?", x) for x in ls])
        out[rid] = Shape(rid, hashes[rid], loose, len(ls), windows(ls), cs)
    return out


class Index:
    """A library's active entries by hash and by length, for matching many routines."""

    def __init__(self, entries: list[dict[str, Any]]) -> None:
        self.by_hash: dict[str, list[dict[str, Any]]] = {}
        self.long: list[tuple[dict[str, Any], frozenset[str]]] = []
        for e in entries:
            if e.get("status") != "active" or int(e["length"]) < MIN_LENGTH:
                continue
            self.by_hash.setdefault(e["shape"], []).append(e)
            if int(e["length"]) >= NEAR_MIN:
                self.long.append((e, frozenset(e["windows"])))

    def match(self, s: Shape, program: str) -> list[Lead]:
        """The leads for shape `s` from programs other than `program`, strongest first."""
        if s.length < MIN_LENGTH:
            return []
        out: list[Lead] = []
        for e in self.by_hash.get(s.hash, []):
            if e["source"]["program"] == program:
                continue
            grade = "exact" if tuple(e.get("callees", [])) == s.callees else "shape"
            out.append(Lead(e, grade, 1.0))
        if not out and s.length >= NEAR_MIN:
            for e, ws in self.long:
                if e["source"]["program"] == program:
                    continue
                n = int(e["length"])
                if min(n, s.length) < NEAR_RATIO * max(n, s.length):
                    continue
                share = len(ws & s.windows) / len(ws | s.windows)
                if share >= NEAR_SHARE:
                    out.append(Lead(e, "near", round(share, 2)))
        out.sort(key=lambda x: (_disputed(x.entry), GRADES.index(x.grade), -x.share, x.id))
        keep: list[Lead] = []
        first: dict[tuple[str, str], int] = {}
        for x in out:  # (copies in one program, constants aside, are one lead with their names)
            k = (x.entry["source"]["program"], x.entry["loose"])
            if k not in first:
                first[k] = len(keep)
                keep.append(x)
            elif x.entry.get("label") != keep[first[k]].entry.get("label"):
                y = keep[first[k]]
                keep[first[k]] = Lead(y.entry, y.grade, y.share, (*y.also, str(x.entry["label"])))
        return keep


def votes(entry: dict[str, Any]) -> tuple[int, int]:
    vs = entry.get("votes", [])
    return (sum(v["vote"] == "agree" for v in vs), sum(v["vote"] == "dispute" for v in vs))


def _disputed(entry: dict[str, Any]) -> bool:
    agree, dispute = votes(entry)
    return dispute > agree

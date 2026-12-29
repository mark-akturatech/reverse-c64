"""The `routine_shapes` pass: a hash of each routine's normalised listing, and the families of
routines that share one.

The listing is the routine's own blocks in address order, one line per instruction: mnemonic,
mode and operand. Immediates are kept, since two routines that differ in a constant usually do
different things. An operand inside the routine's own ranges (a branch target included) is
written relative to the entry; every other operand is masked, since copies of one routine for
each player or sprite differ only there. No names or meaning.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.util import parse_hex
from rc64.store.records import Record, weakest

NO_OPERAND = ("imp", "acc")


def _operand(i: dict[str, Any], entry: int, inside: list[tuple[int, int]]) -> str:
    mode = i["mode"]
    if mode in NO_OPERAND:
        return ""
    op = int(i.get("op") or 0)
    if mode == "imm":
        return f"#{op:02x}"
    target = op
    if mode == "rel":
        target = parse_hex(i["addr"]) + int(i["len"]) + (op - 0x100 if op >= 0x80 else op)
    if any(s <= target < e for s, e in inside):
        return f"@{target - entry:+d}"
    return "*"


def shape_listing(
    routine: dict[str, Any], blocks: dict[str, dict[str, Any]], ins: dict[str, dict[str, Any]]
) -> list[str]:
    """The normalised listing of a routine: its own blocks in address order."""
    entry = parse_hex(routine["entry"])
    inside = [(parse_hex(s), parse_hex(e)) for s, e in routine["ranges"]]
    lines = []
    for b in sorted(routine["blocks"], key=parse_hex):
        for a in blocks[b]["ins"] if b in blocks else []:
            i = ins.get(a)
            if i is None:
                continue
            lines.append(f"{i['mn']} {i['mode']} {_operand(i, entry, inside)}".rstrip())
    return lines


def shape_hash(lines: list[str]) -> str:
    return hashlib.sha1("\n".join(lines).encode()).hexdigest()[:12]


class RoutineShapes(Pass):
    name = "routine_shapes"
    stage = "finish"
    needs = frozenset({"routine", "block", "ins"})
    produces = frozenset({"routine_shape", "shape_family"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        blocks = {b.data["start"]: b.data for b in view.of("block")}
        ins = {i.data["addr"]: i.data for i in view.of("ins")}
        fam: dict[str, list[Record]] = {}
        length: dict[str, int] = {}
        for r in sorted(view.of("routine"), key=lambda r: parse_hex(r.data["entry"])):
            lines = shape_listing(r.data, blocks, ins)
            h = shape_hash(lines)
            fam.setdefault(h, []).append(r)
            length[h] = len(lines)
            yield self.rec(
                "routine_shape",
                f"routine_shape:{r.id}",
                weakest(r.authority, "derived"),
                {"routine": r.id, "hash": h, "length": len(lines)},
                [r.id],
            )
        for h, members in sorted(fam.items()):
            if len(members) < 2:
                continue
            yield self.rec(
                "shape_family",
                f"shape_family:{h}",
                weakest("derived", *(m.authority for m in members)),
                {"hash": h, "length": length[h], "members": [m.id for m in members]},
                [m.id for m in members],
            )

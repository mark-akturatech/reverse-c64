"""Journal steps: one line per pass run that changed records, and each change's cause ids.

A step names the round, the pass, the input types that changed since the pass last ran
(`after`, or `first run`) and, per type, the changed input ids (the first `STEP_IDS` in id
order, with the count). A change's `cause` is the changed input records among its own supports
(before and after): the records that made it, where the pass says what it rests on.
"""

from __future__ import annotations

import heapq
from typing import Any

from rc64.analyze.base import Changes
from rc64.store.records import Record

STEP_IDS = 20  # changed input ids listed per type on a step line


def cause(
    changes: dict[str, Changes] | None,
    a: Record | None,
    b: Record | None,
    memo: list[set[str]],
) -> list[str]:
    """The changed input ids among the supports of `a` (before) and `b` (after). `memo` holds
    the union of the changed ids once built (one per step, only when a change has supports)."""
    if not changes:
        return []
    sups = (a.supports if a is not None else ()) + (b.supports if b is not None else ())
    if not sups:
        return []
    if not memo:
        memo.append(set().union(*(c.ids for c in changes.values())))
    ids = memo[0]
    return sorted({s for s in sups if s in ids})


def line(
    step: int, round_: int, pname: str, after: list[str], changes: dict[str, Changes] | None
) -> dict[str, Any]:
    out: dict[str, Any] = {"step": step, "round": round_, "pass": pname, "after": after}
    if changes:
        inputs = {}
        for t in sorted(changes):
            ids = changes[t].ids
            if ids:
                inputs[t] = {"n": len(ids), "ids": heapq.nsmallest(STEP_IDS, ids)}
        if inputs:
            out["inputs"] = inputs
    return out

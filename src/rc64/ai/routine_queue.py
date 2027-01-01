"""The routine pass's order: callees first by SCC, then entry address.

A routine is *done* when its semantics record carries an `ai` block (an A3 answer was written)
and no later re-queue names it; *ready* when every callee outside its own SCC is done. Ready
routines of different SCCs form a wave and may be asked in parallel; members of one SCC are
asked one after another in entry order, so each sees the drafts of the members before it.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts

TASK = "routine"


def requeue_path(ws_root: Path) -> Path:
    return ws_root / ".rc64" / "ai" / "routines" / "requeue.jsonl"


def read_requeue(ws_root: Path) -> list[dict[str, Any]]:
    p = requeue_path(ws_root)
    if not p.is_file():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def callees(d: dict[str, Any], routines: set[str]) -> list[str]:
    """The routine ids a routine record calls or tail-calls (only routines in the facts)."""
    out = [f"r:{hx(parse_hex(a))}" for a in [*d.get("calls", []), *d.get("tail_calls", [])]]
    return [r for r in dict.fromkeys(out) if r in routines]


def order(facts: Facts) -> list[str]:
    """Routine ids, callees first: by their SCC's topological `order`, then entry address."""
    scc_order = {s.id: int(s.data.get("order", 0)) for s in facts.of("scc")}
    rows = facts.of("routine")
    return [
        r.id
        for r in sorted(
            rows,
            key=lambda r: (
                scc_order.get(r.data.get("scc", ""), 1 << 30),
                parse_hex(r.data["entry"]),
            ),
        )
    ]


def version_of(sem: dict[str, Any], rid: str) -> int:
    ai = (sem.get(rid) or {}).get("ai")
    return int(ai.get("version", 0)) if isinstance(ai, dict) else 0


def requeued(sem: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, list[str]]:
    """Routines re-queued since their last written version -> the routines whose change of
    meaning re-queued them (revision rule 4). A caller's finding about an earlier version that is
    filed again, word for word, re-queues nothing: that version's successor was written with it in
    its packet, and the packet, which shows it once, has not moved."""
    out: dict[str, list[str]] = {}
    told: dict[tuple[str, str, str], int] = {}  # a finding -> the version it was first about
    done = {(r["subject"], r["version"]) for r in rows if r.get("resolved")}
    for r in rows:
        if r.get("resolved") or (r["subject"], r["version"]) in done:
            continue
        if r.get("kind") == CALLEE_DRAFT:
            same = (str(r["subject"]), str(r["because"]), str(r["finding"]))
            if told.setdefault(same, r["version"]) < r["version"]:
                continue
        if version_of(sem, r["subject"]) == r["version"]:
            out.setdefault(r["subject"], []).append(r["because"])
    return out


def resolve(ws_root: Path, sem: dict[str, Any], rid: str, why: str) -> dict[str, Any]:
    """Clear a routine's re-queue at its current version (the settle found a cycle: the draft
    stands, the architect has it)."""
    from rc64.ai.answers import now  # noqa: PLC0415
    from rc64.ai.tiers import append_jsonl  # noqa: PLC0415

    row = {"subject": rid, "version": version_of(sem, rid), "resolved": why, "at": now()}
    append_jsonl(requeue_path(ws_root), row)
    return row


def file_requeue(ws_root: Path, sem: dict[str, Any], rid: str, why: str) -> dict[str, Any]:
    """Re-queue a routine by hand (`rc64 ai routines requeue`): after a tool change moved what
    its packet shows, or when the architect wants it asked again."""
    from rc64.ai.answers import now  # noqa: PLC0415
    from rc64.ai.tiers import append_jsonl  # noqa: PLC0415

    row = {"subject": rid, "because": "requeue", "version": version_of(sem, rid),
           "kind": "requeue", "why": why, "at": now()}  # fmt: skip
    append_jsonl(requeue_path(ws_root), row)
    return row


def state(
    facts: Facts, sem: dict[str, Any], ws_root: Path, only: set[str] | None = None
) -> list[dict[str, Any]]:
    """One row per routine in queue order: id, SCC, callees, done, requeued, ready, wave.
    The wave is the first round in which the routine could run if every earlier wave is done.
    `only`: a subset (a bench slice): other routines are left out and do not block."""
    recs = {r.id: r.data for r in facts.of("routine")}
    ids = set(recs)
    again = requeued(sem, read_requeue(ws_root))
    rows: list[dict[str, Any]] = []
    wave: dict[str, int] = {}
    for rid in order(facts):
        d = recs[rid]
        scc = d.get("scc")
        mine = [c for c in callees(d, ids) if c != rid]
        outside = [c for c in mine if recs[c].get("scc") != scc or scc is None]
        # a partial answer (label and purpose only; review D9) stands but stays to be asked
        partial = bool(((sem.get(rid) or {}).get("ai") or {}).get("partial"))
        done = version_of(sem, rid) > 0 and rid not in again and not partial
        w = 1 + max((wave.get(c, 0) for c in outside), default=0)
        wave[rid] = w
        rows.append(
            {"subject": rid, "entry": d["entry"], "scc": scc, "callees": mine, "done": done,
             "requeued": again.get(rid, []), "version": version_of(sem, rid), "wave": w}
        )  # fmt: skip
    if only is not None:
        rows = [r for r in rows if r["subject"] in only]
    status = {r["subject"]: r["done"] for r in rows}
    for r in rows:
        outside = [c for c in r["callees"] if recs[c].get("scc") != r["scc"] or r["scc"] is None]
        r["ready"] = not r["done"] and all(status.get(c, True) for c in outside)
    return rows


def scc_members_before(facts: Facts, rid: str) -> list[str]:
    """The members of `rid`'s SCC that come before it in queue order."""
    recs = {r.id: r.data for r in facts.of("routine")}
    scc = recs[rid].get("scc")
    if scc is None:
        return []
    out = []
    for r in order(facts):
        if r == rid:
            break
        if recs[r].get("scc") == scc:
            out.append(r)
    return out


# ---- findings about a callee's draft -----------------------------

CALLEE_DRAFT = "callee_draft"


def file_feedback(
    ws_root: Path, sem: dict[str, Any], callee: str, caller: str, text: str, cites: list[str]
) -> dict[str, Any]:
    """A caller's evidence that a callee's draft is wrong: the callee is re-queued (it is asked
    again, the finding in its packet). Revision rule 3 still holds for its new answer."""
    from rc64.ai.answers import now  # noqa: PLC0415
    from rc64.ai.tiers import append_jsonl  # noqa: PLC0415

    row = {"subject": callee, "because": caller, "version": version_of(sem, callee),
           "kind": CALLEE_DRAFT, "finding": text, "cites": list(cites), "at": now()}  # fmt: skip
    append_jsonl(requeue_path(ws_root), row)
    return row


def feedback_for(ws_root: Path, rid: str) -> list[dict[str, Any]]:
    """Every caller finding filed about `rid`'s draft, oldest first, one per caller and text."""
    seen: dict[tuple[str, str], dict[str, Any]] = {}
    for r in read_requeue(ws_root):
        if r.get("kind") == CALLEE_DRAFT and r.get("subject") == rid:
            seen.setdefault((str(r["because"]), str(r["finding"])), r)
    return list(seen.values())


def requeues_for(ws_root: Path, rid: str) -> list[dict[str, Any]]:
    """Every re-queue by hand of `rid` (`rc64 ai routines requeue`), oldest first, one per text."""
    seen: dict[str, dict[str, Any]] = {}
    for r in read_requeue(ws_root):
        if r.get("kind") == "requeue" and r.get("subject") == rid:
            seen.setdefault(str(r["why"]), r)
    return list(seen.values())

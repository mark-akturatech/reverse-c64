"""The reconciliation set: what the settle has left to the architect.

- `routines`: routines whose written draft was answered on another packet than today's (a
  callee changed meaning, the facts moved) with no stored answer for today's packet, and
  routines re-queued by hand or by a caller's finding. Each is asked again through the triage
  (`rc64 ai routines packet`: carried, one cheap question, or re-asked);
- `variables`, `data`: groups whose written names were answered on another packet;
- `items`: the architect queue (`.rc64/ai/architect.jsonl`): routines whose second or blind
  naming disagreed twice and settle cycles. Each item once (the queue is appended to on every
  replay and every run), and an item the architect resolved (`_program.architecture.resolved`,
  by subject, kind and answer key) is not listed again.

Nothing here calls a model or writes anything.
"""

from __future__ import annotations

from typing import Any

from rc64.ai import answers, routine_checks, routine_packet, routine_queue
from rc64.ai.tiers import read_jsonl
from rc64.facts import Facts
from rc64.store.workspace import Workspace


def item_id(row: dict[str, Any]) -> str:
    """One architect-queue item's identity: subject, kind and the answer it is about."""
    return f"{row.get('subject')}|{row.get('kind')}|{row.get('answer_key') or row.get('version')}"


def items(ws: Workspace, sem: dict[str, Any]) -> list[dict[str, Any]]:
    """The architect queue, each item once, the resolved ones left out, in queue order. A check
    of an earlier answer gives way to the same check of a later one: the routine was asked
    again since."""
    arch = (sem.get("_program") or {}).get("architecture") or {}
    done = {str(r.get("item")) for r in arch.get("resolved") or []}
    out: dict[str, dict[str, Any]] = {}
    rows = read_jsonl(routine_checks.architect_path(ws.root))
    latest = {(r.get("subject"), r.get("kind")): item_id(r) for r in rows}
    for row in rows:
        i = item_id(row)
        if i != latest[(row.get("subject"), row.get("kind"))]:
            continue
        if i not in done and i not in out:
            out[i] = {**row, "item": i}
    return list(out.values())


def moved_routines(ws: Workspace, facts: Facts) -> list[dict[str, Any]]:
    """Routines with a draft whose packet moved and no stored answer for today's packet, and
    the re-queued ones, in queue order."""
    sem = facts.semantics
    store = answers.Store(answers.store_path(ws.root, None))
    rows = routine_queue.state(facts, sem, ws.root)
    out = []
    for r in rows:
        rid = r["subject"]
        ai = (sem.get(rid) or {}).get("ai") or {}
        if r["requeued"]:
            out.append({"subject": rid, "why": "re-queued: " + "; ".join(r["requeued"])})
            continue
        if not ai.get("key") or ai.get("partial"):
            continue
        full = routine_packet.build(ws, facts, rid)
        key = answers.key(routine_packet.TASK, routine_packet.key_text(facts, rid, full),
                          routine_packet.PROMPT_VERSION)  # fmt: skip
        if key != ai["key"] and answers.lookup(store, key) is None:
            out.append({"subject": rid, "why": "its packet moved since the draft was answered",
                        "label": (sem.get(rid) or {}).get("label")})  # fmt: skip
    return out


def moved_groups(ws: Workspace, facts: Facts, what: str) -> list[dict[str, Any]]:
    """Variable (`what` variables) or data groups whose written answer is not today's packet's
    while an earlier one was written (first asks are the pass's own work, not reconciliation)."""
    if what == "variables":
        from rc64.cli_variables import queue_rows  # noqa: PLC0415
    else:
        from rc64.cli_data import queue_rows  # noqa: PLC0415
    sem = facts.semantics
    out = []
    for r in queue_rows(ws, facts):
        if r["written"]:
            continue
        ids = r.get("cells") or r.get("objects") or []
        had = any(((sem.get(_sem_key(what, facts, x)) or {}).get("ai") or {}).get("key")
                  for x in ids)  # fmt: skip
        if had:
            out.append({"subject": r["group"], "why": "its packet moved since it was named"})
    return out


def _sem_key(what: str, facts: Facts, x: str) -> str:
    if what == "variables":
        from rc64.ai.var_check import key_of  # noqa: PLC0415

        return str(key_of(facts, int(x.lstrip("$"), 16)))
    from rc64.ai.data_groups import key_of as object_key  # noqa: PLC0415

    return x if x.startswith(("d:", "u:")) else object_key(facts, x)


def gather(ws: Workspace, facts: Facts) -> dict[str, Any]:
    sem = facts.semantics
    return {
        "routines": moved_routines(ws, facts),
        "variables": moved_groups(ws, facts, "variables"),
        "data": moved_groups(ws, facts, "data"),
        "items": items(ws, sem),
    }


def lines(rs: dict[str, Any]) -> list[str]:
    """The set as packet or report lines."""
    out = ["## reconciliation (what the settle left: routines and groups whose callees or "
           "accessors changed meaning, asked again through the triage before you; the "
           "architect queue items are yours to resolve)"]  # fmt: skip
    for what in ("routines", "variables", "data"):
        rows = rs[what]
        out.append(f"{what} still to settle: {len(rows)}")
        out += [f"  {r['subject']}: {r['why']}" for r in rows]
    out.append(f"architect queue: {len(rs['items'])} item(s)")
    for it in rs["items"]:
        out.append("  " + item_text(it))
    return out


def item_text(it: dict[str, Any]) -> str:
    if it.get("kind") == "settle":
        cur, ans = it.get("current") or {}, it.get("answer") or {}
        return (f"[{it['item']}] {it['subject']} settle cycle: the draft {cur.get('label')} "
                f"({cur.get('purpose')}) and the re-asked answer {ans.get('label')} "
                f"({ans.get('purpose')}) take each other back; {it.get('text', '')}")  # fmt: skip
    if it.get("kind") == "predict":

        def areas(k: str) -> str:
            return ", ".join(it.get(k) or []) or "none"

        return (f"[{it['item']}] {it['subject']} behaviour prediction differs from the facts: "
                f"predicted {areas('predicted')}, the facts {areas('facts')}; missing "
                f"{areas('missing')}, extra {areas('extra')}, wrong {areas('wrong')} (the names "
                "and comments may not say what the routine touches)")  # fmt: skip
    return (
        f"[{it['item']}] {it['subject']} {it.get('kind')} naming differs: the analyst's "
        f"{it.get('first')}, the {it.get('kind')} naming's {it.get('second')} (level "
        f"{it.get('level')}, shared words {', '.join(it.get('shared') or []) or 'none'})"
    )

"""The settle of the routine pass.

Re-queued callers (a change of meaning) and callees (a caller's finding) are asked again until
nothing is left to ask: that is the fixpoint. There is no round count. A routine whose re-asked
answer takes back an earlier draft without new evidence is a cycle: `write` refuses it, sends it
to the architect and resolves its re-queue (`routine_write`), so it is not left either.

What is *left*: a queue row not done (never answered, or re-queued since its version) whose
callees outside its SCC are done, whose ladder is open and whose next tier's model is allowed.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rc64.ai import plan, routine_checks, routine_queue, tiers
from rc64.facts import Facts
from rc64.store.workspace import Workspace


def status(
    ws: Workspace,
    facts: Facts,
    cfg: tiers.Tiers,
    allow: set[str] | None = None,
    only: set[str] | None = None,
) -> dict[str, Any]:
    """`left` (in queue order, with wave, tier and why), `waiting` (next tier's model not
    allowed), `given_up`, `blocked` (callees not done), `cycles` (resolved re-queues), `done`,
    and `fixpoint` (nothing left)."""
    sem = ws.semantics()
    rows = routine_queue.state(facts, sem, ws.root, only)
    tasks = {t["subject"]: t for t in plan.build(ws, cfg, ["routine"], facts)}
    out: dict[str, Any] = {"left": [], "waiting": [], "given_up": [], "blocked": [], "done": 0}
    asked = _asked_since_requeue(ws.root)
    for r in rows:
        t = tasks.get(r["subject"], {})
        # a re-queued routine is asked under a new packet: a new series at its scored tier,
        # until it has been asked since the re-queue; then its ladder decides, as for any other
        again = bool(r["requeued"]) and r["subject"] not in asked
        if r["done"]:
            out["done"] += 1
            continue
        tier = cfg.by_name[t["base_tier"] if again else t["tier"]]
        state = "open" if again else t.get("state", "open")
        row = {"subject": r["subject"], "wave": r["wave"], "scc": r["scc"], "tier": tier.name,
               "model": tier.model, "requeued": r["requeued"], "version": r["version"]}  # fmt: skip
        if state == "given_up":
            out["given_up"].append(row)
        elif state == "done" and not again:
            # an answer recorded, not yet written: the skill writes it from the store (no call)
            out["left"].append({**row, "write_only": True})
        elif allow is not None and tier.model not in allow:
            out["waiting"].append(row)
        else:
            out["left"].append(row)
    # a callee that will not be answered (waiting at a model not allowed, given up) does not
    # block its callers: they run with its tool name
    stuck = {r["subject"] for r in out["waiting"] + out["given_up"]}
    by = {r["subject"]: r for r in rows}
    ready = []
    for row in out["left"]:
        r = by[row["subject"]]
        outside = [c for c in r["callees"]
                   if by.get(c) and (r["scc"] is None or by[c]["scc"] != r["scc"])]  # fmt: skip
        if all(by[c]["done"] or c in stuck for c in outside):
            ready.append(row)
        else:
            out["blocked"].append(row)
    out["left"] = ready
    pending = {x["subject"] for x in ready + out["blocked"]}
    out["order"] = [r["subject"] for r in rows if r["subject"] in pending]
    resolved = [x for x in routine_queue.read_requeue(ws.root) if x.get("resolved")]
    out["cycles"] = [x for x in tiers.read_jsonl(routine_checks.architect_path(ws.root))
                     if x.get("reason") == "settle_cycle"]  # fmt: skip
    out["resolved"] = resolved
    out["fixpoint"] = not out["left"] and not out["blocked"]
    return out


def _asked_since_requeue(ws_root: Path) -> set[str]:
    """Routines with a routine attempt logged after their latest open re-queue row."""
    last: dict[str, str] = {}
    for x in routine_queue.read_requeue(ws_root):
        if not x.get("resolved") and x.get("at"):
            last[x["subject"]] = max(last.get(x["subject"], ""), x["at"])
    out: set[str] = set()
    for e in tiers.read_jsonl(tiers.state_path(ws_root)):
        s = e.get("subject")
        if e.get("kind", "routine") == "routine" and s in last and e.get("at", "") > last[s]:
            out.add(s)
    return out


def next_batch(st: dict[str, Any], n: int) -> list[str]:
    """One batch's work: the first `n` routines still to ask in queue order (callees first). A
    blocked routine's callees come before it in that order, so a batch holds them too or they
    are done; the skill runs them callee-first, wave by wave, within the batch."""
    if not st["left"]:
        return []
    return list(st.get("order") or [r["subject"] for r in st["left"]])[: max(1, n)]


def text(st: dict[str, Any]) -> list[str]:
    def ids(rows: list[dict[str, Any]]) -> str:
        return " ".join(r["subject"] for r in rows) or "-"

    out = [
        f"done {st['done']}; left {len(st['left'])}: {ids(st['left'])}",
        "re-queued among them: "
        + (" ".join(f"{r['subject']}(by {','.join(r['requeued'])})"
                    for r in st["left"] if r["requeued"]) or "-"),
        "waiting at a model not allowed: "
        + (" ".join(f"{r['subject']}({r['tier']})" for r in st["waiting"]) or "-"),
        f"given up: {ids(st['given_up'])}",
        f"blocked (callees not done): {ids(st['blocked'])}",
        "cycles sent to the architect: "
        + (" ".join(f"{c['subject']}({c.get('code')})" for c in st["cycles"]) or "-"),
        "fixpoint: nothing left to ask" if st["fixpoint"] else "not settled",
    ]  # fmt: skip
    return out


def store_dir(ws_root: Path) -> Path:
    return ws_root / ".rc64" / "ai" / "batch"

"""Review items and partial acceptance (house style "Review items").

Review items are what the AI considered but could not settle, kept in a record's `review` list
(kind `CANDIDATES`, `REJECTED` or `UNCERTAIN`, text, reason, the address of a rejected comment or
block, evidence fact ids, the attempt it came from). They are derived from the answer store, the
check log and the architect queue, so a replay rebuilds them with no model call:

- `CANDIDATES`: the other names still worth a look (a refused or failed answer, the standing
  answer's second naming and the latest blind naming when not the same, an architect
  disagreement), with where they came from. A name an accepted answer gave and a later accepted
  answer replaced is in the record's version history, not a review item.
- `UNCERTAIN`: a name that contradicts the purpose beside it, filed by the write
  (`semantics/name_against.py`);
- `REJECTED`: the claims the verifier or the free checks disputed in the routine's latest failed
  attempt (after its last accepted answer), with the reason and fact ids.

Partial acceptance: when the latest attempt failed and no accepted answer stands, its label and
purpose are written as a draft (`ai.partial`), its disputed comments, blocks, header lines and
everything structural (cells, code labels, proposals) dropped, only when (1) nothing disputes the
label or the purpose itself, (2) a second naming of the same packet, asked after the attempt,
grades `same` or `close` against the label (none yet: one is asked), and (3) the attempt stays a
failure on the ladder (it is never recorded otherwise; the routine stays queued, and a later
accepted answer supersedes the partial one). Otherwise the routine keeps its tool name and its
proposed names are `CANDIDATES`.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

from rc64.ai import agreement, routine_checks, routines
from rc64.ai.answers import mode
from rc64.ai.tiers import read_jsonl
from rc64.facts import Facts
from rc64.semantics import name_against
from rc64.store.workspace import Workspace

KINDS = ("CANDIDATES", "REJECTED", "UNCERTAIN")
FAILED = ("refused", "disagree")
AT = re.compile(r"^\s*\$([0-9A-Fa-f]{4})\s*:\s*")
CLAIM = {"comments": "comment", "comment": "comment", "blocks": "block", "block": "block",
         "header": "header"}  # fmt: skip
NAME = ("label", "purpose")
DROPPED = ("cells", "code_labels", "proposals", "evidence", "open_questions", "findings")


def item_id(it: dict[str, Any]) -> str:
    body = json.dumps([it["kind"], it["text"], it.get("at")], ensure_ascii=False)
    return hashlib.sha256(body.encode()).hexdigest()[:12]


def _records(store: Path) -> list[dict[str, Any]]:
    if not store.is_file():
        return []
    recs = [json.loads(x) for x in store.read_text(encoding="utf-8").splitlines() if x.strip()]
    at = os.environ.get("RC64_AI_RECORD", "")
    if mode() == "replay" and at.isdigit():
        # a bench replay of a stored review: what the store held when the live run ran it
        recs = recs[: int(at)]
    return recs


def attempts(recs: list[dict[str, Any]], rid: str) -> list[tuple[int, dict[str, Any], Any]]:
    """The routine's analyst records in store order, each with the verifier's verdict recorded
    with it (the next `routine-verify` record of the routine before its next answer)."""
    out: list[tuple[int, dict[str, Any], Any]] = []
    for i, r in enumerate(recs):
        if r["subject"] != rid:
            continue
        if r["task"] == "routine":
            out.append((i, r, None))
        elif r["task"] == "routine-verify" and out and out[-1][2] is None:
            out[-1] = (out[-1][0], out[-1][1], r["answer"])
    return out


def disputes(rec: dict[str, Any], verdict: Any, facts: Facts, ws: Workspace, rid: str
             ) -> list[dict[str, Any]]:  # fmt: skip
    """What was disputed in a failed attempt: the verifier's conflicts, else today's findings.
    Each: `field` (label, purpose, header, comment, block or another part), the claim, the
    reason, the fact ids and, for a comment or block, its address."""
    out = []
    if isinstance(verdict, dict) and verdict.get("verdict") == "disagree":
        for c in verdict.get("conflicts") or []:
            field = str(c.get("field") or "").split("[")[0].split(".")[0]
            claim = str(c.get("claim") or "")
            m = AT.match(claim)
            out.append(
                {
                    "field": CLAIM.get(field, field),
                    "claim": AT.sub("", claim) if m else claim,
                    "at": f"${m.group(1).upper()}" if m else None,
                    "reason": str(c.get("why") or ""),
                    "cites": list(c.get("cites") or []),
                }
            )
        return out
    answer = rec["answer"]
    for f in routines.check(answer, facts, ws, rid):
        head = f.path.split("[")[0].split(".")[0]
        at = None
        claim = f.detail
        m = re.match(r"^(comments|blocks)\[(\d+)\]", f.path)
        if m and int(m.group(2)) < len(answer.get(m.group(1)) or []):
            item = answer[m.group(1)][int(m.group(2))]
            at, claim = str(item.get("at")), str(item.get("text"))
        field = CLAIM.get(head, head)
        if f.code == "schema":
            field = "schema"
        out.append({"field": field, "claim": claim, "at": at, "reason": f"{f.code}: {f.detail}",
                    "cites": []})  # fmt: skip
    return out


def _norm(s: str) -> str:
    return " ".join(re.sub(r"^\s*(-|Notes:|Requires:|Preserves:|Mutates:)\s*", "", s).split())


def reduced(answer: dict[str, Any], ds: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The answer less what was disputed, or None when the name itself (label, purpose) or the
    answer's shape was disputed."""
    if any(d["field"] in (*NAME, "schema", "routine", "answer") for d in ds):
        return None
    out = {**answer, "cells": [], "code_labels": [], "proposals": []}
    gone = {d["at"] for d in ds if d["field"] in ("comment", "block") and d["at"]}
    for k in ("comments", "blocks"):
        out[k] = [c for c in answer.get(k) or [] if str(c.get("at")).upper() not in
                  {str(g).upper() for g in gone}]  # fmt: skip
    head = [d["claim"] for d in ds if d["field"] == "header"]
    if head:
        lines = str(answer.get("header") or "").splitlines()
        keep = [ln for ln in lines
                if not any(_norm(c)[:40] and _norm(c)[:40] in _norm(ln) or
                           (_norm(ln) and _norm(ln) in _norm(c)) for c in head)]  # fmt: skip
        out["header"] = "\n".join(keep) if len(keep) < len(lines) else str(answer["purpose"])
    return out


def _second_after(recs: list[dict[str, Any]], rid: str, i: int) -> dict[str, Any] | None:
    for r in recs[i + 1 :]:
        if r["subject"] == rid and r["task"] == "routine-second" and r["outcome"] == "accepted":
            return dict(r["answer"])
    return None


def candidates(ws: Workspace, recs: list[dict[str, Any]], rid: str, current: str | None,
               keys: set[str] | None = None) -> list[dict[str, Any]]:  # fmt: skip
    """Alternative names still worth a look: those of refused or failed attempts, the second
    naming of the standing answer (`keys`: the answer keys it may grade; None: any), the latest
    blind naming (from the code alone, whatever answer stands) and the architect's. A name an
    accepted answer gave and a later accepted answer replaced is in the record's version history,
    not here; so is a second naming that graded such an answer."""
    seen: dict[str, dict[str, Any]] = {}

    def add(name: str, where: str) -> None:
        if name and name != current and name not in seen:
            seen[name] = {"kind": "CANDIDATES", "text": f"{name} ({where})", "where": "name"}

    for _i, r, _v in attempts(recs, rid):
        if r["outcome"] != "accepted":
            add(str(r["answer"].get("label") or ""), f"{r['tier']} answer, {r['outcome']}")
    checks = [c for c in read_jsonl(routine_checks.checks_path(ws.root))
              if c.get("subject") == rid and c.get("kind") in ("second", "blind")]  # fmt: skip
    blind = [c for c in checks if c["kind"] == "blind"][-1:]
    for c in [c for c in checks if c["kind"] == "second"] + blind:
        if c["kind"] == "second" and keys is not None and c.get("answer_key") not in keys:
            continue
        if c.get("level") in ("close", "differ"):
            add(str(c.get("second") or ""), f"{c['kind']} naming, {c['level']}")
    for a in read_jsonl(routine_checks.architect_path(ws.root)):
        if a.get("subject") == rid and a.get("reason") == "names_disagree_twice":
            add(str(a.get("second") or ""), "second naming, disagreed twice: architect")
    return list(seen.values())


def derive(ws: Workspace, facts: Facts, recs: list[dict[str, Any]], rid: str) -> dict[str, Any]:
    """What the store says about one routine: its review items, and the partial answer to write
    with the attempt it came from (`decision` says which rule decided)."""
    sem = facts.semantics.get(rid) or {}
    ai = sem.get("ai") or {}
    atts = attempts(recs, rid)
    last_ok = max((k for k, (_i, r, _v) in enumerate(atts) if r["outcome"] == "accepted"),
                  default=-1)  # fmt: skip
    failed = [a for a in atts[last_ok + 1 :] if a[1]["outcome"] in FAILED]
    out: dict[str, Any] = {"routine": rid, "partial": None, "attempt": None, "items": []}
    standing = bool(ai) and not ai.get("partial")
    if not failed or (standing and last_ok >= 0 and ai.get("key") == atts[last_ok][1]["key"]):
        out["decision"] = (
            "no failed attempt after the standing answer"
            if not failed
            else "the accepted draft stands; the failed re-asks since give candidates only"
        )
    else:
        i, rec, verdict = failed[-1]
        ds = disputes(rec, verdict, facts, ws, rid)
        out["attempt"] = {
            "record": i,
            "key": rec["key"],
            "tier": rec["tier"],
            "outcome": rec["outcome"],
            "label": rec["answer"].get("label"),
        }
        for d in ds:
            if d["field"] in ("comment", "block", "header"):
                out["items"].append({
                    "kind": "REJECTED", "text": d["claim"], "where": d["field"],
                    **({"at": d["at"].upper()} if d["at"] and d["field"] != "header" else {}),
                    "reason": d["reason"], "evidence": d["cites"],
                    "source": {"record": i, "key": rec["key"], "tier": rec["tier"]}})  # fmt: skip
        part = reduced(rec["answer"], ds)
        second = _second_after(recs, rid, i)
        if part is None:
            out["decision"] = "rule 1: the label or purpose itself was disputed"
        elif second is None:
            out["decision"] = "rule 2: no second naming of this packet yet (ask one)"
            out["needs_second"] = True
        else:
            g = agreement.compare(rec["answer"], second)
            out["second"] = {"label": second.get("label"), "level": g["level"]}
            if g["level"] in ("same", "close"):
                out["partial"] = part
                out["decision"] = (
                    f"rules 1-3 hold: the second naming grades {g['level']} "
                    f"({second.get('label')}); the attempt stays a failure"
                )
            else:
                out["decision"] = f"rule 2: the second naming differs ({second.get('label')})"
    current = (out["partial"] or {}).get("label") or (sem.get("label") if ai else None)
    keys = {k for k in (ai.get("key") if ai else None, (out["attempt"] or {}).get("key")) if k}
    out["items"] = candidates(ws, recs, rid, current, keys or None) + out["items"]
    out["items"] += name_against.open_items(sem)  # (filed by the write, not from the store)
    done = {r.get("id") for r in sem.get("review_resolved") or []}
    for it in out["items"]:
        it.setdefault("id", item_id(it))
    out["items"] = [it for it in out["items"] if it["id"] not in done]
    return out


def apply(ws: Workspace, facts: Facts, d: dict[str, Any]) -> dict[str, Any]:
    """Write the partial answer (when the rules hold) and the review items."""
    from rc64.ai import routine_write  # noqa: PLC0415
    from rc64.semantics import setter  # noqa: PLC0415

    rid = d["routine"]
    wrote = None
    if d["partial"] is not None:
        try:
            got = routine_write.write(ws, d["partial"], d["attempt"]["key"], facts, rid)
            wrote = got.get("version")
        except routine_write.RoutineError as exc:
            d["decision"] += f"; the reduced answer is still refused ({exc.findings[0].text()})"
            d["partial"] = None
        facts = Facts.load(ws)
    items = d["items"]

    def extra(s: dict[str, Any]) -> None:
        rec = s.setdefault(rid, {})
        if wrote is not None and isinstance(rec.get("ai"), dict):
            rec["ai"]["partial"] = True
            rec["ai"]["partial_attempt"] = d["attempt"]
        if items:
            rec["review"] = items
        else:
            rec.pop("review", None)
        if not rec:
            s.pop(rid, None)

    if wrote is None:  # (nothing to write when the record would stay as it is: no write)
        import copy  # noqa: PLC0415

        now_sem = facts.semantics
        trial = {rid: copy.deepcopy(now_sem[rid])} if rid in now_sem else {}
        extra(trial)
        if trial.get(rid) == now_sem.get(rid):
            return {"version": None, "items": len(items), "decision": d["decision"],
                    "wrote": False}  # fmt: skip
    setter.apply_many(ws, [], facts, extra)
    return {"version": wrote, "items": len(items), "decision": d["decision"], "wrote": True}


def resolve(ws: Workspace, rid: str, item: str, why: str) -> dict[str, Any]:
    """Remove one review item (by id) and keep the resolution in the record."""
    from rc64.ai.answers import now  # noqa: PLC0415
    from rc64.semantics import setter  # noqa: PLC0415

    hit: dict[str, Any] = {}

    def extra(s: dict[str, Any]) -> None:
        rec = s.get(rid) or {}
        keep = []
        for it in rec.get("review") or []:
            if it.get("id") == item and not hit:
                hit.update(it)
            else:
                keep.append(it)
        if not hit:
            raise KeyError(f"no review item {item} on {rid}")
        rec["review"] = keep
        rec.setdefault("review_resolved", []).append({**hit, "resolution": why, "at_time": now()})

    setter.apply_many(ws, [], None, extra)
    return hit


def docs(ws: Workspace, sem: dict[str, Any]) -> Path:
    """`docs/REVIEW.md`: every open review item by routine, with today's names."""
    from rc64.semantics.shown import names_of, view  # noqa: PLC0415

    sem = view(sem, names_of(Facts.load(ws)))
    lines = ["# Review items", "",
             "What the AI considered but could not settle (house style, Review items). Each is "
             "resolved by a later pass or a person; resolving removes it.", ""]  # fmt: skip
    n = 0
    for rid in sorted(k for k, v in sem.items() if isinstance(v, dict) and v.get("review")):
        rec = sem[rid]
        lines.append(f"## {rid} {rec.get('label') or '(tool name)'}")
        for it in rec["review"]:
            at = f" at {it['at']}" if it.get("at") else ""
            why = f" - {it['reason']}" if it.get("reason") else ""
            ev = f" ({', '.join(it['evidence'])})" if it.get("evidence") else ""
            lines.append(f"- {it['kind']}{at}: {it['text']}{why}{ev} [{it['id']}]")
            n += 1
        lines.append("")
    if not n:
        lines.append("No open items.")
    p = ws.root / "docs" / "REVIEW.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def run(ws: Workspace, store: Path, rids: list[str] | None = None) -> list[dict[str, Any]]:
    """Derive and apply the review items (and partial answers) of `rids` (default: every routine
    with a record in the store), then write `docs/REVIEW.md`."""
    recs = _records(store)
    todo = rids or sorted({r["subject"] for r in recs if r["task"] == "routine"})
    out = []
    facts = None
    for rid in todo:
        if facts is None:  # (loaded again only after a write: the next routine sees it)
            facts = Facts.load(ws)
        d = derive(ws, facts, recs, rid)
        got = apply(ws, facts, d)
        if got.pop("wrote"):
            facts = None
        out.append({**d, **got})
    docs(ws, ws.semantics())
    return out

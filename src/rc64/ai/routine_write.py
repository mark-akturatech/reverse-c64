"""Writing a checked routine answer as a draft version.

One locked write through `rc64 set`'s validators: label, purpose, header, comments, block
comments, code labels, names for unnamed cells, evidence, open questions, `status: draft` and
the `ai` block (version, answer key, prompt version, verdict, claims, history). Revision rules:
the same key twice is a no-op; a label taken back from the history needs a fact no earlier
version cited (`flip_back`); a change of meaning re-queues the callers that have answers. Then
the open questions go to `.rc64/ai/unknowns.jsonl`, the findings to `.rc64/ai/findings.jsonl`
and the proposals through `rc64 propose`. Never `final`, never facts.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from rc64.ai import merged, name_memory, routine_queue, routines, settled
from rc64.ai.answers import now
from rc64.ai.overview import Finding
from rc64.ai.routine_packet import PROMPT_VERSION
from rc64.ai.tiers import append_jsonl, unknowns_path
from rc64.facts import Facts
from rc64.semantics import setter, shown
from rc64.store.workspace import Workspace
from rc64.style import comments as style_comments
from rc64.style import headers

HISTORY_FIELDS = ("label", "purpose", "header", "evidence")


class RoutineError(RuntimeError):
    def __init__(self, msg: str, findings: list[Finding]) -> None:
        super().__init__(msg)
        self.findings = findings


def findings_path(ws_root: Path) -> Path:
    return ws_root / ".rc64" / "ai" / "findings.jsonl"


def meaning(rec: dict[str, Any]) -> dict[str, Any]:
    """What a re-queue compares (revision rule 4): the register sets under each header section,
    whether an abnormal exit is stated, and the purpose's first verb. Names are not meaning."""
    text = str(rec.get("header") or rec.get("purpose") or "")
    secs = style_comments.sections(text.splitlines())
    words = re.findall(r"[A-Za-z]+", str(rec.get("purpose") or ""))
    return {
        **{
            s: sorted(headers.regs_named(secs.get(s, [])))
            for s in ("Requires", "Preserves", "Mutates")
        },
        "exit": bool(headers.EXITS.search(text)),
        "verb": words[0].lower() if words else "",
    }


def _techniques(facts: Facts, rid: str) -> dict[str, str]:
    """The KB entries the packet's technique matches rested on, with their grades:
    what the answer was offered, strong and weak."""
    dg = routines.routine_digest(facts, rid)
    return dg.matched.entries(strong_only=False) if dg is not None and dg.matched else {}


def _digest(answer: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(answer, sort_keys=True).encode()).hexdigest()[:16]


def _cites(answer: dict[str, Any]) -> list[str]:
    return list(dict.fromkeys(c for e in answer["evidence"] for c in e["cites"]))


def _flip_back(prev: dict[str, Any], answer: dict[str, Any], facts: Facts) -> Finding | None:
    ai = prev.get("ai") or {}
    hist = ai.get("history", [])
    label = answer["label"]
    if (label == prev.get("label") or shown.stands(prev, label)
            or not any(h.get("label") == label for h in hist)):  # fmt: skip
        return None
    if _new_cites(prev, answer, facts):
        return None
    return Finding("flip_back", "label",
                   f"{label} was an earlier name; taking it back needs a fact no earlier "
                   "version cited")  # fmt: skip


def _new_cites(prev: dict[str, Any], answer: dict[str, Any], facts: Facts) -> set[str]:
    """Fact ids the answer cites that no earlier version cited (revision rule 3's evidence)."""
    hist = (prev.get("ai") or {}).get("history", [])
    ids = set(facts.by_id())
    old = {c for h in [*hist, prev] for c in h.get("evidence") or []}
    return {c for c in _cites(answer) if c in ids} - old


def _meaning_back(prev: dict[str, Any], answer: dict[str, Any], facts: Facts) -> Finding | None:
    """A re-queued routine's answer takes back an earlier version's meaning (not its current
    one) with no new evidence: the settle is going round."""
    m = meaning(answer)
    if m == meaning(prev):
        return None
    back = [h for h in (prev.get("ai") or {}).get("history", []) if meaning(h) == m]
    if not back or _new_cites(prev, answer, facts):
        return None
    return Finding("meaning_back", "header",
                   f"the meaning of version {back[-1].get('version')} again; taking it back needs "
                   "a fact no earlier version cited")  # fmt: skip


def _cycle(
    ws: Workspace,
    sem: dict[str, Any],
    rid: str,
    prev: dict[str, Any],
    answer: dict[str, Any],
    flip: Finding,
    because: list[str],
) -> None:
    """A cycle in the settle: the architect gets both drafts, the re-queue is resolved and the
    current draft stands."""
    from rc64.ai import routine_checks  # noqa: PLC0415

    ai = prev.get("ai") or {}
    routine_checks.to_architect(
        ws.root,
        {"kind": "settle", "subject": rid, "reason": "settle_cycle", "code": flip.code,
         "text": flip.detail, "because": because, "version": ai.get("version"),
         "current": {"label": prev.get("label"), "purpose": prev.get("purpose")},
         "answer": {"label": answer["label"], "purpose": answer["purpose"]}},
    )  # fmt: skip
    routine_queue.resolve(ws.root, sem, rid, "cycle")


def write(
    ws: Workspace,
    answer: Any,
    key: str,
    facts: Facts,
    rid: str,
    verdict: dict[str, Any] | None = None,
    brief: int | None = None,
    overview: int | None = None,
    carried: dict[str, Any] | None = None,
    packet: str | None = None,
) -> dict[str, Any]:
    """Check and write (`brief`: the program brief's version the packet carried, recorded
    beside the answer since the key leaves the brief out); returns what happened (version,
    unchanged, skipped cells, re-queued callers, proposals filed, questions and findings
    logged). A header written before the `Mutates:` rename is checked in the house order
    (`routines.normalised`) but stored as written, so the packets of its callers, and the keys
    their recorded answers are stored under, do not move; the renderer shows it in the house
    order. `carried`: the answer was carried from an earlier packet by the triage
    (ai-token-economy), not asked again: kept in the `ai` block (from which key, why). `packet`:
    the keyed text it was asked on, which says why; a name the whole-program pass settled stays
    when nothing new was behind the re-ask (`settled`), and `kept_name` returns it."""
    given = answer
    answer = merged.cites(answer, facts)
    found = routines.check(shown.as_today(answer, facts.semantics), facts, ws, rid)
    if found:
        raise RoutineError(f"{len(found)} finding(s): answer refused", found)
    sem = facts.semantics
    prev = sem.get(rid) or {}
    ai = prev.get("ai") or {}
    digest = _digest(answer)
    if ai.get("key") == key and ai.get("answer") == digest:
        return {"version": ai.get("version"), "unchanged": True}
    again = routine_queue.requeued(sem, routine_queue.read_requeue(ws.root)).get(rid)
    flip = _flip_back(prev, answer, facts)
    if flip is not None and name_memory.keeps(prev, answer, key, carried):
        flip = None
    if flip is None and again:
        flip = _meaning_back(prev, answer, facts)
    if flip is not None:
        if again:  # the settle came back to an earlier draft: a cycle
            _cycle(ws, sem, rid, prev, answer, flip, again)
        raise RoutineError("answer refused", [flip])
    pairs = routines.edits(answer, rid)
    cells, skipped = routines.unnamed_cells(facts, answer)
    new_at = {c["at"] for c in answer["comments"]}
    new_blocks = {c["at"] for c in answer["blocks"]}
    stale: list[setter.Edit] = [("comment", rid, None, at) for at in prev.get("comments", {})
                                if at not in new_at]  # fmt: skip
    stale += [("block", rid, None, at) for at in prev.get("blocks", {}) if at not in new_blocks]
    edits = shown.standing(sem, stale + [e for e, _ in pairs] + cells)
    keep = settled.kept(ws, sem, rid, answer, packet) if packet else None
    if keep:
        edits = [("label", rid, keep, e[3]) if e[:2] == ("label", rid) else e for e in edits]
    edits += [
        ("status", rid, "draft", None),
        ("evidence", rid, json.dumps(_cites(answer)), None),
        (
            "open_questions",
            rid,
            json.dumps([q["question"] for q in answer["open_questions"]]),
            None,
        ),
    ]
    version = int(ai.get("version", 0)) + 1
    history = list(ai.get("history", []))
    if ai:
        history.append({"version": ai.get("version"), "key": ai.get("key"),
                        **{k: prev.get(k) for k in HISTORY_FIELDS}})  # fmt: skip
    block = {
        "version": version,
        "key": key,
        "answer": digest,  # a new answer for the same packet (asked again) is a new version
        "prompt_version": PROMPT_VERSION,
        "verdict": (verdict or {}).get("verdict"),
        "brief": brief,
        "overview": overview,
        "claims": answer["evidence"],
        # what this answer's prose calls its cells, where a cell has or gets another name
        "cell_names": {**name_memory.called(ws.root, facts, given), **routines.cell_names(answer)},
        "techniques": _techniques(facts, rid),
        "history": history,
        **(
            {
                "carried": {
                    k: carried[k]
                    for k in ("from", "decision", "reasons", "question")
                    if k in carried
                }
            }
            if carried
            else {}
        ),
    }

    def extra(s: dict[str, Any]) -> None:
        s[rid]["ai"] = block

    setter.apply_many(ws, edits, facts, extra)
    out: dict[str, Any] = {"version": version, "unchanged": False, "skipped_cells": skipped,
                           "kept_name": keep}  # fmt: skip
    out["requeued"] = _requeue(ws, facts, sem, rid, prev, answer) if ai else []
    out["questions"] = _log_questions(ws, rid, version, key, answer)
    out["findings"] = _log_findings(ws, rid, version, key, answer)
    out["requeued"] += _callee_feedback(ws, facts, sem, rid, answer)
    out["proposals"] = _file_proposals(ws, answer)
    return out


def _requeue(
    ws: Workspace,
    facts: Facts,
    sem: dict[str, Any],
    rid: str,
    prev: dict[str, Any],
    answer: dict[str, Any],
) -> list[str]:
    if meaning(prev) == meaning(answer):
        return []
    recs = {r.id: r.data for r in facts.of("routine")}
    callers = sorted(c for c, d in recs.items() if rid in routine_queue.callees(d, set(recs)))
    out = []
    for c in callers:
        v = routine_queue.version_of(sem, c)
        if c != rid and v > 0:
            append_jsonl(routine_queue.requeue_path(ws.root),
                         {"subject": c, "because": rid, "version": v, "at": now()})  # fmt: skip
            out.append(c)
    return out


def _callee_feedback(
    ws: Workspace, facts: Facts, sem: dict[str, Any], rid: str, answer: dict[str, Any]
) -> list[str]:
    """`callee_draft` findings re-queue the callee they are about, when it has a draft:
    the callee is asked again with the finding in its packet."""
    out = []
    for f in answer["findings"]:
        if f["kind"] != routine_queue.CALLEE_DRAFT:
            continue
        callee = routines.callee_of_finding(f, facts, rid)
        if callee and routine_queue.version_of(sem, callee) > 0:
            routine_queue.file_feedback(ws.root, sem, callee, rid, f["text"], f["cites"])
            out.append(callee)
    return out


def _log_questions(ws: Workspace, rid: str, version: int, key: str, answer: dict[str, Any]) -> int:
    for q in answer["open_questions"]:
        append_jsonl(
            unknowns_path(ws.root),
            {
                "kind": "routine_question",
                "subject": rid,
                "question": q["question"],
                "cites": q["cites"],
                "version": version,
                "key": key,
                "at": now(),
            },
        )
    return len(answer["open_questions"])


def _log_findings(ws: Workspace, rid: str, version: int, key: str, answer: dict[str, Any]) -> int:
    for f in answer["findings"]:
        append_jsonl(findings_path(ws.root),
                     {"kind": f["kind"], "text": f["text"], "cites": f["cites"], "subject": rid,
                      "version": version, "key": key, "at": now()})  # fmt: skip
    return len(answer["findings"])


def _file_proposals(ws: Workspace, answer: dict[str, Any]) -> list[str]:
    from rc64.proposals import commands, filing  # noqa: PLC0415

    out = []
    for p in answer["proposals"]:
        opts = {o["name"]: o["value"] for o in p["options"]}
        body = commands.build(p["command"], list(p["words"]),
                              {k: opts.get(k) for k in routines.PROPOSAL_OPTS})  # fmt: skip
        try:
            got = filing.file(ws, body, list(p["evidence"]), p["why"], "routine-analyst")
            out.append(str(got.proposal["id"]))
        except filing.NotFiled as exc:
            out.append(f"not filed: {exc}")
    return out


def current(ws: Workspace, rid: str) -> dict[str, Any] | None:
    rec = ws.semantics().get(rid)
    return rec if isinstance(rec, dict) and isinstance(rec.get("ai"), dict) else None

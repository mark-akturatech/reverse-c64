"""Checks carried when the answer they check did not change.

A check's key moves with its packet: the second naming's with the analyst's packet, the blind
naming's with the stripped code, the prediction's with the names and comments. Each check reads
only part of the answer it checks, so it is asked again only when that part changed:

- `second` and `blind`: the label's words (`agreement` level `same`: a reworded purpose under the
  same name is no new name);
- `predict`: those and the header's meaning (registers required, preserved and mutated, an
  abnormal exit; `routine_write.meaning`), with the callees' names;
- `verify`: the claims (evidence with their cites), the header and the comments: everything the
  claim-verifier checks against the facts.

A carried check is stored under its new key as `source: carried` with the key it came from and
why; it is graded again from the facts as they are now (grading is free), so a changed fact
still shows in its result.
"""

from __future__ import annotations

from typing import Any

from rc64.ai.routine_write import meaning


def _norm(s: Any) -> str:
    return " ".join(str(s or "").split())


def basis(kind: str, answer: dict[str, Any]) -> Any:
    """The part of an analyst answer a check of `kind` reads."""
    head = (_norm(answer.get("label")), _norm(answer.get("purpose")))
    if kind in ("second", "blind"):
        return head
    if kind == "predict":
        return (*head, sorted(meaning(answer).items()))
    return (
        *head,
        _norm(answer.get("header")),
        sorted((_norm(c.get("at")), _norm(c.get("text"))) for c in answer.get("comments", [])),
        sorted((_norm(c.get("at")), _norm(c.get("text"))) for c in answer.get("blocks", [])),
        sorted((_norm(e.get("claim")), tuple(sorted(e.get("cites", []))))
               for e in answer.get("evidence", [])),
    )  # fmt: skip


def same_basis(kind: str, old: dict[str, Any], new: dict[str, Any]) -> bool:
    """What a check of `kind` reads of the answer is unchanged: for the namings and the
    prediction a label with the same words (`agreement` level `same`: a reworded purpose is not a
    new name), for the prediction also the header's meaning; for the verdict every claim."""
    if kind in ("second", "blind", "predict"):
        from rc64.ai import agreement  # noqa: PLC0415

        if agreement.compare(old, new)["level"] != "same":
            return False
        return kind != "predict" or meaning(old) == meaning(new)
    return bool(basis(kind, old) == basis(kind, new))


def _callee_names(text: str) -> list[str]:
    """The callee names of a prediction packet (its `## callees` lines, names only)."""
    out, on = [], False
    for ln in text.splitlines():
        if ln.startswith("## "):
            on = ln.startswith("## callees")
            continue
        if on and ln.startswith("- "):
            out.append(ln[2:].split(":", 1)[0])
    return sorted(out)


def carry(  # noqa: PLR0913
    store: Any, ws_root: Any, sem: dict[str, Any], kind: str, task: str, rid: str, key: str,
    keytext: str, tier: str, actions: list[list[str]],
) -> dict[str, Any] | None:  # fmt: skip
    """Store the routine's last `kind` check again under `key` when the answer it checked is
    unchanged for that check (the blind naming: when its packet changed only in context, by
    the triage), and return the carried record; None when the check must be asked."""
    from rc64.ai import answers, packet_archive, routine_checks, triage  # noqa: PLC0415

    recs = store.records()
    idx = [i for i, r in enumerate(recs) if r.get("task") == task and r.get("subject") == rid
           and r.get("outcome") == "accepted" and r.get("key") != key
           and r.get("prompt_version") == routine_checks.CHECKS_VERSION
           and (kind != "second" or r.get("tier") == tier)]  # fmt: skip
    if not idx:
        return None
    prev = recs[idx[-1]]
    old = packet_archive.load(ws_root, prev["key"])
    if kind == "blind":
        if old is None:
            return None
        t = triage.decide(old, keytext, prev["answer"])
        if t.decision != triage.CARRY:
            return None
        why = "the stripped code is unchanged (context only): " + "; ".join(t.reasons)[:400]
    else:
        checked = next((r for r in reversed(recs[: idx[-1]]) if r.get("task") == "routine"
                        and r.get("subject") == rid and r.get("outcome") == "accepted"),
                       None)  # fmt: skip
        ai = (sem.get(rid) or {}).get("ai") or {}
        cur = answers.lookup(store, str(ai.get("key"))) if ai.get("key") else None
        if checked is None or cur is None or cur.get("task") != "routine":
            return None
        if not same_basis(kind, checked["answer"], cur["answer"]):
            return None
        if kind == "predict" and (old is None or _callee_names(old) != _callee_names(keytext)):
            return None
        what = "label and purpose" if kind == "second" else "label, purpose and meaning"
        why = f"the {kind} check reads the answer's {what}: unchanged" + (
            "; the callees' names too" if kind == "predict" else "")  # fmt: skip
    rec = answers.make(task, rid, keytext, prev["answer"],
                       prompt_version=routine_checks.CHECKS_VERSION, actions=actions,
                       model=prev.get("model"), tier=prev.get("tier"), effort=prev.get("effort"),
                       source="carried")  # fmt: skip
    rec["carried"] = {"from": prev["key"], "decision": "carry", "reasons": [why]}
    store.put(rec, keytext)
    packet_archive.save(ws_root, key, keytext)
    return dict(rec)

"""Moved answers carried, questioned or re-asked.

When a routine's or a variable group's packet key misses, the last accepted answer recorded for
the same subject is triaged against the keyed text it was asked on (`packet_archive`):

- `carry`: stored again under the new key as `source: carried`, with the key it came from, the
  triage's reasons and the diff (never as freshly asked: no model, no tokens, the call logged as
  `carried`), then written from the store as any hit;
- `question`: one cheap call (the `change-judge` agent at the tier `checks.triage` gives, Opus at
  low effort) with the old answer and the diff: "does this change your answer? which part?"; a
  `no` carries (the question's key kept with it), a `yes` re-asks;
- `reask`: the analyst (or the variable namer) is asked as before.

An answer that fails today's free checks is never carried. Nothing here calls a model.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from rc64.ai import answers, packet_archive, triage
from rc64.ai.overview import Finding, schema_findings
from rc64.semantics import shown

VERSION = "triage/1"
REWRITE = "rewrite-"  # (the final rewrite: one series per context, `rewrite-<context>`)


class _Tasks(dict[str, str]):
    def __missing__(self, task: str) -> str:
        if task.startswith(REWRITE):
            return f"{task}-triage"
        raise KeyError(task)


TASKS = _Tasks({
    "routine": "routine-triage",
    "variables": "variables-triage",
    "data": "data-triage",
    "overview": "overview-triage",
    "brief": "brief-triage",
    "pokes": "pokes-triage",
    "architect": "architect-triage",
    # the doc-writer's docs, one series per doc
    **{f"doc-{d}": f"doc-{d}-triage" for d in ("workings", "interesting", "bugs", "readme")},
    "bugs": "bugs-triage",
})  # fmt: skip
S = "str"
QUESTION: dict[str, Any] = {
    "subject": S,
    "changes": ("enum", ("yes", "no")),
    "parts": [S],
    "why": S,
}
HEAD = (
    "An answer was given on an earlier packet. The packet has changed since; below are the "
    "answer and every changed line of the packet, each under its section with rc64's class "
    "(context, wording, cited: about something the answer cites or names). Decide whether the "
    "change would change the answer: its name, purpose, header or any claim. Answer `no` only "
    "when every part of the answer still holds as written; else `yes` and list the parts (for "
    "example `label`, `purpose`, `header`, `comments[2]`, `evidence[0]`, a cell) that change."
)


REASK = {"routine": "routine-reask", "variables": "variables-reask", "data": "data-reask"}


def top_tier(store: answers.Store, task: str, subject: str) -> str | None:
    """The highest tier an answer of `task` for `subject` was accepted at (what the ladder had
    to climb to for it; carried records keep the tier of the answer they carry)."""
    from rc64.ai.tiers import TIER_NAMES  # noqa: PLC0415

    got = [str(r["tier"]) for r in store.records() if r.get("task") == task
           and r.get("subject") == subject and r.get("outcome") == "accepted"
           and r.get("tier") in TIER_NAMES]  # fmt: skip
    return max(got, key=TIER_NAMES.index) if got else None


def reask_record(task: str, subject: str, keytext: str, got: dict[str, Any],
                 tier: str | None) -> dict[str, Any]:  # fmt: skip
    """A tool record (no model): the moved answer is asked again, starting at `tier`, the
    highest its earlier answers were accepted at. Keyed on the packet, so a replay
    finds it."""
    rec = answers.make(REASK[task], subject, keytext,
                       {"from": got["from"], "tier": tier, "reasons": got["reasons"]},
                       prompt_version=VERSION, source="synthetic")  # fmt: skip
    return rec


def earned(store: answers.Store, task: str, subject: str,
           keytext: str) -> dict[tuple[str, str], str] | None:  # fmt: skip
    """`plan.build`'s `earned` for a packet whose moved answer is asked again: the tier the
    earlier answer was accepted at (None for any other packet)."""
    rec = answers.lookup(store, answers.key(REASK[task], keytext, VERSION))
    tier = (rec or {}).get("answer", {}).get("tier") if rec else None
    kind = {"routine": "routine", "data": "data"}.get(task, "cell")
    return {(kind, subject): str(tier)} if tier else None


def previous(store: answers.Store, task: str, subject: str, key: str) -> dict[str, Any] | None:
    """The last accepted answer of `task` for `subject` under another key."""
    got = None
    recs = store.records()
    old = answers.overtaken(recs)
    for i, r in enumerate(recs):
        if i in old:
            continue
        if (r.get("task") == task and r.get("subject") == subject and r.get("key") != key
                and r.get("outcome") == "accepted"):  # fmt: skip
            got = r
    return got


def assess(ws_root: Any, store: answers.Store, task: str, subject: str, text: str, key: str,
           check: Callable[[Any], list[Finding]],
           pv: str | None = None) -> dict[str, Any] | None:  # fmt: skip
    """The triage of the subject's earlier answer for the packet keyed `text`; None when there
    is no earlier answer (a first ask). `pv`: today's prompt version; an answer asked under
    other instructions is asked again."""
    prev = previous(store, task, subject, key)
    if prev is None:
        return None
    out: dict[str, Any] = {"from": prev["key"], "prev": prev}
    if pv is not None and prev.get("prompt_version") not in (None, pv):
        return {**out, "decision": triage.REASK, "diff": "", "reasons": [
            f"the prompt changed ({prev['prompt_version']} -> {pv})"]}  # fmt: skip
    old = packet_archive.load(ws_root, prev["key"])
    if old is None:
        return {**out, "decision": triage.REASK, "reasons": ["no archived packet for the "
                "earlier answer: nothing to compare"], "diff": ""}  # fmt: skip
    names = shown.retired_in(ws_root)  # (the architect's renames are no change)
    t = triage.decide(shown.unretire(old, names), shown.unretire(text, names), prev["answer"])
    t = _answered_again(ws_root, store, prev, text, t)
    out.update(decision=t.decision, reasons=t.reasons, diff=t.diff(),
               classes=t.summary()["classes"], triage=t)  # fmt: skip
    if t.decision != triage.REASK:
        # (checked as written today: a name the architect retired stands renamed, so a word
        # banned since in the old name is no fault of the answer)
        found = check(json.loads(shown.unretire(json.dumps(prev["answer"]), names)))
        if found:
            out.update(
                decision=triage.REASK,
                reasons=[f"the earlier answer fails today's checks: {found[0].text()}"],
            )
    return out


AGAIN = "asked again"


def _answered_again(ws_root: Any, store: answers.Store, prev: dict[str, Any], text: str,
                    t: triage.Triage) -> triage.Triage:  # fmt: skip
    """`t` without an `asked again` change the answer already answered: a carried answer whose
    original packet (followed back through `carried.from`) showed the same re-ask note was asked
    for it, so a workspace that shows the note again asks nothing new."""
    if not any(c.section == AGAIN and c.cls == "own" for c in t.changes):
        return t
    want = triage.sections(text).get(AGAIN, [])
    keys = {r["key"]: r for r in store.records()}
    seen: set[str] = set()
    r: dict[str, Any] | None = prev
    while r is not None and r["key"] not in seen:
        seen.add(r["key"])
        was = packet_archive.load(ws_root, r["key"])
        if was is not None and triage.sections(was).get(AGAIN, []) == want:
            keep = [c for c in t.changes if c.section != AGAIN]
            top = max((triage.ORDER[c.cls] for c in keep), default=0)
            return triage.Triage(
                triage.REASK if top == 2 else triage.QUESTION if top == 1 else triage.CARRY, keep
            )
        r = keys.get(str((r.get("carried") or {}).get("from", "")))
    return t


def question_text(task: str, subject: str, got: dict[str, Any]) -> str:
    ans = json.dumps(got["prev"]["answer"], indent=1, sort_keys=True, ensure_ascii=False)
    return "\n".join([
        f"# rc64 triage question ({VERSION}): {task} {subject}",
        HEAD, "", f"Your answer's `subject`: `{subject}`.", "", "## the earlier answer", ans, "",
        "## what changed in the packet (- old line, + new line)", got["diff"] or "(nothing)", "",
    ])  # fmt: skip


def question_key(task: str, text: str) -> str:
    return answers.key(TASKS[task], text, VERSION)


def check_question(answer: Any, subject: str) -> list[Finding]:
    out: list[Finding] = []
    schema_findings(answer, QUESTION, "", out)
    if (
        not out
        and answer["subject"] != subject
        and not str(answer["subject"]).endswith(f" {subject}")
    ):  # (the title's "<task> <subject>" taken whole is the same subject)
        out.append(Finding("wrong_subject", "subject", f"the answer is for {answer['subject']}"))
    return out


def carried(task: str, subject: str, keytext: str, prompt_version: str, got: dict[str, Any],
            actions: list[list[str]], question: str | None = None) -> dict[str, Any]:  # fmt: skip
    """The carried record: the earlier answer under the new key, with where it came from."""
    prev = got["prev"]
    rec = answers.make(task, subject, keytext, prev["answer"], prompt_version=prompt_version,
                       actions=actions, model=prev.get("model"), tier=prev.get("tier"),
                       effort=prev.get("effort"), source="carried")  # fmt: skip
    rec["carried"] = {"from": got["from"], "decision": got["decision"],
                      "reasons": got["reasons"], "diff": got["diff"],
                      **({"question": question} if question else {})}  # fmt: skip
    return rec


def outcome(store: answers.Store, task: str, subject: str, got: dict[str, Any]) -> dict[str, Any]:
    """What to do now: `carry` (a triage carry, or a question answered no), `ask` (the question,
    not answered yet) or `reask` (with why); `question` the question's text and key."""
    if got["decision"] == triage.CARRY:
        return {"do": "carry"}
    if got["decision"] == triage.REASK:
        return {"do": "reask"}
    text = question_text(task, subject, got)
    k = question_key(task, text)
    rec = answers.lookup(store, k)
    if rec is None or rec.get("outcome") != "accepted":
        return {"do": "ask", "question": text, "question_key": k}
    ans = rec["answer"]
    if ans.get("changes") == "no":
        return {"do": "carry", "question_key": k}
    return {"do": "reask", "question_key": k, "parts": ans.get("parts", []), "why": ans.get("why")}

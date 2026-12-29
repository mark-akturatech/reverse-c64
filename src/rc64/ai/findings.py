"""The findings view: the findings log as it stands today.

Every AI pass appends what it finds to `.rc64/ai/findings.jsonl` and nothing removes a line,
so a routine answered three times has three answers' findings there. The view keeps, per
subject, only the lines of the subject's current written answer (its `ai.key`, or the key the
current answer was carried from), drops `callee_draft` (a request to the analyst, not a
finding) and repeats, and shows the text with today's names. It is the input of every doc
packet and of `CHEATS.md`. Nothing here calls a model or writes anything.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from rc64.ai.routine_write import findings_path
from rc64.facts import Facts

KINDS = ("technique", "oddity", "game_variable", "cut_content", "bug")
LEFT_OUT = ("callee_draft",)


def read_log(ws_root: Path) -> list[dict[str, Any]]:
    p = findings_path(ws_root)
    if not p.is_file():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def current_keys(sem: dict[str, Any]) -> dict[str, set[str]]:
    """Subject (a routine, cell, object or group) -> the keys of its current written answer:
    the answer's own key and the key it was carried from."""
    out: dict[str, set[str]] = {}
    for k, v in sem.items():
        if k.startswith("_") or not isinstance(v, dict) or not isinstance(v.get("ai"), dict):
            continue
        a = v["ai"]
        keys = {str(a.get("key"))} | {str((a.get("carried") or {}).get("from"))}
        out.setdefault(k, set()).update(keys)
        if a.get("group"):
            out.setdefault(str(a["group"]), set()).update(keys)
    return out


def current(ws_root: Path, facts: Facts, today: bool = True) -> list[dict[str, Any]]:
    """The current findings in log order, each with `id` (`finding:` and a hash of its kind,
    subject and text as logged: the same when names change later), `name` (the subject's name
    today) and its text with today's names (`today` False: as logged, what a packet's key
    reads, so a later rename does not move it)."""
    from rc64.semantics.shown import names_of  # noqa: PLC0415

    sem = facts.semantics
    from rc64.ai import bugs  # noqa: PLC0415

    keys = current_keys(sem)
    hunt = {rid: {str(r.get("key"))} for rid, r in bugs.records(sem).items()}
    hunted = bugs.hunted(sem)
    corrected = ((sem.get("_program") or {}).get("answers") or {}).get("findings") or {}
    names = names_of(facts)
    seen: set[tuple[str, str, str]] = set()
    out: list[dict[str, Any]] = []
    for rec in read_log(ws_root):
        kind, subject = str(rec.get("kind")), str(rec.get("subject"))
        if kind in LEFT_OUT or kind not in KINDS:
            continue
        mine = hunt if rec.get("pass") == "bugs" else keys
        if str(rec.get("key")) not in mine.get(subject, set()):
            continue
        raw = str(rec.get("text") or "")
        sig = (kind, subject, raw)
        if sig in seen:
            continue
        seen.add(sig)
        fid = hashlib.sha256("\0".join(sig).encode()).hexdigest()[:8]
        said = corrected.get(f"finding:{fid}", raw)
        if said is None:
            continue  # (an answer to an open question took it back)
        text = names.text(said) if today else said
        verdict = hunted.get(str(rec.get("bug") or f"finding:{fid}")) if kind == "bug" else None
        out.append({
            **({"bug": rec["bug"]} if rec.get("bug") else {}),
            **({"hunt": verdict} if verdict else {}),
            "id": f"finding:{fid}", "kind": kind, "subject": subject,
            "name": subject_name(sem, subject) if today else subject, "text": text,
            "cites": list(rec.get("cites") or []),
            **{k: rec[k] for k in ("role", "label", "cut") if k in rec},
        })  # fmt: skip
    return out


def subject_name(sem: dict[str, Any], subject: str) -> str:
    """A subject as a reader knows it: its label today, else its address."""
    rec = sem.get(subject)
    if isinstance(rec, dict) and rec.get("label"):
        return str(rec["label"])
    return "$" + subject.rsplit("$", 1)[-1] if "$" in subject else subject


def by_kind(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {k: [] for k in KINDS}
    for r in rows:
        out[r["kind"]].append(r)
    return out


def lines(rows: list[dict[str, Any]]) -> list[str]:
    out = []
    for kind, mine in by_kind(rows).items():
        out.append(f"## {kind} ({len(mine)})")
        out += [f"[{r['id']}] {r['name']} ({r['subject']}): {r['text']} "
                f"[{', '.join(r['cites'])}]" for r in mine]  # fmt: skip
        out.append("")
    return out

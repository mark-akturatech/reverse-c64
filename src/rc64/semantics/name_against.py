"""A name that contradicts the purpose kept beside it.

A later pass may rename a cell or a routine and leave the purpose as an earlier answer wrote it.
When the two then say opposite things (`style/opposites.py`), one is wrong, and nobody asked. Every
write of the semantics files such a pair as a review item (kind `UNCERTAIN`, where `purpose`) on its
record. The item stands in the packet of whoever named the thing, inside its key: the packet moves,
the triage asks one question ("does this change your answer?"), and only a yes asks the pass again.

An item is resolved, never deleted: by a purpose and a name that agree, or by an answer given since
it was filed, which had it in front of it. The packet keeps showing a resolved one, so the key of
the answer that settled it stays.
"""

from __future__ import annotations

import hashlib
from typing import Any

from rc64.style import opposites

WHERE = "purpose"
SECTION = "## name against purpose"
KEYS = ("r:", "d:", "u:", "v:")
AGREE = "the name and the purpose agree now"
ASKED = "asked since: the answer keeps both"


def _items(rec: dict[str, Any], field: str) -> list[dict[str, Any]]:
    return [it for it in rec.get(field) or [] if it.get("where") == WHERE]


def _item(rec: dict[str, Any]) -> dict[str, Any] | None:
    """The item for what stands on `rec` now, or None when name and purpose do not disagree."""
    label, purpose = str(rec.get("label") or ""), str(rec.get("purpose") or "")
    o = opposites.check(label, purpose) if label and purpose else None
    if o is None:
        return None
    text = f'{label} says {o.name}, its purpose says {o.said}: "{o.clause}"'
    it = {"kind": "UNCERTAIN", "where": WHERE, "text": text,
          "id": hashlib.sha256(text.encode()).hexdigest()[:12],
          "source": {"key": (rec.get("ai") or {}).get("key")}}  # fmt: skip
    if rec.get("name_history"):
        it["reason"] = "renamed after the purpose was written"
    return it


def file(sem: dict[str, Any]) -> None:
    """File, keep or resolve the item of every record (in place)."""
    for key, rec in sem.items():
        if key[:2] not in KEYS or not isinstance(rec, dict):
            continue
        now, was = _item(rec), _items(rec, "review")
        if now is None and not was:
            continue
        left = [it for it in rec.get("review") or [] if it.get("where") != WHERE]
        done = list(rec.get("review_resolved") or [])
        known = {it.get("id") for it in done}
        for it in was:
            if now is None or it["id"] != now["id"]:
                done.append({**it, "resolution": AGREE if now is None else "renamed again"})
            elif it["source"]["key"] != now["source"]["key"]:
                done.append({**it, "resolution": ASKED})
                known.add(it["id"])
            else:
                left.append(it)
                known.add(it["id"])
        if now is not None and now["id"] not in known:
            left.append(now)
        for field, items in (("review", left), ("review_resolved", done)):
            if items:
                rec[field] = items
            else:
                rec.pop(field, None)


def open_items(rec: dict[str, Any]) -> list[dict[str, Any]]:
    return _items(rec, "review")


def standing(sem: dict[str, Any]) -> list[tuple[str, str, str]]:
    """(key, name, what is wrong) of every record whose name and purpose disagree and no answer
    has looked at since."""
    out = []
    for key, rec in sorted(sem.items()):
        if key[:2] not in KEYS or not isinstance(rec, dict):
            continue
        it = _item(rec)
        if it is not None and it["id"] not in {x.get("id") for x in _items(rec, "review_resolved")}:
            out.append((key, str(rec["label"]), str(it["text"])))
    return out


def packet_lines(sem: dict[str, Any], keys: list[str]) -> list[str]:
    """The packet's section for these records, as filed (part of the key); none for most."""
    out = []
    for key in keys:
        rec = sem.get(key) or {}
        items = {it["id"]: it for f in ("review_resolved", "review") for it in _items(rec, f)}
        for it in items.values():
            why = f" ({it['reason']})" if it.get("reason") else ""
            out.append(f"- {key}: {it['text']}{why}")
    if not out:
        return []
    return [f"{SECTION} (they say opposite things: read the code, then give the purpose, or the "
            "name, that is right)", *out, ""]  # fmt: skip


def section(sem: dict[str, Any], keys: set[str]) -> list[str]:
    """`packet_lines` for a group's packet, whose sections start with a blank line."""
    got = packet_lines(sem, sorted(keys))
    return ["", *got[:-1]] if got else []

"""The names a stored answer's prose uses that the program no longer has.

An answer names cells and routines as its packet showed them that day. Carried over from an
earlier run, or outlived by a later naming, its prose then says `cnt__event_countdown` for a cell
called something else now, and nothing in the workspace knows the old name. The answer store does:
the answer that gave the name says which cell, object or routine got it. A write keeps those
beside the answer (`ai.cell_names`), so every place that shows the prose shows today's name
(`semantics/shown.py`), with no model asked.

A name is taken from the store only when it is certain: the last subject it was given to before
the answer was recorded, or the only subject it was ever given to.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from rc64.ai import answers
from rc64.facts import Facts
from rc64.semantics import shown

WORD = re.compile(r"\b[a-z][a-z0-9]*_[a-z0-9_]*[a-z0-9]\b")
TASKS = ("routine", "variables", "data", "architect")


def given(rec: dict[str, Any]) -> list[tuple[str, str]]:
    """(name, subject address `$XXXX`) of every name an accepted answer gave."""
    a = rec.get("answer")
    if rec.get("outcome") != "accepted" or rec.get("task") not in TASKS or not isinstance(a, dict):
        return []
    out: list[tuple[Any, Any]] = []
    if rec["task"] == "routine":
        out.append((a.get("label"), rec.get("subject")))
        out += [(c.get("name"), c.get("cell")) for c in a.get("cells") or []]
    elif rec["task"] == "variables":
        out += [(c.get("label"), c.get("cell")) for c in a.get("cells") or []]
    elif rec["task"] == "data":
        out += [(o.get("label"), o.get("object")) for o in a.get("objects") or []]
    else:
        out += [(r.get("label"), r.get("subject")) for r in a.get("renames") or []]
    return [(str(n), str(s).split(":")[-1].upper()) for n, s in out if n and s]


_SEEN: dict[str, tuple[int, str, dict[str, list[tuple[int, str]]]]] = {}


def _index(path: Path, recs: list[dict[str, Any]]) -> dict[str, list[tuple[int, str]]]:
    """name -> (place in the store, address), kept while the store only grew."""
    last = str(recs[-1].get("key")) if recs else ""
    hit = _SEEN.get(str(path))
    if hit is not None and hit[0] == len(recs) and hit[1] == last:
        return hit[2]
    out: dict[str, list[tuple[int, str]]] = {}
    for i, r in enumerate(recs):
        for name, at in given(r):
            out.setdefault(name, []).append((i, at))
    _SEEN[str(path)] = (len(recs), last, out)
    return out


def _own(x: Any) -> set[str]:
    """The names the answer itself gives."""
    if isinstance(x, list):
        return {n for v in x for n in _own(v)}
    if not isinstance(x, dict):
        return set()
    mine = {str(x[k]) for k in ("label", "name") if isinstance(x.get(k), str)}
    return mine.union(*(_own(v) for v in x.values()))


def _asked_at(recs: list[dict[str, Any]], answer: Any) -> int:
    """Where the store first holds this answer (its end for one not recorded)."""
    want = json.dumps(answer, sort_keys=True)
    label = answer.get("label") if isinstance(answer, dict) else None
    for i, r in enumerate(recs):
        a = r.get("answer")
        if (isinstance(a, dict) and r.get("outcome") == "accepted" and a.get("label") == label
                and json.dumps(a, sort_keys=True) == want):  # fmt: skip
            return i
    return len(recs)


def called(ws_root: Path, facts: Facts, answer: Any) -> dict[str, str]:
    """`v:$XXXX` -> the name the answer's prose uses for it, for names that are nothing in the
    program now, that it does not give itself and that an earlier answer in the store gave."""
    names = shown.names_of(facts)
    text = json.dumps(answer, ensure_ascii=False)
    words = {w for w in WORD.findall(text)
             if w not in names.current | names.given | names.tools
             and names.resolve(w) is None} - _own(answer)  # fmt: skip
    if not words:
        return {}
    try:
        path = answers.store_path(ws_root)
        recs = answers.Store(path).records()
    except (OSError, answers.AnswerError):
        return {}
    index = _index(path, recs)
    words &= index.keys()
    if not words:
        return {}
    at = _asked_at(recs, answer)
    out: dict[str, str] = {}
    for w in sorted(words):
        rows = index[w]
        before = [a for i, a in rows if i < at]
        subject = before[-1] if before else rows[0][1] if len({a for _i, a in rows}) == 1 else None
        if subject is not None:
            out.setdefault(f"v:{subject}", w)
    return out


def keeps(prev: dict[str, Any], part: dict[str, Any], key: str,
          carried: dict[str, Any] | None, stored: bool = False) -> bool:  # fmt: skip
    """An answer that is accepted and in the store (carried by the triage, or for a packet that is
    as it was), and so is not asked again, does not take today's name away: `part`, its routine,
    cell or object, gets the name `prev` has now. False when the answer is a new one."""
    hist = (prev.get("ai") or {}).get("history", [])
    if not prev.get("label") or not (carried or stored) and key not in {h.get("key") for h in hist}:
        return False
    part["label"] = prev["label"]
    return True

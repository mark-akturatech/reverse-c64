"""The answers without the words about what was removed.

No model is asked: a sentence that speaks of a removed thing by its name, or of the crack, goes; an
item, a heading or a comment left empty goes with it. The stored answers never change. The word
stays where the start of the program is told (`TOLD`).
"""

from __future__ import annotations

import re
from typing import Any

from rc64.analyze.util import parse_hex
from rc64.semantics import layers

CRACK = re.compile(r"\b(?:crack(?!l)\w*|cracktro\w*|trainers?\b|trained by|trainer menu)|"
                   r"\bearlier stage\b", re.I)  # fmt: skip
SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z`'\"(?])")
CLAUSE = re.compile(r"(?<=[;])\s+")
WORD = re.compile(r"\b[A-Za-z_]\w*\b")
HEADING = re.compile(r"^[A-Z][A-Za-z ]*:$")
ITEM = re.compile(r"^\s*- ")
PLACE = re.compile(r"^(?:[a-z_]+:)?\$([0-9A-F]{4})\b")
KEEPS = frozenset({"start", "research", *layers.ALL})  # parts of `_program` left as they are
TOLD = ("docs/start.md", "docs/REMOVED.md", "README.md")
IDS = ("id", "key", "subject", "object", "cell", "addr", "at", "start", "entry", "routine")
PROSE = ("text", "claim", "what", "purpose", "title", "why", "caption", "question", "meaning",
         "term")  # fmt: skip
LISTS = ("routines", "cites", "evidence", "reasons")


def healed(sem: dict[str, Any], project: dict[str, Any]) -> dict[str, Any]:
    """Without the comments on instructions a stage before the program had changed: they are about
    its instruction, and the program's own is back."""
    pokes = ((project.get("provenance") or {}).get("changes") or {}).get("pokes") or []
    at = {parse_hex(p["addr"]) for p in pokes if isinstance(p, dict) and p.get("addr")}
    if not at:
        return sem
    out = {}
    for k, v in sem.items():
        if isinstance(v, dict) and not k.startswith("_"):
            v = {f: {a: t for a, t in x.items() if parse_hex(a) not in at}
                 if f in ("comments", "blocks") and isinstance(x, dict) else x
                 for f, x in v.items()}  # fmt: skip
        out[k] = v
    return out


def rehomed(sem: dict[str, Any], homes: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """With the program's own code that was part of a stage's routine under its own address. A crack
    that jumps to the start-up code makes one routine of both, and what an answer said about that
    code is in the record of the crack's part. `homes`: routine -> `from`, that record, and `spans`,
    its code. The remark at its first instruction becomes its header."""
    out = dict(sem)
    for key, h in homes.items():
        was, at = sem.get(h["from"]), key.removeprefix("r:")
        if not isinstance(was, dict) or (sem.get(key) or {}).get("label"):
            continue
        spans = [(parse_hex(a), parse_hex(b)) for a, b in h["spans"]]

        def own(rows: Any, spans: list[tuple[int, int]] = spans) -> dict[str, str]:
            return {a: t for a, t in (rows or {}).items()
                    if any(s <= parse_hex(a) < e for s, e in spans)}  # fmt: skip

        blocks = own(was.get("blocks"))
        head = blocks.pop(at, "")
        name = (sem.get(f"l:{at}") or {}).get("label")
        got = {k: was[k] for k in ("status", "module", "ai", "evidence") if k in was}
        got |= {"comments": own(was.get("comments")), "blocks": blocks, **(sem.get(key) or {})}
        got |= {"label": name} if name else {}
        if head:
            got |= {"header": head, "purpose": SENTENCE.split(head)[0]}
        out[key] = got
        out["_program"] = _beside(out.get("_program") or {}, h["from"], key)
    return out


def _beside(v: Any, old: str, new: str) -> Any:
    """`new` in every list that names `old`: the module of the one is the other's."""
    if isinstance(v, dict):
        return {k: _beside(x, old, new) for k, x in v.items()}
    if isinstance(v, list):
        out = [_beside(x, old, new) for x in v]
        return [*out, new] if old in v and new not in v else out
    return v


class Scrub:
    def __init__(self, state: dict[str, Any]) -> None:
        from rc64.clean.view import cells  # noqa: PLC0415

        self.gone = cells(state["gone"])
        self.names = frozenset(state.get("names") or [])
        self.crack = bool(state.get("crack"))

    def speaks(self, text: str) -> bool:
        """The text is about something removed."""
        if self.crack and CRACK.search(text):
            return True
        return any(w in self.names for w in WORD.findall(text))

    def text(self, s: str) -> str:
        if not self.speaks(s):
            return s
        lines: list[str] = []
        for ln in s.split("\n"):
            if not self.speaks(ln):
                lines.append(ln)
                continue
            m = ITEM.match(ln)
            head = m.group(0) if m else ""
            body = " ".join(x for x in SENTENCE.split(ln[len(head) :]) if not self.speaks(x))
            if body.strip():
                lines.append(head + body)
        out: list[str] = []
        for i, ln in enumerate(lines):
            after = lines[i + 1] if i + 1 < len(lines) else ""
            if HEADING.match(ln) and not ITEM.match(after) and self._items(s, ln):
                continue
            out.append(ln)
        return "\n".join(out)

    @staticmethod
    def _items(s: str, head: str) -> bool:
        was = s.split("\n")
        i = was.index(head) if head in was else -1
        return 0 <= i < len(was) - 1 and ITEM.match(was[i + 1]) is not None

    def removed(self, v: Any) -> bool:
        """An id, or a row about one, whose address was removed."""
        if isinstance(v, str):
            m = PLACE.match(v)
            return m is not None and int(m.group(1), 16) in self.gone
        return isinstance(v, dict) and any(self.removed(v[k]) for k in IDS
                                           if isinstance(v.get(k), str))  # fmt: skip

    def walk(self, v: Any) -> Any:
        """None: nothing is left of it."""
        if isinstance(v, str):
            got = self.text(v)
            return got if got.strip() or not v.strip() else None
        if isinstance(v, list):
            out = [self.walk(x) for x in v if not self.removed(x)]
            return [x for x in out if x is not None]
        if isinstance(v, dict):
            new = {k: self.walk(x) for k, x in v.items() if not self.removed(k)}
            if any(new.get(k) is None and isinstance(v.get(k), str) for k in PROSE if k in v):
                return None  # (its own statement was about what was removed)
            return {k: "" if x is None and isinstance(v[k], str) else x  # (its readers expect it)
                    for k, x in new.items() if x is not None or v[k] is None
                    or isinstance(v[k], str)}  # fmt: skip
        return v


def semantics(sem: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    s = Scrub(state)
    if not s.gone and not s.crack:
        return sem
    out: dict[str, Any] = {}
    for key, v in sem.items():
        if s.removed(key):
            continue
        if key == "_program" and isinstance(v, dict):
            out[key] = {k: x if k in KEEPS else s.walk(x) or {} for k, x in v.items()}
            for k in layers.ALL:
                if k in v:
                    out[key][k] = _contexts(s, v[k])
        elif isinstance(v, dict) and not key.startswith("_"):
            out[key] = _record(s, v)
        else:
            out[key] = v
    return out


def _record(s: Scrub, v: dict[str, Any]) -> dict[str, Any]:
    out = {k: x for k, x in v.items() if k not in ("ai", "review", "history")}
    if "ai" in v:
        out["ai"] = v["ai"]
    for k in ("purpose", "header"):
        if isinstance(v.get(k), str):
            out[k] = s.text(v[k])
    for k in ("comments", "blocks"):
        if isinstance(v.get(k), dict):
            got = {a: s.text(t) for a, t in v[k].items() if not s.removed(a)}
            out[k] = {a: t for a, t in got.items() if t.strip()}
    if v.get("review"):
        out["review"] = s.walk(v["review"]) or []
    return out


def _contexts(s: Scrub, v: Any) -> Any:
    """The rewrites' own records: file headers and tables."""
    if not isinstance(v, dict) or not isinstance(v.get("contexts"), dict):
        return v
    done = {}
    for c, r in v["contexts"].items():
        r = dict(r)
        if isinstance(r.get("file_header"), dict):
            r["file_header"] = {k: s.text(x) if isinstance(x, str) else x
                                for k, x in r["file_header"].items()}  # fmt: skip
        if r.get("tables"):
            r["tables"] = [{**t, "header": s.text(str(t.get("header") or ""))}
                           for t in r["tables"] if parse_hex(t["start"]) not in s.gone]  # fmt: skip
        done[c] = r
    return {**v, "contexts": done}

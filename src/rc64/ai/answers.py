"""Recorded model answers, keyed by the exact input the agent saw.

The key is the SHA-256 of the canonical JSON of `{"task", "prompt_version", "packet"}`. The
store is an append-only JSON-lines file (`.rc64/ai/answers.jsonl` by default); for a key the last
record wins. A lookup in `replay` mode that misses is an error, so a replay never leads to a model
call; `refresh` misses on purpose. Nothing here calls a model or writes facts.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from rc64.store.workspace import file_stamp

SCHEMA = 1
MODES = ("live", "replay", "refresh")
SOURCES = ("live", "synthetic", "carried")  # carried: a moved answer the triage kept
OUTCOMES = ("accepted", "refused", "disagree", "unknown", "error")
KEY = re.compile(r"^sha256:[0-9a-f]{64}$")
FIELDS = (
    "schema", "key", "task", "subject", "prompt_version", "packet_chars", "answer", "actions",
    "model", "tier", "effort", "tokens", "outcome", "recorded", "source",
)  # fmt: skip
TOKENS = ("input", "output", "cache_read", "cache_creation")


class AnswerError(ValueError):
    """A record or a request the store refuses."""


def key(task: str, packet: str, prompt_version: str = "") -> str:
    """The answer key of what the agent saw: task, prompt version and the packet text as is."""
    body = json.dumps(
        {"packet": packet, "prompt_version": prompt_version, "task": task},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return "sha256:" + hashlib.sha256(body.encode("utf-8")).hexdigest()


def mode() -> str:
    m = os.environ.get("RC64_AI_MODE") or "live"
    if m not in MODES:
        raise AnswerError(f"RC64_AI_MODE={m!r} is not one of {', '.join(MODES)}")
    return m


def zero_tokens() -> dict[str, int]:
    return dict.fromkeys(TOKENS, 0)


def tokens_of(raw: Any) -> dict[str, int]:
    """The four token counts from a partial dict (missing counts are 0)."""
    out = zero_tokens()
    if isinstance(raw, dict):
        for k in TOKENS:
            v = raw.get(k, 0)
            if not isinstance(v, int) or v < 0:
                raise AnswerError(f"tokens.{k} must be a count, not {v!r}")
            out[k] = v
    elif raw is not None:
        raise AnswerError("tokens must be an object")
    return out


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def make(
    task: str,
    subject: str,
    packet: str,
    answer: Any,
    *,
    prompt_version: str = "",
    actions: list[list[str]] | None = None,
    model: str | None = None,
    tier: str | None = None,
    effort: str | None = None,
    tokens: dict[str, int] | None = None,
    outcome: str = "accepted",
    source: str = "live",
) -> dict[str, Any]:
    """A complete answer record for `packet`."""
    rec = {
        "schema": SCHEMA,
        "key": key(task, packet, prompt_version),
        "task": task,
        "subject": subject,
        "prompt_version": prompt_version,
        "packet_chars": len(packet),
        "answer": answer,
        "actions": actions or [],
        "model": model,
        "tier": tier,
        "effort": effort,
        "tokens": tokens_of(tokens),
        "outcome": outcome,
        "recorded": now(),
        "source": source,
    }
    check(rec)
    return rec


def check(rec: Any, packet: str | None = None) -> None:
    """Refuse a record with a missing field, a malformed value or a key that is not the
    packet's."""
    if not isinstance(rec, dict):
        raise AnswerError("an answer record is a JSON object")
    missing = [f for f in FIELDS if f not in rec]
    if missing:
        raise AnswerError(f"missing field(s): {', '.join(missing)}")
    if rec["schema"] != SCHEMA:
        raise AnswerError(f"schema {rec['schema']!r} is not {SCHEMA}")
    if not isinstance(rec["key"], str) or not KEY.match(rec["key"]):
        raise AnswerError(f"key {rec['key']!r} is not sha256:<64 hex digits>")
    for f in ("task", "subject", "recorded"):
        if not isinstance(rec[f], str) or not rec[f]:
            raise AnswerError(f"{f} must be a non-empty string")
    if not isinstance(rec["prompt_version"], str):
        raise AnswerError("prompt_version must be a string")
    if rec["source"] not in SOURCES:
        raise AnswerError(f"source {rec['source']!r} is not one of {', '.join(SOURCES)}")
    if rec["outcome"] not in OUTCOMES:
        raise AnswerError(f"outcome {rec['outcome']!r} is not one of {', '.join(OUTCOMES)}")
    acts = rec["actions"]
    if not isinstance(acts, list) or not all(
        isinstance(a, list) and a and all(isinstance(x, str) for x in a) for a in acts
    ):
        raise AnswerError("actions must be a list of non-empty lists of strings")
    tokens_of(rec["tokens"])
    if packet is not None:
        want = key(rec["task"], packet, rec["prompt_version"])
        if want != rec["key"]:
            raise AnswerError(f"key {rec['key']} is not the packet's ({want})")
        if rec["packet_chars"] != len(packet):
            raise AnswerError("packet_chars is not the packet's length")


_READ: dict[str, tuple[tuple[int, int, int], list[dict[str, Any]]]] = {}


class Store:
    """An append-only JSON-lines answer store; the last record for a key wins."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def records(self) -> list[dict[str, Any]]:
        """Every record in store order (a new list; the records are kept while the file is the
        same, so do not change them)."""
        stamp = file_stamp(self.path)
        if stamp == (0, 0, 0) or not self.path.is_file():
            return []
        hit = _READ.get(str(self.path))
        if hit is None or hit[0] != stamp:
            if len(_READ) > 4:
                _READ.clear()
            hit = _READ[str(self.path)] = (stamp, self._parse())
        return list(hit[1])

    def _parse(self) -> list[dict[str, Any]]:
        out = []
        for n, line in enumerate(self.path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise AnswerError(f"{self.path}:{n}: not JSON ({exc.msg})") from None
        return out

    def latest(self) -> dict[str, dict[str, Any]]:
        return {r["key"]: r for r in self.records() if isinstance(r, dict) and "key" in r}

    def get(self, k: str) -> dict[str, Any] | None:
        return self.latest().get(k)

    def put(self, rec: dict[str, Any], packet: str | None = None) -> None:
        check(rec, packet)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")


def overtaken(recs: list[dict[str, Any]]) -> set[int]:
    """The places of carried answers that repeat one no longer the last of its unit (two checkouts'
    records joined): a carry always repeats the last answer of its own store, so one that
    repeats another, and says something else, stands behind an answer that has replaced it."""
    last: dict[tuple[Any, Any], tuple[str, Any]] = {}
    out: set[int] = set()
    for i, r in enumerate(recs):
        if r.get("outcome") != "accepted":
            continue
        unit = (r.get("task"), r.get("subject"))
        came = (r.get("carried") or {}).get("from") if r.get("source") == "carried" else None
        key, said = last.get(unit, (came, None))
        if came and key != came and said != r.get("answer"):
            out.add(i)
            continue
        last[unit] = (str(r.get("key")), r.get("answer"))
    return out


def store_path(ws_root: Path | None, given: str | None = None) -> Path:
    """The store: `given`, else `RC64_AI_ANSWERS`, else the workspace's `.rc64/ai/answers.jsonl`."""
    p = given or os.environ.get("RC64_AI_ANSWERS")
    if p:
        return Path(p)
    if ws_root is None:
        raise AnswerError("no workspace and no --store (or RC64_AI_ANSWERS)")
    return ws_root / ".rc64" / "ai" / "answers.jsonl"


def lookup(store: Store, k: str) -> dict[str, Any] | None:
    """The recorded answer for `k` under the current mode (`refresh` always misses)."""
    if mode() == "refresh":
        return None
    at = os.environ.get("RC64_AI_RECORD")
    if mode() == "replay" and at is not None and at.isdigit():
        # a replay of one stored record (the variable gives its place in the store):
        # that record, not the latest under the key, so an answer asked again under the same key
        # later (a disputed name, a retry) does not stand in for the one recorded first
        recs = store.records()
        i = int(at)
        if i < len(recs) and recs[i].get("key") == k:
            return recs[i]
    return store.get(k)


def settled(store: Store, k: str, attempts_left: int) -> dict[str, Any] | None:
    """What a packet command calls a hit: the recorded answer, but not a refused one while an
    attempt is left (a session that died, or gave up, after a refusal: the next one asks again)."""
    rec = lookup(store, k)
    if rec is not None and rec.get("outcome") == "refused" and attempts_left and mode() == "live":
        return None
    return rec


def batch(store: Store, items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per packet: its key, subject and `hit` or `ask` under the current mode."""
    latest = {} if mode() == "refresh" else store.latest()
    out = []
    for it in items:
        k = key(str(it["task"]), str(it["packet"]), str(it.get("prompt_version") or ""))
        out.append(
            {"key": k, "subject": it.get("subject"), "task": it["task"],
             "status": "hit" if k in latest else "ask"}
        )  # fmt: skip
    return out

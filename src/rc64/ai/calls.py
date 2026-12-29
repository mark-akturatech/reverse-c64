"""The call log and the cost report.

One JSON line per model call in `.rc64/ai/calls.jsonl`: run, task, subject, answer key, tier,
model, effort, tokens, outcome, source (`live`, `cache`, `replay` or `carried`, a moved answer the
triage kept (ai-token-economy); all but `live` cost nothing),
the subagent id and the time. The report groups a log by run.
"""

from __future__ import annotations

import json
import os
from collections import Counter
from pathlib import Path
from typing import Any

from rc64.ai.answers import OUTCOMES, TOKENS, AnswerError, now, tokens_of, zero_tokens

CALL_SOURCES = ("live", "cache", "replay", "carried")


def log_path(ws_root: Path | None, given: str | None = None) -> Path:
    if given:
        return Path(given)
    if ws_root is None:
        raise AnswerError("no workspace and no --log")
    return ws_root / ".rc64" / "ai" / "calls.jsonl"


def entry(
    task: str,
    subject: str,
    *,
    run: str | None = None,
    key: str | None = None,
    tier: str | None = None,
    model: str | None = None,
    effort: str | None = None,
    tokens: dict[str, int] | None = None,
    outcome: str = "accepted",
    source: str = "live",
    agent: str | None = None,
    kb_lookups: list[str] | None = None,
) -> dict[str, Any]:
    if source not in CALL_SOURCES:
        raise AnswerError(f"source {source!r} is not one of {', '.join(CALL_SOURCES)}")
    if outcome not in OUTCOMES:
        raise AnswerError(f"outcome {outcome!r} is not one of {', '.join(OUTCOMES)}")
    return {
        "run": run or os.environ.get("RC64_AI_RUN") or "default",
        "task": task,
        "subject": subject,
        "key": key,
        "tier": tier,
        "model": model,
        "effort": effort,
        # a cache hit or a replay made no call
        "tokens": tokens_of(tokens) if source == "live" else zero_tokens(),
        "outcome": outcome,
        "source": source,
        "agent": agent,
        "at": now(),
        **({"kb_lookups": kb_lookups} if kb_lookups is not None else {}),
    }


def append(path: Path, rec: dict[str, Any]) -> None:
    """Add one line. A tail a power cut left torn (no newline) stays as it is, on its own line."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab+") as fh:
        torn = False
        if fh.tell():
            fh.seek(-1, 2)
            torn = fh.read(1) != b"\n"
        fh.write((("\n" if torn else "") + json.dumps(rec, sort_keys=True) + "\n").encode())


def read(path: Path) -> list[dict[str, Any]]:
    """The log's lines, each with the tokens of its own call. An agent's tokens are read from its
    transcript, which holds all it did so far: one asked to correct its answer is logged again
    with the sum, so what its earlier line counted is taken off (the file stays as it is)."""
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    out = [json.loads(ln) for ln in lines if ln.strip().strip("\0")]  # (NULs: a crash's fill)
    before: dict[str, dict[str, int]] = {}
    for c in out:
        agent, now_ = c.get("agent"), c.get("tokens")
        if c.get("source") != "live" or not agent or not isinstance(now_, dict):
            continue
        was = before.get(agent)
        if was and all(now_.get(k, 0) >= v for k, v in was.items()):
            c["tokens"] = {k: v - was.get(k, 0) for k, v in now_.items()}
        before[agent] = now_
    return out


def report(calls: list[dict[str, Any]], run: str | None = None) -> dict[str, Any]:
    """Per run: calls by source, live calls and tokens per tier and per tier, model and effort,
    calls per outcome."""
    runs: dict[str, dict[str, Any]] = {}
    for c in calls:
        if run is not None and c.get("run") != run:
            continue
        r = runs.setdefault(
            str(c.get("run")),
            {"calls": 0, "by_source": Counter(), "by_outcome": Counter(), "tiers": {},
             "live": {}, "tokens": zero_tokens()},
        )  # fmt: skip
        r["calls"] += 1
        r["by_source"][c.get("source")] += 1
        r["by_outcome"][c.get("outcome")] += 1
        if c.get("source") != "live":
            continue
        k = f"{c.get('tier') or '-'} / {c.get('model') or '-'} / {c.get('effort') or '-'}"
        row = r["live"].setdefault(k, {"calls": 0, "tokens": zero_tokens()})
        tier = r["tiers"].setdefault(c.get("tier") or "-", {"calls": 0, "tokens": zero_tokens()})
        row["calls"] += 1
        tier["calls"] += 1
        t = tokens_of(c.get("tokens"))
        for f in TOKENS:
            row["tokens"][f] += t[f]
            tier["tokens"][f] += t[f]
            r["tokens"][f] += t[f]
    for r in runs.values():
        r["by_source"] = dict(r["by_source"])
        r["by_outcome"] = dict(r["by_outcome"])
    return runs


def _tok(t: dict[str, int]) -> str:
    return (
        f"in {t['input']:,}, out {t['output']:,}, cache read {t['cache_read']:,}, "
        f"cache write {t['cache_creation']:,}"
    )


def _tier_order(key: str) -> int:
    from rc64.ai.tiers import TIER_NAMES  # noqa: PLC0415

    name = key.split(" / ")[0]
    return TIER_NAMES.index(name) if name in TIER_NAMES else len(TIER_NAMES)


def lines(runs: dict[str, dict[str, Any]]) -> list[str]:
    if not runs:
        return ["no model calls logged"]
    out: list[str] = []
    for name, r in runs.items():
        src = r["by_source"]
        out.append(
            f"run {name}: {r['calls']} calls (live {src.get('live', 0)}, cache "
            f"{src.get('cache', 0)}, replay {src.get('replay', 0)}, "
            f"carried {src.get('carried', 0)}); "
            f"tokens {_tok(r['tokens'])}"
        )
        for k, row in sorted(r["tiers"].items(), key=lambda kv: _tier_order(kv[0])):
            out.append(f"  tier {k}: {row['calls']} calls, {_tok(row['tokens'])}")
        for k, row in sorted(r["live"].items(), key=lambda kv: (_tier_order(kv[0]), kv[0])):
            out.append(f"    {k}: {row['calls']} calls, {_tok(row['tokens'])}")
        out.append(
            "  outcomes: "
            + ", ".join(f"{k} {v}" for k, v in sorted(r["by_outcome"].items(), key=str))
        )
    return out

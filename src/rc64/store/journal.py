"""The journal file: runs, each a header line and a body of step and change lines.

    {"run": 2, "at": ..., "rc64": ..., "input_sha256": ..., "rounds": 7, "converged": true,
     "directives": {key: digest}, "directives_changed": ["entries"], "steps": 41,
     "changes": 9120, "body": digest}                     (or "same_as": 1, or "dropped": true)
    {"step": 0, "round": 0, "pass": "load", "after": ["first run"]}
    {"step": 0, "op": "add", "id": "image:main", "type": "image"}
    {"step": 17, "round": 3, "pass": "walk", "after": ["entry"],
     "inputs": {"entry": {"n": 2, "ids": ["entry:$0810", "entry:$1000"]}}}
    {"step": 17, "op": "add", "id": "ins:$1000", "type": "ins"}
    {"step": 18, "op": "change", "id": "r:$1000", "type": "routine", "cause": ["entry:$1000"]}

A journal written before runs existed (one line per change with `round`, `pass` and the cause
types) is read as run 0.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

HEAD = '{"run"'
HEADERS = 64  # run headers kept (a header is a few hundred bytes)


def split_runs(text: str) -> list[tuple[dict[str, Any], str]]:
    """(header, body text) per run, oldest first."""
    if not text.strip():
        return []
    if not text.endswith("\n"):
        text += "\n"
    # (found by position, not line by line: a body is tens of megabytes on a large program)
    starts = [0] if text.startswith(HEAD) else []
    at = text.find("\n" + HEAD)
    while at >= 0:
        starts.append(at + 1)
        at = text.find("\n" + HEAD, at + 1)
    runs: list[tuple[dict[str, Any], str]] = []
    if not starts or starts[0] > 0:
        runs.append(({"run": 0, "legacy": True}, text[: starts[0] if starts else len(text)]))
    for i, s in enumerate(starts):
        nl = text.index("\n", s)
        end = starts[i + 1] if i + 1 < len(starts) else len(text)
        runs.append((json.loads(text[s:nl]), text[nl + 1 : end]))
    return runs


def join_runs(runs: list[tuple[dict[str, Any], str]], bodies: int) -> str:
    """The file text: the last `HEADERS` runs' headers, and the bodies of the last `bodies`
    runs that have one."""
    runs = runs[-HEADERS:]
    keep = set([i for i, (_h, b) in enumerate(runs) if b][-bodies:])
    out = []
    for i, (h, b) in enumerate(runs):
        if b and i not in keep:
            h = {**h, "dropped": True}
            b = ""
        out.append(json.dumps(h) + "\n" + b)
    return "".join(out)


def directive_keys(directives: dict[str, Any]) -> dict[str, str]:
    """A digest per non-empty directive key."""
    return {
        k: hashlib.sha256(json.dumps(v, sort_keys=True).encode()).hexdigest()[:12]
        for k, v in sorted(directives.items())
        if v
    }


def changed_keys(before: dict[str, str] | None, now: dict[str, str]) -> list[str]:
    """The directive keys added, removed or changed since the run before (all on a first run)."""
    if before is None:
        return sorted(now)
    return sorted(k for k in before.keys() | now.keys() if before.get(k) != now.get(k))


def parse(body: str) -> tuple[dict[int, dict[str, Any]], list[dict[str, Any]]]:
    """(steps by number, changes in order) of a run body; a legacy body's lines are changes."""
    steps: dict[int, dict[str, Any]] = {}
    changes: list[dict[str, Any]] = []
    for ln in body.splitlines():
        e = json.loads(ln)
        if "id" in e:
            changes.append(e)
        elif "step" in e:
            steps[e["step"]] = e
    return steps, changes


def changes(text: str, all_runs: bool = False) -> list[dict[str, Any]]:
    """The changes of the latest run with a body (of every kept run: `all_runs`), each with
    `run`, `round` and `pass` from its step."""
    runs = [(h, b) for h, b in split_runs(text) if b]
    out: list[dict[str, Any]] = []
    for h, b in runs if all_runs else runs[-1:]:
        steps, chs = parse(b)
        for e in chs:
            st = steps.get(e.get("step", -1), {})
            out.append(
                {
                    "run": h.get("run", 0),
                    "round": e.get("round", st.get("round")),
                    "pass": e.get("pass", st.get("pass")),
                    "after": st.get("after", []),
                    **e,
                }
            )
    return out


def headers(text: str) -> list[dict[str, Any]]:
    return [h for h, _b in split_runs(text)]

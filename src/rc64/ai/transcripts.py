"""Token usage of a model run, read from Claude Code's own records.

A subagent's transcript is `<config>/projects/<project>/<session>/subagents/agent-<id>.jsonl`
with `agent-<id>.meta.json` beside it. Every assistant line carries `message.usage`; a message
with several content blocks is written as several lines repeating one usage under one
`message.id`, so usage is summed once per id. A `claude -p --output-format json` result holds
`usage` with the same field names.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from rc64.ai.answers import zero_tokens

# transcript usage field -> our token count
USAGE = {
    "input_tokens": "input",
    "output_tokens": "output",
    "cache_read_input_tokens": "cache_read",
    "cache_creation_input_tokens": "cache_creation",
}


class TranscriptError(LookupError):
    """No transcript, or one that cannot be read."""


def projects_dir() -> Path:
    base = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(base) if base else Path.home() / ".claude") / "projects"


def find_agent(agent: str, root: Path | None = None) -> Path:
    """The transcript of subagent `agent` (an id with or without the `agent-` prefix)."""
    aid = agent.removeprefix("agent-")
    base = root or projects_dir()
    hits = sorted(base.glob(f"*/*/subagents/agent-{aid}.jsonl"))
    if not hits:
        raise TranscriptError(f"no transcript agent-{aid}.jsonl under {base}")
    return hits[-1]


def _add(out: dict[str, int], usage: dict[str, Any]) -> None:
    for src, dst in USAGE.items():
        v = usage.get(src)
        if isinstance(v, int):
            out[dst] += v


def usage(path: Path) -> dict[str, Any]:
    """Tokens of one transcript (each assistant message id once), its models and efforts, and
    the meta file's description and agent type when there is one."""
    if not path.is_file():
        raise TranscriptError(f"no transcript {path}")
    seen: dict[str, dict[str, Any]] = {}
    models: dict[str, int] = {}
    efforts: dict[str, int] = {}
    anon = 0
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(rec, dict) or rec.get("type") != "assistant":
            continue
        msg = rec.get("message") or {}
        u = msg.get("usage")
        if not isinstance(u, dict):
            continue
        mid = msg.get("id")
        if not isinstance(mid, str):
            mid = f"#{anon}"
            anon += 1
        if mid in seen:
            continue  # (the same message's next content block)
        seen[mid] = u
        m = msg.get("model")
        if isinstance(m, str):
            models[m] = models.get(m, 0) + 1
        e = rec.get("effort")
        if isinstance(e, str):
            efforts[e] = efforts.get(e, 0) + 1
    tokens = zero_tokens()
    for u in seen.values():
        _add(tokens, u)
    out: dict[str, Any] = {
        "transcript": str(path),
        "messages": len(seen),
        "tokens": tokens,
        "models": models,
        "efforts": efforts,
    }
    meta = path.with_name(path.name.removesuffix(".jsonl") + ".meta.json")
    if meta.is_file():
        with_meta = json.loads(meta.read_text())
        out["description"] = with_meta.get("description")
        out["agent_type"] = with_meta.get("agentType")
        out["requested_model"] = with_meta.get("model")
    return out


def result_usage(path: Path) -> dict[str, Any]:
    """Tokens of a `claude -p --output-format json` result."""
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise TranscriptError(f"{path}: not a JSON result ({exc})") from None
    if isinstance(data, list):  # (stream-json collected: the last result line)
        data = next((d for d in reversed(data) if isinstance(d, dict) and "usage" in d), {})
    u = data.get("usage") if isinstance(data, dict) else None
    if not isinstance(u, dict):
        raise TranscriptError(f"{path}: no usage in the result")
    tokens = zero_tokens()
    _add(tokens, u)
    out: dict[str, Any] = {"result": str(path), "tokens": tokens}
    models = data.get("modelUsage")
    if isinstance(models, dict):
        out["models"] = dict.fromkeys(models, 1)
    return out


KB_CMD = re.compile(
    r"\bkb\s+(?:addr|topics?|snippet|search|decode|digest|context|core)\b(?:(?!\s+\d*>)[^;&|\n)>])*"
)


def kb_lookups(path: Path) -> list[str]:
    """The `rc64 kb ...` commands a subagent ran (Bash tool inputs), in order."""
    out: list[str] = []
    if not path.is_file():
        return out
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        msg = rec.get("message") if isinstance(rec, dict) else None
        content = msg.get("content") if isinstance(msg, dict) else None
        for c in content if isinstance(content, list) else []:
            if isinstance(c, dict) and c.get("type") == "tool_use" and c.get("name") == "Bash":
                cmd = str((c.get("input") or {}).get("command") or "")
                # (agents call rc64 directly or through a shell function or variable)
                for m in KB_CMD.finditer(cmd):
                    out.append("rc64 " + " ".join(m.group(0).split()))
    return out


def searches(path: Path) -> list[str]:
    """The web searches a subagent made (WebSearch `query` inputs), in order."""
    out: list[str] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        msg = rec.get("message") if isinstance(rec, dict) else None
        content = msg.get("content") if isinstance(msg, dict) else None
        out += [str((c.get("input") or {}).get("query") or "")
                for c in (content if isinstance(content, list) else [])
                if isinstance(c, dict) and c.get("type") == "tool_use"
                and c.get("name") == "WebSearch"]  # fmt: skip
    return out

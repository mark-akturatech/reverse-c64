"""One `claude -p` session of a skill for a session stage.

The command line is the batch's (`ai/batch.py`): the tier's model and effort, `acceptEdits`,
Bash for rc64 only plus the stage's own extra tools (the research needs `WebSearch` and
`WebFetch`), the workspace and the sealed packet directory added, run from the repository with
the run id in `RC64_AI_RUN`. Its tokens are logged as a `stage-session` call; a usage limit is
read with the batch's own reader. No settings file is written.
"""

from __future__ import annotations

import os
import shlex
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from rc64.ai import batch, calls, tiers
from rc64.ai.answers import now
from rc64.store.workspace import Workspace

TASK = "stage-session"


def command(claude: str, tier: tiers.Tier, text: str, tools: list[str], settings: str | None,
            dirs: list[str]) -> list[str]:  # fmt: skip
    cmd = [*shlex.split(claude), "-p", text, "--output-format", "json", "--model",
           tier.model_id, "--effort", tier.effort, "--permission-mode", "acceptEdits",
           "--allowedTools", *batch.ALLOWED_TOOLS, *tools]  # fmt: skip
    for d in dirs:
        cmd += ["--add-dir", d]
    return cmd + (["--settings", settings] if settings else [])


def run(ws: Workspace, stage: str, text: str, tools: list[str], tier: tiers.Tier, run_id: str,
        claude: str, settings: str | None, repo: Path,
        runner: Callable[..., Any]) -> dict[str, Any]:  # fmt: skip
    """Run one session; its row: `stop` is `usage_limit` (with the reset), `error` or None."""
    from rc64.ai import packet_files  # noqa: PLC0415

    sealed = packet_files.sealed_root()
    sealed.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "RC64_WORKSPACE": str(ws.root), "RC64_AI_RUN": run_id}
    t0 = time.time()
    p = runner(command(claude, tier, text, tools, settings, [str(ws.root), str(sealed)]),
               cwd=repo, env=env, capture_output=True, text=True, check=False)  # fmt: skip
    res = batch.parse(p.stdout or "")
    result = str(res.get("result") or "")
    failed = bool(res.get("is_error") or p.returncode or not res)
    told = result if failed else "\n".join(
        ln for ln in result[:400].splitlines() if not batch.NEGATED.search(ln))  # fmt: skip
    seen = "\n".join([str(p.stderr or ""), "\n".join(map(str, res.get("errors") or [])), told])
    if not res:
        seen += "\n" + str(p.stdout or "")[-2000:]
    limit = batch.usage_limit(seen)
    tokens = batch.session_tokens(res)
    row = {
        "stage": stage, "at": now(), "seconds": round(time.time() - t0), "exit": p.returncode,
        "session": res.get("session_id"), "turns": res.get("num_turns"),
        "cost_usd": res.get("total_cost_usd"), "tokens": tokens,
        "denied": [str((d.get("tool_input") or {}).get("command") or d.get("tool_name"))[:160]
                   for d in res.get("permission_denials") or [] if isinstance(d, dict)],
        "stop": batch.LIMIT if limit else ("error" if failed else None),
        **({k: limit[k] for k in ("message", "resets", "resets_at")} if limit else {}),
        "result": result[-600:] or str(p.stderr or "")[-600:],
    }  # fmt: skip
    calls.append(calls.log_path(ws.root),
                 calls.entry(TASK, stage, run=run_id, tier=tier.name, model=tier.model_id,
                             effort=tier.effort, tokens=tokens,
                             outcome="error" if failed else "accepted", source="live",
                             agent=res.get("session_id")))  # fmt: skip
    return row

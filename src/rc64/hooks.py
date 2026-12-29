"""Claude Code hooks for the AI layer: `rc64 hook <event>`.

Each event reads the hook's JSON on stdin and answers in Claude Code's hook format:

- `session-start`: the workspace's gate stamp, routine queue counts, the architect queue and the
  last batch's stop, as plain text (added to the session's context).
- `pre-tool`: a `WebFetch` to a host on the workspace's deny list is denied (bench runs); a
  `WebSearch` of `question-answerer` holds only the research pass's words; a sealed
  agent (`routine-namer`, `behaviour-predictor`, `change-judge`) reads its own sealed directory and
  runs `rc64 kb`, nothing else; an analyst (`routine-analyst`, `variable-namer`, `data-labeller`,
  `cheat-finder`, `program-architect`) is kept out of the workspace's `src/` and `build/`, where
  other drafts are, by name and by search (`hook_guards`).
- `post-tool`: a written rc64 answer file (a routine's, a check's, a data group's or the
  architect's) is checked
  with the free checks `record` runs; findings
  block with the findings as the reason, so the agent fixes them before it ends.
- `stop`: when the semantics changed since the last gate stamp, build and verify; a failing gate
  blocks the stop once.

Nothing depends on the hooks: every check here is also run by the commands the skills call. With
no workspace, or input it cannot read, a hook allows and prints nothing. rc64 never writes a
Claude Code settings file; `rc64 hook settings` prints the snippet that installs these.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from rc64 import hook_guards
from rc64.store.workspace import Workspace, WorkspaceError

EVENTS = ("session-start", "pre-tool", "post-tool", "stop")
SEALED_AGENTS = tuple(hook_guards.SEALED)
ANALYST = "routine-analyst"
# packet readers kept out of src/, build/
ANALYSTS = (
    ANALYST,
    "variable-namer",
    "data-labeller",
    "cheat-finder",
    "program-architect",
    "doc-writer",
    "bug-analyst",
    "module-rewriter",
    "deep-rewriter",
    "question-answerer",
)
ANSWER_FILES = {"answer.json": "answer", "verdict.json": "verdict"}
CHECK_FILES = {"second.json": "second", "blind.json": "blind", "predict.json": "predict",
               "labels.json": "labels"}  # fmt: skip
ANALYST_BITS = re.compile(r"(^|[\s'\"=/])(src|build)/|\.asm\b")
GATE = "gate.json"


def settings() -> dict[str, Any]:
    """The settings JSON that installs the hooks (for the owner to approve; never written)."""

    def cmd(event: str) -> list[dict[str, Any]]:
        run = 'uv run --project "$CLAUDE_PROJECT_DIR" rc64 hook'
        return [{"type": "command", "command": f"{run} {event}"}]

    return {
        "hooks": {
            "SessionStart": [{"hooks": cmd("session-start")}],
            "PreToolUse": [
                {"matcher": "WebFetch|WebSearch|Read|Grep|Glob|Bash", "hooks": cmd("pre-tool")}
            ],  # fmt: skip
            "PostToolUse": [{"matcher": "Write|Edit", "hooks": cmd("post-tool")}],
            "Stop": [{"hooks": cmd("stop")}],
        }
    }


def workspace(path: str | None, data: dict[str, Any]) -> Workspace | None:
    """The workspace of the file a tool touches, else `RC64_WORKSPACE`, else the hook's cwd."""
    for start in (path, os.environ.get("RC64_WORKSPACE"), data.get("cwd")):
        if not start:
            continue
        try:
            return Workspace.find(Path(start))
        except (WorkspaceError, OSError):
            continue
    return None


def _deny(reason: str) -> dict[str, Any]:
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}  # fmt: skip


def _search(query: str, ws: Workspace | None) -> dict[str, Any] | None:
    from rc64.ai import question_check, research_packet  # noqa: PLC0415

    ident = ((research_packet.overview(ws) if ws else None) or {}).get("identification") or {}
    bad = question_check.bad_queries(ident, [query], "WebSearch")
    return _deny(bad[0].detail) if bad else None


def pre_tool(data: dict[str, Any]) -> dict[str, Any] | None:
    from rc64.ai import deny, packet_files  # noqa: PLC0415

    tool = str(data.get("tool_name") or "")
    inp = data.get("tool_input") or {}
    agent = str(data.get("agent_type") or "")
    if tool == "WebFetch":
        url = str(inp.get("url") or "")
        ws = workspace(None, data)
        pats = deny.load(ws.root) if ws else []
        hit = deny.denied(url, pats) if url and pats else None
        if hit:
            return _deny(f"{url} is on this workspace's deny list ({hit}): bench runs never "
                         "open the scoring reference")  # fmt: skip
        return None
    if tool == "WebSearch" and agent == "question-answerer":
        return _search(str(inp.get("query") or ""), workspace(None, data))
    if agent not in (*SEALED_AGENTS, *ANALYSTS):
        return None
    cwd = Path(str(data.get("cwd") or Path.cwd()))
    if agent in SEALED_AGENTS:
        why = hook_guards.sealed(agent, str(data.get("agent_id") or ""), tool, inp, cwd)
        return _deny(why) if why else None
    if tool == "Bash" and ANALYST_BITS.search(
        str(inp.get("command") or "").replace(str(packet_files.sealed_root()), "")
    ):
        return _deny(f"a {agent} reads only its packet (and `rc64 kb`): this command touches "
                     "workspace files")  # fmt: skip
    why = hook_guards.analyst(agent, tool, inp, cwd)
    return _deny(why) if why else None


def _findings_answer(path: Path) -> list[str] | None:
    """The free checks on an rc64 answer file at `path`, or None when it is not one."""
    from rc64.ai import code_labels, packet_files, routine_checks, routines  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415

    meta = packet_files.sealed_meta(path)
    try:
        answer, err = routines.read(path.read_text(encoding="utf-8"))
    except OSError:
        return None
    if meta is not None and path.name in CHECK_FILES:
        if err:
            return [f"schema at answer: {err}"]
        if meta["check"] == "labels":
            w = Workspace(Path(meta["workspace"]))
            got = code_labels.check(answer, Facts.load(w), w, meta["routine"])
            return [f.text() for f in got]
        return [f.text() for f in routine_checks.check(meta["check"], answer, meta["routine"])]
    if path.name == "answer.json" and path.parent.parent.name == "data":
        return _findings_data(path, answer, err)
    if path.name == "answer.json" and path.parent.name == "architect":
        return _findings_architect(path, answer, err)
    if path.name == "answer.json" and path.parent.parent.name == "docs":
        return _findings_docs(path, answer, err)
    if path.name == "answer.json" and path.parent.parent.name == "bugs":
        return _findings_bugs(path, answer, err)
    if path.name == "answer.json" and path.parent.parent.name == "rewrite":
        return _findings_rewrite(path, answer, err)
    if path.name not in ANSWER_FILES or path.parent.parent.name != "routines":
        return None
    ws = hook_guards.find_workspace(path)
    if ws is None:
        return None
    rid = f"r:${path.parent.name}"
    if err:
        return [f"schema at answer: {err}"]
    facts = Facts.load(ws)
    found = (routines.check_verdict(answer, facts) if ANSWER_FILES[path.name] == "verdict"
             else code_labels.live(answer, facts, ws, rid))  # fmt: skip
    return [f.text() for f in found]


def _findings_data(path: Path, answer: Any, err: str | None) -> list[str] | None:
    """A data-labeller's answer (`.rc64/ai/data/data_XXXX/answer.json`)."""
    from rc64.ai import data_check  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415

    ws = hook_guards.find_workspace(path)
    if ws is None or not path.parent.name.startswith("data_"):
        return None
    if err:
        return [f"schema at answer: {err}"]
    gid = f"data:${path.parent.name.removeprefix('data_')}"
    try:
        found = data_check.check(answer, Facts.load(ws), ws, gid)
    except KeyError:
        return None
    return [f.text() for f in found]


def _findings_architect(path: Path, answer: Any, err: str | None) -> list[str] | None:
    """The program-architect's answer (`.rc64/ai/architect/answer.json`, architect D9)."""
    from rc64.ai import architect  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415

    ws = hook_guards.find_workspace(path)
    if ws is None:
        return None
    if err:
        return [f"schema at answer: {err}"]
    return [f.text() for f in architect.check(answer, ws, Facts.load(ws))]


def _findings_docs(path: Path, answer: Any, err: str | None) -> list[str] | None:
    """A doc-writer's answer (`.rc64/ai/docs/<doc>/answer.json`)."""
    from rc64.ai import docs, docs_packet  # noqa: PLC0415
    from rc64.semantics import rewritten  # noqa: PLC0415

    ws = hook_guards.find_workspace(path)
    if ws is None or path.parent.name not in docs_packet.DOCS:
        return None
    if err:
        return [f"schema at answer: {err}"]
    pages = (ws.semantics().get("_program") or {}).get("docs") or {}
    facts = rewritten.load_after(ws, *pages.values())
    return [f.text() for f in docs.check(answer, ws, facts, path.parent.name)]


def _findings_bugs(path: Path, answer: Any, err: str | None) -> list[str] | None:
    """A bug-analyst's answer (`.rc64/ai/bugs/<ADDR>/answer.json`)."""
    from rc64.ai import bug_packet, bugs  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415
    from rc64.semantics import rewritten  # noqa: PLC0415

    ws = hook_guards.find_workspace(path)
    if ws is None:
        return None
    facts = Facts.load(ws)
    try:
        rid = bug_packet.rid_of(path.parent.name, facts)
    except ValueError:
        return None
    facts = rewritten.load_after(ws, bugs.current(facts.semantics, rid))
    if err:
        return [f"schema at answer: {err}"]
    return [f.text() for f in bugs.check(answer, ws, facts, rid)]


def _findings_rewrite(path: Path, answer: Any, err: str | None) -> list[str] | None:
    """A module-rewriter's answer (`.rc64/ai/rewrite/<context>/answer.json`); the byte gate runs
    when it is recorded."""
    from rc64 import cli_rewrite  # noqa: PLC0415

    ws = hook_guards.find_workspace(path)
    if ws is None:
        return None
    s, ctx = cli_rewrite.scene(ws), path.parent.name
    if ctx not in cli_rewrite.contexts(s):
        return None
    facts = cli_rewrite.final_facts(ws)
    c = {"ws": ws, "scene": s, "ctx": ctx, "facts": facts}
    return [f.text() for f in cli_rewrite._findings(c, answer, err, gate=False)]


def post_tool(data: dict[str, Any]) -> dict[str, Any] | None:
    inp = data.get("tool_input") or {}
    for p in hook_guards.paths_of(inp):
        found = _findings_answer(Path(p))
        if found:
            return {"decision": "block",
                    "reason": "rc64's free checks refuse this answer (fix it, then write it "
                              "again):\n" + "\n".join(f"- {f}" for f in found)}  # fmt: skip
    return None


def _stamp(ws: Workspace) -> dict[str, Any]:
    try:
        return dict(json.loads((ws.dir / "ai" / GATE).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}


def stop(data: dict[str, Any], runner: Any = subprocess.run) -> dict[str, Any] | None:
    if data.get("stop_hook_active"):
        return None
    ws = workspace(None, data)
    if ws is None or not ws.semantics_path.is_file():
        return None
    mtime = ws.semantics_path.stat().st_mtime
    if _stamp(ws).get("semantics_mtime") == mtime:
        return None
    out = []
    ok = True
    for step in ("build", "verify"):
        p = runner([sys.executable, "-m", "rc64.cli", step], cwd=ws.root, capture_output=True,
                   text=True, check=False)  # fmt: skip
        out.append(f"$ rc64 {step}: exit {p.returncode}\n{(p.stdout + p.stderr).strip()[-1500:]}")
        if p.returncode != 0:
            ok = False
            break
    (ws.dir / "ai").mkdir(parents=True, exist_ok=True)
    (ws.dir / "ai" / GATE).write_text(
        json.dumps({"semantics_mtime": mtime, "gate": "PASS" if ok else "FAIL"}), encoding="utf-8"
    )
    if ok:
        return None
    return {"decision": "block",
            "reason": "the byte gate fails after this session's writes (fix it before "
                      "stopping):\n" + "\n".join(out)}  # fmt: skip


def session_start(data: dict[str, Any]) -> str:
    from rc64.ai import batch, routine_checks, routine_queue  # noqa: PLC0415
    from rc64.ai.tiers import read_jsonl  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415

    ws = workspace(None, data)
    if ws is None or not ws.facts_path.is_file():
        return ""
    lines = [f"rc64 workspace {ws.root}"]
    st = _stamp(ws)
    if st:
        lines.append(f"gate: {st.get('gate')} at the last stop")
    rows = routine_queue.state(Facts.load(ws), ws.semantics(), ws.root)
    done = sum(r["done"] for r in rows)
    again = sum(bool(r["requeued"]) for r in rows)
    ready = sum(r["ready"] for r in rows)
    lines.append(f"routines {len(rows)}: done {done}, ready {ready}, re-queued {again}, waiting "
                 f"{len(rows) - done - ready}")  # fmt: skip
    lines.append(f"architect queue: {len(read_jsonl(routine_checks.architect_path(ws.root)))}")
    last = batch.last(ws.root)
    if last:
        lines.append(batch.describe(last))
    return "\n".join(lines)


def run(event: str, text: str) -> tuple[int, str]:
    """One hook call: (exit code, stdout)."""
    if event == "settings":
        return 0, json.dumps(settings(), indent=2)
    try:
        data = json.loads(text) if text.strip() else {}
    except ValueError:
        return 0, ""
    if not isinstance(data, dict):
        return 0, ""
    if event == "session-start":
        return 0, session_start(data)
    fn = {"pre-tool": pre_tool, "post-tool": post_tool, "stop": stop}[event]
    out = fn(data)
    return 0, json.dumps(out) if out else ""

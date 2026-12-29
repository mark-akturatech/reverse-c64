"""The read guards of the `pre-tool` hook: what a sealed agent and an analyst may
read.

Every path is resolved first (`..` and links). A **sealed** agent (a second, blind or predicting
check, a change judge) reads its own sealed directory and runs `rc64 kb`, nothing else. The first
sealed directory an agent touches is its own, when the directory's check is one its type makes and
no other agent holds it: `<sealed root>/.bound/<agent id>` says so. An **analyst** reads anything
but the workspace's `src/` and `build/`, and runs no search that would reach them.
"""

from __future__ import annotations

import json
import os
import re
import shlex
from pathlib import Path
from typing import Any

from rc64.ai import packet_files
from rc64.store.workspace import Workspace, WorkspaceError

# the checks (`meta.json`) each sealed agent type makes
SEALED = {
    "routine-namer": ("second", "blind", "labels"),
    "behaviour-predictor": ("predict",),
    "change-judge": ("triage",),
}
DRAFTS = ("src", "build")  # a workspace's directories that hold other agents' drafts
# commands that search what they are not told by name
SEARCHES = frozenset({"grep", "egrep", "fgrep", "rg", "ag", "ack", "find", "fd", "ls", "tree"})
ALWAYS_DEEP = frozenset({"rg", "ag", "ack", "find", "fd", "tree"})
SEPARATORS = re.compile(r"&&|\|\||[;|\n]")
WRAPPERS = frozenset({"rtk", "uv", "run", "command", "env", "time"})
HOW = "(read only the packet you were given)"


def find_workspace(p: Path) -> Workspace | None:
    try:
        return Workspace.find(p)
    except (WorkspaceError, OSError):
        return None


def _resolve(p: str, cwd: Path) -> Path:
    return (cwd / Path(p).expanduser()).resolve()


# ---- sealed agents -----------------------------------------------------------------------------


def _bound(root: Path, agent: str, agent_id: str, d: Path) -> str | None:
    """Why `d` is not the agent's own sealed directory, or None (and then it is bound to it)."""
    marks = root / ".bound"
    mine = marks / re.sub(r"[^\w-]", "_", agent_id) if agent_id else None
    if mine is not None and mine.is_file():
        return None if mine.read_text(encoding="utf-8") == d.name else "another check's directory"
    try:
        check = json.loads((d / "meta.json").read_text(encoding="utf-8")).get("check")
    except (OSError, ValueError):
        return "no check packet's directory"
    if check not in SEALED[agent]:
        return f"the packet of another check ({check})"
    if mine is not None:
        if any(m.read_text(encoding="utf-8") == d.name for m in marks.glob("*")):
            return "another agent's directory"
        marks.mkdir(exist_ok=True)
        mine.write_text(d.name, encoding="utf-8")
    return None


def _not_own(agent: str, agent_id: str, p: Path) -> str | None:
    root = packet_files.sealed_root().resolve()
    if not p.is_relative_to(root) or p == root:
        return "outside your sealed directory"
    return _bound(root, agent, agent_id, root / p.relative_to(root).parts[0])


def sealed(agent: str, agent_id: str, tool: str, inp: dict[str, Any], cwd: Path) -> str | None:
    """Why a sealed agent's tool call is denied, or None."""
    if tool == "Bash":
        return _sealed_command(agent, agent_id, str(inp.get("command") or ""), cwd)
    paths = paths_of(inp)
    if not paths:
        return f"a {agent} may not search without a path {HOW}"
    for p in paths:
        why = _not_own(agent, agent_id, _resolve(p, cwd))
        if why:
            return f"a {agent} may not read {p}: it is {why} {HOW}"
    return None


def _sealed_command(agent: str, agent_id: str, cmd: str, cwd: Path) -> str | None:
    for words in _commands(cmd):
        if "rc64" in words:
            if words[words.index("rc64") + 1 :][:1] == ["kb"]:
                continue
            return f"a {agent} runs no rc64 command but `rc64 kb` {HOW}"
        name, args = _split(words)
        found = [a for a in args if "/" in a or ".." in a or (cwd / a).exists()]
        if name in SEARCHES and not found:
            return f"a {agent} may not search without a path {HOW}"
        for a in found:
            why = _not_own(agent, agent_id, _resolve(a, cwd))
            if why:
                return f"a {agent} may not read {a}: it is {why} {HOW}"
        if any("$" in a for a in args):
            return f"a {agent} names its files in full {HOW}"
    return None


# ---- analysts ----------------------------------------------------------------------------------


def analyst(agent: str, tool: str, inp: dict[str, Any], cwd: Path) -> str | None:
    """Why an analyst's tool call is denied, or None."""
    if tool == "Bash":
        for words in _commands(str(inp.get("command") or "")):
            if "rc64" in words:
                continue
            name, args = _split(words)
            paths = [a for a in args if "/" in a or ".." in a or (cwd / a).exists()]
            deep = name in ALWAYS_DEEP or (
                name in SEARCHES and any(re.match(r"-\w*[rR]|--(deref.*)?recursive", a)
                                         for a in words[1:]))  # fmt: skip
            for a in paths or (["."] if deep else []):
                p = _resolve(a, cwd)
                if _in_drafts(p) or (deep and _reaches_drafts(p)):
                    return f"a {agent} reads only its packet (and `rc64 kb`): `{name} {a}` " \
                           "reaches the workspace's src/ or build/"  # fmt: skip
        return None
    paths = paths_of(inp) or ([] if tool == "Read" else ["."])
    for a in paths:
        p = _resolve(a, cwd)
        if _in_drafts(p) or (tool != "Read" and _reaches_drafts(p)):
            return f"a {agent} may not read {a}: it holds other agents' drafts {HOW}"
    return None


def _in_drafts(p: Path) -> bool:
    ws = find_workspace(p)
    if ws is None:
        return False
    rel = p.relative_to(ws.root.resolve()).parts if p.is_relative_to(ws.root.resolve()) else ()
    return bool(rel) and rel[0] in DRAFTS


def _reaches_drafts(p: Path) -> bool:
    """A search from `p` goes into some workspace's drafts."""
    ws = find_workspace(p)
    if ws is not None:
        return ws.root.resolve().is_relative_to(p)
    if any(p.name == d or (p / d).is_dir() for d in ("work", "output")):
        return True
    named = os.environ.get("RC64_WORKSPACE")
    if named and Path(named).resolve().is_relative_to(p):
        return True
    return any(next(p.glob("*/" * n + ".rc64"), None) is not None for n in range(1, 4))


# ---- commands ----------------------------------------------------------------------------------


def paths_of(inp: dict[str, Any]) -> list[str]:
    return [str(inp[k]) for k in ("file_path", "path", "notebook_path") if inp.get(k)]


def _commands(cmd: str) -> list[list[str]]:
    """The words of each command in a line, split at pipes and separators."""
    out = []
    for part in SEPARATORS.split(cmd):
        try:
            words = shlex.split(part)
        except ValueError:
            words = part.split()
        if words:
            out.append(words)
    return out


def _split(words: list[str]) -> tuple[str, list[str]]:
    """(command, its arguments that are no options), without wrappers before it."""
    i = 0
    while i < len(words) - 1 and (Path(words[i]).name in WRAPPERS or "=" in words[i]):
        i += 1
    return Path(words[i]).name, [w for w in words[i + 1 :] if not w.startswith("-")]

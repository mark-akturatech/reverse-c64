"""Hooks and unattended batches (ai-hooks, ai-batches specs). No model and no `claude` are run:
batches use a fake runner, hooks get their JSON directly."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from rc64 import hooks
from rc64.ai import batch, packet_files
from rc64.store.workspace import Workspace


def _ws(tmp: Path) -> Workspace:
    root = tmp / "prog"
    (root / ".rc64" / "ai").mkdir(parents=True)
    (root / ".rc64" / "project.json").write_text("{}")
    (root / "src").mkdir()
    (root / "src" / "program.asm").write_text("; drafts\n")
    return Workspace(root)


def _run(event: str, data: dict[str, Any]) -> dict[str, Any] | None:
    code, out = hooks.run(event, json.dumps(data))
    assert code == 0
    return json.loads(out) if out else None


def test_settings_snippet_installs_nothing() -> None:
    code, out = hooks.run("settings", "")
    s = json.loads(out)["hooks"]
    assert code == 0 and set(s) == {"SessionStart", "PreToolUse", "PostToolUse", "Stop"}
    assert "rc64 hook pre-tool" in s["PreToolUse"][0]["hooks"][0]["command"]


def test_no_workspace_and_bad_input_allow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RC64_WORKSPACE", raising=False)
    data = {"tool_name": "Read", "tool_input": {"file_path": str(tmp_path / "x")},
            "agent_type": "routine-analyst", "cwd": str(tmp_path)}  # fmt: skip
    assert _run("pre-tool", data) is None
    assert hooks.run("pre-tool", "not json") == (0, "")
    assert _run("stop", {"cwd": str(tmp_path)}) is None
    assert hooks.run("session-start", json.dumps({"cwd": str(tmp_path)})) == (0, "")


def test_read_guards(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = _ws(tmp_path)
    monkeypatch.setenv(packet_files.SEALED_ENV, str(tmp_path / "s"))
    src = str(ws.root / "src" / "program.asm")
    own = packet_files.sealed_dir("abc", {"check": "blind"})
    sealed = str(own / "blind-packet.txt")

    def pre(agent: str, tool: str, inp: dict[str, Any]) -> dict[str, Any] | None:
        return _run("pre-tool", {"tool_name": tool, "tool_input": inp, "agent_type": agent})

    out = pre("routine-namer", "Read", {"file_path": src})
    assert out and out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert pre("routine-namer", "Read", {"file_path": sealed}) is None
    assert pre("behaviour-predictor", "Read", {"file_path": str(ws.root / ".rc64/x")})
    assert pre("routine-namer", "Bash", {"command": f"cat {src}"})
    assert pre("routine-namer", "Bash", {"command": "uv run rc64 kb addr d020"}) is None
    assert pre("routine-analyst", "Read", {"file_path": src})
    assert pre("routine-analyst", "Read", {"file_path": str(ws.root / ".rc64/ai/p.txt")}) is None
    assert pre("general-purpose", "Read", {"file_path": src}) is None  # the main session


def test_the_seal_has_no_gaps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Paths are resolved, a sealed agent keeps to the directory it started in,
    and no command or search of either kind of agent reaches the drafts."""
    ws = _ws(tmp_path / "output")
    monkeypatch.setenv(packet_files.SEALED_ENV, str(tmp_path / "s"))
    src = ws.root / "src" / "program.asm"
    blind = packet_files.sealed_dir("k1", {"check": "blind"})
    second = packet_files.sealed_dir("k2", {"check": "second"})
    other = packet_files.sealed_dir("k3", {"check": "blind"})
    predict = packet_files.sealed_dir("k4", {"check": "predict"})

    def ok(agent: str, tool: str, agent_id: str = "a1", **inp: str) -> bool:
        return _run("pre-tool", {"tool_name": tool, "tool_input": inp, "agent_type": agent,
                                 "agent_id": agent_id, "cwd": str(tmp_path)}) is None  # fmt: skip

    namer = "routine-namer"
    assert ok(namer, "Read", file_path=str(blind / "blind-packet.txt"))
    # a path that climbs out of it, or that only starts like it
    assert not ok(namer, "Read", file_path=f"{blind}/../../../output/prog/src/program.asm")
    assert not ok(namer, "Read", file_path=f"{packet_files.sealed_root()}-x/packet.txt")
    # another check's packet, another agent's, one its type never makes; its own still
    assert not ok(namer, "Read", file_path=str(second / "second-packet.txt"))
    assert not ok(namer, "Read", agent_id="a2", file_path=str(blind / "blind-packet.txt"))
    assert not ok(namer, "Read", agent_id="a3", file_path=str(predict / "predict-packet.txt"))
    assert ok(namer, "Read", agent_id="a2", file_path=str(other / "blind-packet.txt"))
    assert ok(namer, "Read", file_path=str(blind / "blind.json"))
    # with no agent id (an older client): the kind of check still has to fit
    assert not ok(namer, "Read", agent_id="", file_path=str(predict / "predict-packet.txt"))
    assert ok(namer, "Read", agent_id="", file_path=str(second / "second-packet.txt"))
    # searches and commands
    for cmd in (
        "grep -r label output/",
        f"grep -rn label {ws.root}",
        "rg label",
        f"cat {src}",
        f"cat {second}/second-packet.txt",
        "cat output/prog/.rc64/project.json",
        "uv run rc64 show routine 1000",
        "ls && cat output/../output/prog/src/program.asm",
    ):
        assert not ok(namer, "Bash", command=cmd), cmd
    assert not ok(namer, "Grep", pattern="label")
    assert not ok(namer, "Grep", pattern="label", path="output")
    for cmd in (
        "uv run rc64 kb addr D020",
        "uv run --project /repo rc64 kb topic raster",
        f"python3 -m json.tool {blind}/blind.json",
    ):
        assert ok(namer, "Bash", command=cmd), cmd
    # the analysts: the variable namer is one; a search from above reaches the drafts too
    for agent in ("variable-namer", "routine-analyst"):
        assert not ok(agent, "Read", file_path=str(src))
        assert not ok(agent, "Read", file_path="output/prog/.rc64/../src/program.asm")
        assert not ok(agent, "Bash", command="grep -rn label output/")
        assert not ok(agent, "Bash", command=f"find {ws.root} -name x")
        assert not ok(agent, "Grep", pattern="label")
        assert ok(agent, "Read", file_path=str(ws.dir / "ai" / "packet.txt"))
        assert ok(agent, "Grep", pattern="label", path=str(ws.dir / "ai"))
        assert ok(agent, "Bash", command="uv run rc64 kb addr D020")
        assert ok(agent, "Bash", command=f"uv run rc64 show data 2000 {ws.root}")


def test_webfetch_deny(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = _ws(tmp_path)
    (ws.dir / "ai" / "deny.json").write_text(json.dumps({"deny": ["github.com/owner/secret"]}))
    monkeypatch.setenv("RC64_WORKSPACE", str(ws.root))
    url = "https://github.com/owner/secret/x"
    out = _run("pre-tool", {"tool_name": "WebFetch", "tool_input": {"url": url}})
    assert out and out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert _run("pre-tool", {"tool_name": "WebFetch",
                             "tool_input": {"url": "https://example.org/"}}) is None  # fmt: skip


def test_post_tool_checks_a_sealed_answer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(packet_files.SEALED_ENV, str(tmp_path / "s"))
    d = packet_files.sealed_dir(
        "sha256:" + "a" * 64, {"workspace": str(tmp_path), "routine": "r:$1000", "check": "blind"}
    )
    ans = d / "blind.json"
    ans.write_text(json.dumps({"routine": "r:$1000", "label": "Bad Name", "purpose": "p",
                               "why": "w"}))  # fmt: skip
    out = _run("post-tool", {"tool_name": "Write", "tool_input": {"file_path": str(ans)}})
    assert out and out["decision"] == "block" and "bad_casing" in out["reason"]
    ans.write_text(json.dumps({"routine": "r:$1000", "label": "good_name", "purpose": "p",
                               "why": "w"}))  # fmt: skip
    assert _run("post-tool", {"tool_name": "Write", "tool_input": {"file_path": str(ans)}}) is None
    other = tmp_path / "notes.json"
    other.write_text("{}")
    write = {"tool_name": "Write", "tool_input": {"file_path": str(other)}}
    assert _run("post-tool", write) is None


def test_stop_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = _ws(tmp_path)
    ws.semantics_path.write_text("{}")
    monkeypatch.setenv("RC64_WORKSPACE", str(ws.root))
    ran: list[list[str]] = []

    def runner(code: int) -> Any:
        def f(cmd: list[str], **_: Any) -> Any:
            ran.append(cmd)
            return SimpleNamespace(returncode=code, stdout="SHA mismatch" if code else "PASS",
                                   stderr="")  # fmt: skip

        return f

    out = hooks.stop({}, runner(1))
    assert out and out["decision"] == "block" and "SHA mismatch" in out["reason"]
    assert hooks.stop({}, runner(1)) is None  # stamped: not again until the semantics change
    os.utime(ws.semantics_path, (1, 1))
    assert hooks.stop({"stop_hook_active": True}, runner(1)) is None
    assert hooks.stop({}, runner(0)) is None and len(ran) == 3


# ---- batches -------------------------------------------------------------------------------


def test_usage_limit_text() -> None:
    got = batch.usage_limit("Claude AI usage limit reached|1765000000")
    assert got and got["resets_at"] and got["resets_at"].startswith("2025-12-06")
    got = batch.usage_limit("You've hit your session limit · resets 3pm (Europe/Amsterdam)")
    assert got and got["resets"] and got["resets"].startswith("3pm")
    assert batch.usage_limit("all routines done; the limit of nothing") is None
    assert batch.wait_seconds({"resets_at": None}, 900) == 900
    assert batch.wait_seconds({"resets_at": "2030-01-01T00:00:00+00:00"}, 9, lambda: 0) > 9


class Fake:
    """A workspace with four routines in one wave; the fake `claude` records two per session,
    then reports a usage limit after the first."""

    def __init__(self, ws: Workspace, limit_after: int | None = 1, work: bool = True) -> None:
        self.ws, self.sessions = ws, 0
        self.done: set[str] = set()
        self.limit_after, self.work = limit_after, work
        self.asked: list[list[str]] = []

    def status(self, *_: Any, **__: Any) -> dict[str, Any]:
        left = [
            {"subject": f"r:${a}", "wave": 1, "requeued": []}
            for a in ("1000", "1100", "1200", "1300")
            if f"r:${a}" not in self.done
        ]
        return {"left": left, "fixpoint": not left, "blocked": [], "waiting": [], "given_up": [],
                "cycles": [], "done": 4 - len(left)}  # fmt: skip

    def progress(self, _ws: Workspace) -> tuple[Any, ...]:
        return (tuple(sorted(self.done)),)

    def runner(self, cmd: list[str], **kw: Any) -> Any:
        self.sessions += 1
        ids = [w for w in cmd[cmd.index("-p") + 1].split()[2:] if w.startswith("r:$")]
        self.asked.append(ids)
        assert kw["env"]["RC64_WORKSPACE"] == str(self.ws.root)
        assert "--add-dir" in cmd and "--allowedTools" in cmd
        if self.work:
            self.done |= set(ids[:2])
        limit = self.limit_after is not None and self.sessions == self.limit_after
        res = {"type": "result", "subtype": "success", "is_error": limit, "session_id": "s1",
               "result": "Claude AI usage limit reached|1765000000" if limit else "done",
               "usage": {"input_tokens": 5, "output_tokens": 7}, "num_turns": 3}  # fmt: skip
        return SimpleNamespace(returncode=1 if limit else 0, stdout=json.dumps(res), stderr="")


def _go(fake: Fake, monkeypatch: pytest.MonkeyPatch, **kw: Any) -> tuple[int, str]:
    monkeypatch.setattr(batch, "left_status", fake.status)
    monkeypatch.setattr(batch, "progress", fake.progress)
    o = batch.Options(per_batch=4, claude="fake-claude", run="t", **kw)
    return batch.run(fake.ws, o, runner=fake.runner, sleep=lambda s: None, say=lambda s: None)


def test_limit_then_resume(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = _ws(tmp_path)
    fake = Fake(ws)
    assert _go(fake, monkeypatch) == (batch.EXIT_LIMIT, batch.LIMIT)
    rows = batch.rows(ws.root)
    assert rows[-1]["stop"] == "usage_limit" and rows[-1]["resets_at"]
    assert not (ws.dir / "ai" / "batch" / "lock").exists()  # released
    assert _go(fake, monkeypatch) == (0, batch.SETTLED)
    assert fake.asked[1] == ["r:$1200", "r:$1300"]  # only the two left
    calls = [json.loads(x) for x in (ws.dir / "ai" / "calls.jsonl").read_text().splitlines()]
    assert [c["task"] for c in calls] == ["routine-batch"] * 2
    assert calls[0]["tokens"]["output"] == 7


def test_wait_goes_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Fake(_ws(tmp_path))
    assert _go(fake, monkeypatch, wait=True) == (0, batch.SETTLED)
    assert fake.sessions == 2


def test_stuck_and_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = _ws(tmp_path)
    fake = Fake(ws, limit_after=None, work=False)
    assert _go(fake, monkeypatch) == (1, batch.STUCK)
    lock = ws.dir / "ai" / "batch" / "lock"
    lock.write_text(json.dumps({"pid": os.getpid(), "at": "now"}))
    with pytest.raises(batch.BatchError):
        _go(fake, monkeypatch)
    lock.write_text(json.dumps({"pid": 999_999_9, "at": "then"}))  # a dead holder's
    assert _go(Fake(ws, limit_after=None), monkeypatch) == (0, batch.SETTLED)


def test_a_report_mentioning_a_limit_is_no_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A successful session whose report says "no usage limit was hit" and that did all it was
    given goes on (a4-medium batch 3 stopped on such a report)."""
    fake = Fake(_ws(tmp_path), limit_after=None)
    real = fake.runner

    def says_limit(cmd: list[str], **kw: Any) -> Any:
        out = real(cmd, **kw)
        res = json.loads(out.stdout)
        res["result"] = "All groups done; no usage limit was hit."
        fake.done |= {f"r:${a}" for a in ("1000", "1100", "1200", "1300")}
        return SimpleNamespace(returncode=0, stdout=json.dumps(res), stderr="")

    fake.runner = says_limit  # type: ignore[method-assign]
    assert _go(fake, monkeypatch) == (0, batch.SETTLED)
    assert batch.rows(fake.ws.root)[-1]["stop"] is None

"""Unattended batches of the routine pass.

`run` repeats: what is left to ask (`settle.status`), and when anything is, one `claude -p`
session of `/re-routines` in the repository over the next `per_batch` routines still to ask, in
queue order (callees first; the skill runs them wave by wave). The workspace's own state (answer
store, ladder, semantics versions, re-queues) says what is done, so a batch that stops anywhere
is resumed by the next with no work lost or asked twice. Stops: settled (nothing left), a usage
limit (recorded with its reset time; `wait` sleeps until it and goes on), no progress (`stuck`).
A lock keeps two runs off one workspace. The session's own tokens are logged as a
`routine-batch` call (its agents' calls are logged by `record` from their transcripts).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import shlex
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rc64.ai import answers, calls, settle, tiers
from rc64.ai.answers import now
from rc64.ai.batch_prompts import prompt as prompt  # (its callers find it here)
from rc64.store.workspace import Workspace

TASK = "routine-batch"
SETTLED, LIMIT, STUCK, BLOCKED, DONE_BATCHES = (
    "settled",
    "usage_limit",
    "stuck",
    "blocked",
    "batches",
)
EXIT_LIMIT = 5
# (`rtk ...`: a user hook may rewrite commands through a token-saving wrapper)
# rc64 only (as written, or as the RTK hook rewrites it): a batch session that ran the test
# suite with the bench store in its environment once wrote test records into it
_RC64 = ("uv run rc64 *", "uv run --project * rc64 *")
ALLOWED_TOOLS = (*(f"Bash({pre}{c})" for pre in ("", "rtk ", "rtk bypass ") for c in _RC64),
                 "Read", "Write", "Edit", "Agent", "Glob", "Grep", "Skill")  # fmt: skip
LIMIT_RE = re.compile(
    r"usage limit|hit your (?:[\w-]+ )?limit|limit reached|out of (?:extra )?usage", re.I
)
NEGATED = re.compile(r"\b(?:no|not|never|without)\b[^.]*\blimit", re.I)
EPOCH_RE = re.compile(r"\|(\d{10})\b")
RESETS_RE = re.compile(r"resets?\s+(?:at\s+)?([^\n·|)]+)", re.I)


class BatchError(RuntimeError):
    pass


def batch_dir(ws_root: Path) -> Path:
    return ws_root / ".rc64" / "ai" / "batch"


def log_path(ws_root: Path) -> Path:
    return batch_dir(ws_root) / "batches.jsonl"


def rows(ws_root: Path) -> list[dict[str, Any]]:
    return tiers.read_jsonl(log_path(ws_root))


def last(ws_root: Path) -> dict[str, Any] | None:
    r = rows(ws_root)
    return r[-1] if r else None


def describe(row: dict[str, Any]) -> str:
    stop = row.get("stop") or "ran"
    reset = f", resets {row['resets']}" if row.get("resets") else ""
    return (f"batch {row.get('batch')} of run {row.get('run')} ({len(row.get('routines', []))} "
            f"routines, {row.get('at')}): {stop}{reset}")  # fmt: skip


# ---- the lock -----------------------------------------------------------------------------------


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class Lock:
    """`.rc64/ai/batch/lock` with the holder's pid; a dead holder's lock is taken over."""

    def __init__(self, ws_root: Path) -> None:
        self.path = batch_dir(ws_root) / "lock"

    def __enter__(self) -> Lock:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                try:
                    held = json.loads(self.path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    held = {}
                pid = int(held.get("pid") or 0)
                if pid and _alive(pid):
                    raise BatchError(f"a batch run (pid {pid}, since {held.get('at')}) holds "
                                     f"{self.path}") from None  # fmt: skip
                self.path.unlink(missing_ok=True)  # a dead holder's
                continue
            with os.fdopen(fd, "w") as f:
                f.write(json.dumps({"pid": os.getpid(), "at": now()}))
            return self
        raise BatchError(f"cannot take {self.path}")

    def __exit__(self, *exc: object) -> None:
        self.path.unlink(missing_ok=True)


# ---- usage limits -------------------------------------------------------------------------------


def usage_limit(text: str) -> dict[str, Any] | None:
    """A usage-limit message in a session's output: the line, and the reset time when it says
    one (`|<epoch>` or `resets <when>`)."""
    m = LIMIT_RE.search(text)
    if m is None:
        return None
    line = next((ln.strip() for ln in text.splitlines() if LIMIT_RE.search(ln)), m.group(0))
    out: dict[str, Any] = {"message": line[:300], "resets": None, "resets_at": None}
    e = EPOCH_RE.search(text)
    if e:
        t = dt.datetime.fromtimestamp(int(e.group(1)), tz=dt.UTC)
        out["resets_at"] = t.isoformat(timespec="seconds")
        out["resets"] = out["resets_at"]
    else:
        r = RESETS_RE.search(line) or RESETS_RE.search(text)
        out["resets"] = r.group(1).strip() if r else None
    return out


def wait_seconds(limit: dict[str, Any], poll: int, clock: Callable[[], float] = time.time) -> int:
    """How long to wait for a limit: until its reset time (plus a minute) when known, else the
    poll interval (a session that meets the limit again costs nothing)."""
    at = limit.get("resets_at")
    if at:
        left = dt.datetime.fromisoformat(at).timestamp() - clock() + 60
        return max(60, int(left))
    return poll


# ---- one session ------------------------------------------------------------------------------


# (a session that meets a fault in a check would otherwise mend rc64 in the middle of a run)
HANDS_OFF = (
    "\n\nWrite only the workspace's answer files. Never change rc64 itself: its source, tests, "
    "skills, agents and settings stay as they are. Where a check of rc64 looks wrong, leave the "
    "item undone and say in the report which check and why."
)


def command(claude: str, tier: tiers.Tier, text: str, settings: str | None,
            dirs: list[str]) -> list[str]:  # fmt: skip
    cmd = [*shlex.split(claude), "-p", text + HANDS_OFF, "--output-format", "json", "--model",
           tier.model_id, "--effort", tier.effort, "--permission-mode", "acceptEdits",
           "--allowedTools", *ALLOWED_TOOLS]  # fmt: skip
    for d in dirs:
        cmd += ["--add-dir", d]
    return cmd + (["--settings", settings] if settings else [])


def parse(stdout: str) -> dict[str, Any]:
    """The session's JSON result (the last JSON object on stdout), or {}."""
    for line in reversed(stdout.strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if isinstance(d, dict):
                return d
    try:
        d = json.loads(stdout)
    except ValueError:
        return {}
    if isinstance(d, list):
        d = next((x for x in reversed(d) if isinstance(x, dict) and x.get("type") == "result"), {})
    return d if isinstance(d, dict) else {}


def session_tokens(res: dict[str, Any]) -> dict[str, int]:
    """The session's own tokens (`usage`: the main loop; its agents are logged by `record`)."""
    u = res.get("usage") or {}
    return {
        "input": int(u.get("input_tokens") or 0),
        "output": int(u.get("output_tokens") or 0),
        "cache_read": int(u.get("cache_read_input_tokens") or 0),
        "cache_creation": int(u.get("cache_creation_input_tokens") or 0),
    }


def progress(ws: Workspace) -> tuple[Any, ...]:
    """What a batch changes when it does any work: versions written, ladder events, store
    records, re-queue rows."""
    sem = ws.semantics()
    mine = ("r:", "v:", "d:", "u:")
    vers = tuple(sorted((k, (v.get("ai") or {}).get("version")) for k, v in sem.items()
                        if k[:2] in mine and isinstance(v, dict) and v.get("ai")))  # fmt: skip
    # program-level records (overview, brief, architecture, ...): a pass that only writes one
    # from the store has made progress too (rc64-run: an integrate replay read as stuck)
    # (compared whole: the docs and the bugs keep a version per doc and per routine)
    prog: dict[str, Any] = sem.get("_program") or {}
    whole = hashlib.sha256(json.dumps(prog, sort_keys=True).encode()).hexdigest()
    n = []
    for p in (tiers.state_path(ws.root), answers.store_path(ws.root),
              ws.dir / "ai" / "routines" / "requeue.jsonl"):  # fmt: skip
        n.append(len(p.read_text(encoding="utf-8").splitlines()) if p.is_file() else 0)
    return (vers, whole, *n)


@dataclass
class Options:
    allow: set[str] | None = None
    only: set[str] | None = None
    per_batch: int = 8
    tier: str = "medium"
    claude: str = "claude"
    settings: str | None = None
    wait: bool = False
    poll: int = 900
    batches: int | None = None  # an operator's stop after N sessions (a step-by-step run)
    pass_: str = "routines"  # or "variables", "data",
    # "integrate" (architect D9)
    exclude: set[str] = field(default_factory=set)  # units the full run left out
    before: Callable[[], None] | None = None  # run before each look at what is left
    run: str = field(default_factory=lambda: f"batch-{time.strftime('%Y%m%dT%H%M%S')}")
    repo: Path = field(default_factory=lambda: Path(__file__).resolve().parents[3])


def one(ws: Workspace, ids: list[str], n: int, o: Options, cfg: tiers.Tiers,
        runner: Callable[..., Any]) -> dict[str, Any]:  # fmt: skip
    """Run one session; its batch row (stop `usage_limit` when the output says so)."""
    from rc64.ai import packet_files  # noqa: PLC0415

    tier = cfg.by_name[o.tier]
    text = prompt(ws, ids, o.run, o.allow, o.only, o.pass_, Path(o.repo))
    dirs = [str(ws.root), str(packet_files.sealed_root())]
    packet_files.sealed_root().mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "RC64_WORKSPACE": str(ws.root), "RC64_AI_RUN": o.run}
    t0 = time.time()
    p = runner(command(o.claude, tier, text, o.settings, dirs), cwd=o.repo, env=env,
               capture_output=True, text=True, check=False)  # fmt: skip
    res = parse(p.stdout or "")
    result = str(res.get("result") or "")
    failed = bool(res.get("is_error") or p.returncode)
    # a limit is read from the errors, stderr and a failed result (a long report that mentions
    # one in passing is not a limit)
    # (a successful report's "no usage limit was hit" is not one: negated lines are left out)
    told = result if failed else "\n".join(
        ln for ln in result[:400].splitlines() if not NEGATED.search(ln))  # fmt: skip
    seen = "\n".join([str(p.stderr or ""), "\n".join(map(str, res.get("errors") or [])), told])
    if not res:
        seen += "\n" + str(p.stdout or "")[-2000:]
    limit = usage_limit(seen)
    tokens = session_tokens(res)
    row = {
        "run": o.run, "batch": n, "routines": ids, "at": now(), "seconds": round(time.time() - t0),
        "exit": p.returncode, "session": res.get("session_id"), "turns": res.get("num_turns"),
        "is_error": res.get("is_error"), "subtype": res.get("subtype"),
        "cost_usd": res.get("total_cost_usd"), "tokens": tokens,
        "models": sorted((res.get("modelUsage") or {}).keys()),
        "denials": len(res.get("permission_denials") or []),
        "denied": [str((d.get("tool_input") or {}).get("command") or d.get("tool_name"))[:160]
                   for d in res.get("permission_denials") or [] if isinstance(d, dict)],
        "stop": LIMIT if limit else None, **({k: limit[k] for k in ("message", "resets",
                                                                    "resets_at")} if limit else {}),
        "result": str(res.get("result") or "")[-600:],
    }  # fmt: skip
    calls.append(calls.log_path(ws.root),
                 calls.entry(TASK, f"batch:{n}", run=o.run, tier=tier.name, model=tier.model_id,
                             effort=tier.effort, tokens=tokens,
                             outcome="error" if (p.returncode or res.get("is_error")) else
                             "accepted", source="live", agent=res.get("session_id")))  # fmt: skip
    return row


def integrate_status(ws: Workspace) -> dict[str, Any]:
    """The integrate pass (architect D9): the program is left while the reconciliation set is
    not empty or no architecture is written for today's packet."""
    import argparse  # noqa: PLC0415

    from rc64.ai import architect, reconcile  # noqa: PLC0415
    from rc64.cli_architect import _context  # noqa: PLC0415

    c = _context(argparse.Namespace(workspace=str(ws.root), store=None, tiers=None))
    rs = reconcile.gather(c["ws"], c["facts"])
    rec = architect.current(c["facts"].semantics)
    todo = sum(len(rs[k]) for k in ("routines", "variables", "data", "items"))
    left = todo > 0 or rec is None or rec.get("answer_key") != c["key"]
    row = {"subject": "program", "tier": c["task"]["tier"]}
    owed = [k + r["subject"] for k in ("routines", "variables", "data") for r in rs[k]]
    owed += [str(it["item"]) for it in rs["items"]]
    return {"left": [row] if left else [], "waiting": [], "given_up": [],
            "owed": [c["key"] if todo == 0 else "", *sorted(owed)],
            "done": int(not left), "fixpoint": not left, "variables": True,
            "order": ["program"] if left else []}  # fmt: skip


def _same(old: dict[str, Any], new: dict[str, Any]) -> bool:
    """The integrate pass still owes exactly what it owed before the session: whatever that wrote
    (the overview once more, the same words), it got nowhere."""
    return bool(new["left"]) and old.get("owed") is not None and old["owed"] == new.get("owed")


def left_status(ws: Workspace, cfg: tiers.Tiers, o: Options) -> dict[str, Any]:
    if o.exclude and o.pass_ == "routines":
        # (left out of the queue itself, so the settle lets their callers run past them)
        import dataclasses  # noqa: PLC0415

        from rc64.ai import routine_queue  # noqa: PLC0415
        from rc64.semantics import rewritten  # noqa: PLC0415

        every = o.only or {r["subject"] for r in routine_queue.state(
            rewritten.load(ws), ws.semantics(), ws.root, None)}  # fmt: skip
        o = dataclasses.replace(o, only=set(every) - o.exclude)
    st = _left_status(ws, cfg, o)
    if o.exclude:  # (never put to a session again; nor do they block their callers)
        for k in ("left", "blocked", "waiting"):
            st[k] = [r for r in st.get(k, []) if r["subject"] not in o.exclude]
        st["order"] = [s for s in st.get("order", []) if s not in o.exclude]
    return st


def _left_status(ws: Workspace, cfg: tiers.Tiers, o: Options) -> dict[str, Any]:
    from rc64.semantics import rewritten  # noqa: PLC0415

    if o.pass_ == "integrate":
        return integrate_status(ws)
    if o.pass_ == "rewrite":
        from rc64.cli_rewrite import rewrite_status  # noqa: PLC0415

        return rewrite_status(ws)
    if o.pass_ == "docs":
        from rc64.cli_docs_ai import docs_status  # noqa: PLC0415

        return docs_status(ws)
    if o.pass_ == "bugs":
        from rc64.cli_bugs_ai import bugs_status  # noqa: PLC0415

        return bugs_status(ws, o.only)
    if o.pass_ == "labels":
        return labels_status(ws, o.only)
    if o.pass_ in ("variables", "data"):
        return variable_status(ws, cfg, o.allow, o.only, o.pass_)
    return settle.status(ws, rewritten.load(ws), cfg, o.allow, o.only)


def labels_status(ws: Workspace, only: set[str] | None) -> dict[str, Any]:
    """The answered routines with a branch target still under a tool's name."""
    from rc64.cli_labels import open_routines  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415

    facts = Facts.load(ws)
    ids = [r for r, _n in open_routines(facts) if only is None or r in only]
    return {"left": [{"subject": r} for r in ids], "order": ids, "waiting": [], "given_up": [],
            "done": len(facts.of("routine")) - len(ids), "variables": True,
            "fixpoint": not ids}  # fmt: skip


def variable_status(ws: Workspace, cfg: tiers.Tiers, allow: set[str] | None,
                    only: set[str] | None, pass_: str = "variables") -> dict[str, Any]:  # fmt: skip
    """The variable groups left to ask (no written answer for the current packet, task open) or
    to write only (the answer is recorded: no call, whatever models are allowed), those waiting
    at a model not allowed, and those given up; `fixpoint` when none is left or waiting."""
    from rc64.cli_variables import queue_rows  # noqa: PLC0415
    from rc64.semantics import rewritten  # noqa: PLC0415

    if pass_ == "data":
        from rc64.cli_data import queue_rows  # noqa: PLC0415
    rows = [r for r in queue_rows(ws, rewritten.load(ws)) if only is None or r["group"] in only]
    todo = [r for r in rows if not r["written"] and r["state"] != "given_up"]
    stored = [r["group"] for r in todo if r["state"] == "done"]
    ok = [r for r in todo if r["group"] in stored or allow is None
          or cfg.by_name[r["tier"]].model in allow]  # fmt: skip
    waiting = [r for r in todo if r not in ok]
    left = [{"subject": r["group"], **({"write_only": True} if r["group"] in stored else {})}
            for r in ok]  # fmt: skip
    st = {"left": left, "order": [r["group"] for r in ok],
          "waiting": [{"subject": r["group"], "tier": r["tier"]} for r in waiting],
          "given_up": [{"subject": r["group"]} for r in rows
                       if not r["written"] and r["state"] == "given_up"],
          "done": sum(1 for r in rows if r["written"]), "variables": True}  # fmt: skip
    st["fixpoint"] = not st["left"] and not st["waiting"]
    return st


def run(ws: Workspace, o: Options, runner: Callable[..., Any] = subprocess.run,
        sleep: Callable[[float], None] = time.sleep,
        say: Callable[[str], None] = print) -> tuple[int, str]:  # fmt: skip
    """Batches until settled, a usage limit (exit 5; with `wait`, wait and go on), no progress
    (exit 1, `stuck`) or `batches` sessions. Returns (exit code, stop)."""
    from rc64.ai import plan  # noqa: PLC0415

    cfg = plan.load_tiers(None)
    if o.tier not in cfg.by_name:
        raise BatchError(f"no tier {o.tier!r} in the tier file")
    n = len(rows(ws.root))
    with Lock(ws.root):
        made = 0
        first = True
        while True:
            if o.before:
                o.before()
            st = left_status(ws, cfg, o)
            if first and st["left"]:  # the round's estimate before it runs
                first = False
                say_estimate(ws, o, st, say)
            if not st["left"]:
                stop = SETTLED if st["fixpoint"] else BLOCKED
                say(f"{stop}: " + "; ".join(status_text(st)))
                return (0 if stop == SETTLED else 1), stop
            if o.batches is not None and made >= o.batches:
                say(f"stopped after {made} batch(es) as asked; left: "
                    + " ".join(r["subject"] for r in st["left"]))  # fmt: skip
                return 0, DONE_BATCHES
            ids = settle.next_batch(st, o.per_batch)
            n += 1
            made += 1
            before = progress(ws)
            say(f"batch {n} (run {o.run}): {' '.join(ids)}")
            row = one(ws, ids, n, o, cfg, runner)
            after = progress(ws)
            if row["stop"] == LIMIT and not row["exit"] and not row["is_error"]:
                # a successful session's report that mentions a limit in passing ("no usage
                # limit was hit") is no limit when everything it was given is now done
                left = {r["subject"] for r in left_status(ws, cfg, o)["left"]}
                if not left & set(ids):
                    row["stop"], row["limit_mentioned"] = None, row.pop("message", None)
            if row["stop"] is None and (after == before or _same(st, left_status(ws, cfg, o))):
                row["stop"] = STUCK
            tiers.append_jsonl(log_path(ws.root), row)
            say(describe(row))
            if row["stop"] == STUCK:
                return 1, STUCK
            if row["stop"] == LIMIT:
                if not o.wait:
                    return EXIT_LIMIT, LIMIT
                secs = wait_seconds(row, o.poll)
                say(f"waiting {secs} s for the usage limit to reset")
                sleep(secs)


def say_estimate(ws: Workspace, o: Options, st: dict[str, Any],
                 say: Callable[[str], None]) -> None:  # fmt: skip
    """State the calls and output tokens the subjects left will cost, with and without the
    triage of moved answers, and log it in `.rc64/ai/batch/estimates.jsonl`."""
    from rc64.cli_triage import estimate, estimate_lines  # noqa: PLC0415

    subjects = [r["subject"] for r in st["left"]] + [r["subject"] for r in st.get("blocked", [])]
    if o.pass_ == "integrate":  # (the reconciliation set, per pass; the architect is one call)
        from rc64.ai import reconcile  # noqa: PLC0415
        from rc64.semantics import rewritten  # noqa: PLC0415

        try:
            rs = reconcile.gather(ws, rewritten.load(ws))
            for what in ("routines", "variables", "data"):
                if rs[what]:
                    for line in estimate_lines(
                        estimate(ws, what, [r["subject"] for r in rs[what]])
                    ):
                        say(line)
            say("architect: one call (or a carry) after the set is settled")
        except Exception as exc:  # noqa: BLE001 (an estimate never stops a run)
            say(f"re-ask estimate: not made ({exc})")
        return
    if o.pass_ == "labels":
        say(f"branch labels: {len(subjects)} calls at about 1,500 output tokens each")
        return
    if o.pass_ == "bugs":
        say(f"bugs: {len(subjects)} bug-analyst call(s), see `rc64 ai bugs plan` for tokens and "
            "VICE runs; one fix round per routine with a refuted forced test")  # fmt: skip
    if o.pass_ == "rewrite":
        say(f"final rewrite: {len(subjects)} call(s) ({', '.join(subjects)}), see "
            "`rc64 ai rewrite estimate` for tokens")  # fmt: skip
        return
    if o.pass_ == "docs":
        say(
            f"docs: {len(subjects)} doc-writer call(s) ({', '.join(subjects)}), see "
            "`rc64 ai docs plan` for tokens; one fix round per doc with a refuted test"
        )
        return
    try:
        e = estimate(ws, o.pass_, subjects)
    except Exception as exc:  # noqa: BLE001 (an estimate never stops a run)
        say(f"re-ask estimate: not made ({exc})")
        return
    for line in estimate_lines(e):
        say(line)
    tiers.append_jsonl(batch_dir(ws.root) / "estimates.jsonl",
                       {"run": o.run, "at": now(), "full": e["full"], "triage": e["triage"],
                        "rows": e["rows"]})  # fmt: skip


def counts(st: dict[str, Any]) -> dict[str, int]:
    """The units of a status, counted."""
    return {
        "done": st.get("done", 0),
        "left": len(st["left"]) + len(st.get("blocked", [])),
        "waiting": len(st.get("waiting", [])),
        "given_up": len(st.get("given_up", [])),
    }


def status_text(st: dict[str, Any]) -> list[str]:
    if not st.get("variables"):
        return settle.text(st)
    ids = " ".join(r["subject"] + ("(write only)" if r.get("write_only") else "")
                   for r in st["left"]) or "-"  # fmt: skip
    wait = " ".join(f"{r['subject']}({r['tier']})" for r in st["waiting"]) or "-"
    return [f"done {st['done']}; left {len(st['left'])}: {ids}",
            f"waiting at a model not allowed: {wait}",
            f"given up: {' '.join(r['subject'] for r in st['given_up']) or '-'}"]  # fmt: skip


def status_lines(ws: Workspace, allow: set[str] | None, only: set[str] | None,
                 pass_: str = "routines") -> list[str]:  # fmt: skip
    from rc64.ai import plan  # noqa: PLC0415
    from rc64.semantics import rewritten  # noqa: PLC0415

    out = []
    for r in rows(ws.root):
        t = r.get("tokens") or {}
        out.append(describe(r) + f"; session tokens out {t.get('output', 0):,}, cache read "
                   f"{t.get('cache_read', 0):,}; {r.get('seconds')} s")  # fmt: skip
    cfg = plan.load_tiers(None)
    from rc64.cli_bugs_ai import bugs_status  # noqa: PLC0415
    from rc64.cli_docs_ai import docs_status  # noqa: PLC0415
    from rc64.cli_rewrite import rewrite_status  # noqa: PLC0415

    st = (integrate_status(ws) if pass_ == "integrate"
          else docs_status(ws) if pass_ == "docs"
          else bugs_status(ws, only) if pass_ == "bugs"
          else rewrite_status(ws) if pass_ == "rewrite"
          else labels_status(ws, only) if pass_ == "labels"
          else variable_status(ws, cfg, allow, only, pass_) if pass_ in ("variables", "data")
          else settle.status(ws, rewritten.load(ws), cfg, allow, only))  # fmt: skip
    return [*out, *status_text(st)]

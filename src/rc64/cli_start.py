"""`rc64 start <workspace>`: find where the real program takes over in a packed or cracked
release, and make the workspace from the machine at that moment.

Between `rc64 init` (or `rc64 load`) and `rc64 analyze`. The path from power-on is recorded, the
free rule settles a program with nothing or only decrunchers in front of it, stored answers
replay, and when a judgement is needed the command says so (exit 10: `/re-start`) or, with
`--session`, starts one model session for it. `--at` and `--press` or `--script` set the start by
hand. Exit codes: 0 the search is over (started, clean, or a fallback with its reason), 2 bad
input, 5 a usage limit, 10 a model's answer is needed, 11 the same in replay mode.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from rc64.store.workspace import Workspace

TASK = "start-session"
LIMIT_EXIT = 5
SESSIONS = 3  # tried when one ends without an answer


def say(text: str) -> None:
    print(f"rc64 start: {text}", flush=True)


def _ws(arg: str | None) -> Workspace:
    return Workspace.find(Path(arg) if arg else Path.cwd())


def path_lines(path: dict[str, Any], answers: list[dict[str, Any]]) -> list[str]:
    """The path for people, one line per hand-over and screen."""
    rows: list[tuple[int, str]] = []
    for h in path["handovers"]:
        rows.append((h["step"], f"{h['id']:4} frame {h['frame']:5}  {h['from']} {h['how']} -> "
                     f"{h['to']}  {h['kind']}, {h['written']} bytes written before"))  # fmt: skip
    for i, r in enumerate(path["rests"]):
        text = " / ".join(r["text"][:3]) or "(no text)"
        line = f"{r['id']:4} frame {r['frame']:5}  screen ({r['why']}): {text}"
        if i < len(answers):
            a = answers[i]
            line += "  <- " + (", ".join(a["keys"]) if a["do"] == "press" else "wait")
        rows.append((r["step"], line))
    out = [t for _s, t in sorted(rows, key=lambda x: x[0])]
    if path["stop"]:
        out.append(f"stopped: {path['stop']['reason']} at {path['stop']['pc']}")
    return out


def _by_hand(args: argparse.Namespace, ws: Workspace) -> int:
    from rc64.start import finish, search  # noqa: PLC0415
    from rc64.start import path as pathmod  # noqa: PLC0415
    from rc64.trace import inputs  # noqa: PLC0415

    if args.script:
        try:
            s = search.scripted(ws, inputs.load(Path(args.script)))
        except inputs.ScriptError as exc:
            raise search.SearchError(str(exc)) from exc
    else:
        s = search.Search(ws)
        if args.press:
            s.state.update(answers=[], final=None, failed=[])
            for given in args.press:
                keys = [k for k in given.split(",") if k]
                bad = pathmod.check_answers(keys)
                if bad or not keys:
                    raise search.SearchError(bad[0] if bad else "--press names no input")
                s.answers.append({"do": "press", "keys": keys, "why": "given by the user",
                                  "rest": f"s{len(s.answers) + 1}"})  # fmt: skip
            s.route = s.follow(s.answers)
            del s.answers[len(s.route.rests) :]
    s.save()
    if not args.at:
        print("\n".join(path_lines(s.path(), s.answers)))
        say("no start was set: add --at with a hand-over or an address")
        return 0
    if args.dry_run:
        print("\n".join(path_lines(s.path(), s.answers)))
    got = finish.start_at(s, args.at, "the user", "set by hand", say)
    return 0 if got is None else 1


def cmd_start(args: argparse.Namespace) -> int:  # noqa: PLR0911
    from rc64.start import finish, search, write  # noqa: PLC0415

    try:
        ws = _ws(args.workspace)
        old = ws.semantics().get("_program", {}).get("start")
        if args.show:
            return _show(ws, old, args.json)
        if write.named(ws) and not args.force:
            print("rc64 start: this workspace holds names already; another start would orphan "
                  "them (--force)", file=sys.stderr)  # fmt: skip
            return 2
        if args.at or args.press or args.script:
            return _by_hand(args, ws)
        if old is not None and not (args.again or args.ask):
            say(f"the search is done ({old['status']}): {old['why']} (--again repeats it)")
            return 0
        if not args.ask and search.original(ws)[0].lower().endswith(".vsf"):
            raise search.SearchError("a snapshot starts at the moment it was taken: nothing to "
                                     "search (--ask searches from there)")  # fmt: skip
        s = search.Search(ws)
        if args.again:
            s.state.update(decision=None, answers=[], final=None, failed=[])
            s.route = s.follow([])
        s.decide(args.ask)
        s.save()
        from rc64 import cli_start_ai  # noqa: PLC0415

        cli_start_ai.advance(s, args.run)
        print("\n".join(path_lines(s.path(), s.answers)))
        if args.dry_run:
            print(json.dumps(s.state["decision"], indent=1))
            return 0
        rc = finish.finish(s, say)
        while rc in (finish.ASK_AGAIN, finish.NEEDS_IDLE) and cli_start_ai.advance(s, args.run):
            rc = finish.finish(s, say)
        if rc == finish.DONE:
            return 0
    except search.SearchError as exc:
        return _not_searched(args, exc)
    except (search.PathError, OSError) as exc:
        print(f"rc64 start: {exc}", file=sys.stderr)
        return 2
    from rc64.ai import answers  # noqa: PLC0415

    dec = s.state["decision"]
    say("the start is proven; what the program does on its own is still to be said"
        if rc == finish.NEEDS_IDLE else
        "a judgement is needed: " + "; ".join(dec["reasons"]))  # fmt: skip
    if answers.mode() == "replay":
        print("rc64 start: replay mode and no recorded answer", file=sys.stderr)
        return 11
    if args.session:
        return _sessions(ws, args)
    say(f"run /re-start {ws.root}, or set the start with --at (see --dry-run for the path)")
    return finish.NEEDS_MODEL


def _not_searched(args: argparse.Namespace, exc: Exception) -> int:
    """An input with nothing to search (a cartridge, a tune) is `clean`; a request by hand that
    cannot be met is an error."""
    from rc64.start import write  # noqa: PLC0415

    if args.at or args.press or args.script or "nothing to search" not in str(exc):
        print(f"rc64 start: {exc}", file=sys.stderr)
        return 2
    write.record(_ws(args.workspace), write.body("clean", "the free rule", str(exc)))
    say(str(exc))
    return 0


def _show(ws: Workspace, rec: dict[str, Any] | None, as_json: bool) -> int:
    if rec is None:
        print("no search yet: run `rc64 start`")
        return 1
    if as_json:
        print(json.dumps(rec, indent=1))
        return 0
    at = f" at {rec['entry']}" if rec.get("entry") else ""
    print(f"program start version {rec['version']}: {rec['status']}{at}, chosen by "
          f"{rec['chosen_by']}: {rec['why']}")  # fmt: skip
    path = json.loads((ws.dir / "start" / "path.json").read_text()) if (
        ws.dir / "start" / "path.json").is_file() else None  # fmt: skip
    if path is not None:
        print("\n".join(path_lines(path, path["answers"])))
    return 0


# ---- the model session --------------------------------------------------------------------------


def prompt(ws: Workspace, run: str) -> str:
    return (
        f"/re-start {ws.root}\n\nThis is an unattended run (run {run}); nobody will answer "
        f"questions. Pass --run {run} to every command that takes it. Run every shell command as "
        "`uv run rc64 ...` from the repository with the workspace as an argument: other commands, "
        "`cd`, shell variables and pipes are denied. Follow the skill to its end: packet, the "
        "start-finder agent at the packet's model and effort, record, and again until `write` "
        "exits 0. If a usage limit stops you, stop at once: the next run goes on from the "
        "workspace's state. Never edit facts, sources or settings by hand."
    )


def session(ws: Workspace, args: argparse.Namespace, run: str, runner: Any = subprocess.run) -> Any:
    """One `claude -p` session of the skill; its usage limit, "error", or None."""
    from rc64.ai import batch, calls, plan  # noqa: PLC0415

    tier = plan.load_tiers(None).by_name["low"]
    cmd = batch.command(args.claude, tier, prompt(ws, run), args.settings, [str(ws.root)])
    env = {**os.environ, "RC64_WORKSPACE": str(ws.root), "RC64_AI_RUN": run}
    p = runner(cmd, cwd=args.repo, env=env, capture_output=True, text=True, check=False)
    res = batch.parse(p.stdout or "")
    result = str(res.get("result") or "")
    failed = bool(res.get("is_error") or p.returncode or not res)
    seen = "\n".join([str(p.stderr or ""), result if failed else "",
                      str(p.stdout or "")[-2000:] if not res else ""])  # fmt: skip
    limit = batch.usage_limit(seen) if failed else None
    calls.append(calls.log_path(ws.root),
                 calls.entry(TASK, "program", run=run, tier=tier.name, model=tier.model_id,
                             effort=tier.effort, tokens=batch.session_tokens(res),
                             outcome="error" if failed else "accepted", source="live",
                             agent=res.get("session_id")))  # fmt: skip
    if failed and limit is None:
        say("the session failed: " + (result or str(p.stderr or "no output"))[-300:])
    return limit or ("error" if failed else None)


def _sessions(ws: Workspace, args: argparse.Namespace) -> int:
    from rc64.ai import batch  # noqa: PLC0415
    from rc64.start import write  # noqa: PLC0415

    run = args.run or os.environ.get("RC64_AI_RUN") or "start"
    left = SESSIONS
    before = (ws.semantics().get("_program", {}).get("start") or {}).get("version", 0)
    while left:
        say(f"one model session of /re-start ({shlex.split(args.claude)[0]})")
        got = session(ws, args, run)
        rec = ws.semantics().get("_program", {}).get("start")
        if rec is not None and rec["version"] > before:
            say(f"{rec['status']}: {rec['why']}")
            return 0
        if isinstance(got, dict):
            if not args.wait:
                say(f"usage limit: {got['message']}")
                return LIMIT_EXIT
            time.sleep(batch.wait_seconds(got, args.poll))
            continue
        left -= 1
    why = f"{SESSIONS} model sessions ended without a start"
    write.record(ws, write.body("fallback", "the fallback", why))
    say(f"the workspace stays as it is: {why}")
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    from rc64 import restore  # noqa: PLC0415
    from rc64.store.workspace import Workspace  # noqa: PLC0415

    ws = Workspace(Path(args.workspace))
    try:
        if args.file:
            restore.read(Path(args.file))
            shutil.copyfile(args.file, ws.dir / restore.NAME)
        rows = restore.apply(ws)
    except restore.RestoreError as exc:
        print(f"rc64 restore: {exc}", file=sys.stderr)
        return 2
    for r in rows:
        print(f"put back: {r['what']}, {r['bytes']} bytes at {', '.join(r['at'])} ({r['source']})")
    if not rows:
        print("nothing to put back")
    return 0


def add(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    r = sub.add_parser("restore", help="put back texts that were changed before the program was "
                       "packed, from a file that says what belongs where")  # fmt: skip
    r.add_argument("workspace")
    r.add_argument("file", nargs="?", help="the file (default: the one the workspace was given)")
    r.set_defaults(func=cmd_restore)
    p = sub.add_parser(
        "start",
        help="find where the real program takes over in a packed or cracked release, and make "
        "the workspace from the machine at that moment",
        description="Exit codes: 0 the search is over, 2 bad input, 5 usage limit, 10 a model's "
        "answer is needed (/re-start), 11 the same in replay mode.",
    )
    p.add_argument("workspace", nargs="?")
    p.add_argument("--at", metavar="H|ADDR", help="set the start by hand: a hand-over (h4) or an "
                   "address (4000: the first time the path runs it)")  # fmt: skip
    p.add_argument("--press", action="append", metavar="KEYS", help="the input for each screen in "
                   "turn (space; n; joy2:fire; a comma presses one after another)")  # fmt: skip
    p.add_argument("--script", metavar="FILE", help="an input script in place of the answers")
    p.add_argument("--ask", action="store_true", help="ask the model whatever the free rule says")
    p.add_argument("--again", action="store_true", help="search again from the original input")
    p.add_argument("--force", action="store_true", help="also in a workspace that holds names")
    p.add_argument("--dry-run", action="store_true", help="show the path and the rule's decision")
    p.add_argument("--show", action="store_true", help="the result of the last search")
    p.add_argument("--json", action="store_true", help="with --show")
    p.add_argument("--session", action="store_true", help="start a model session when one is "
                   "needed (`claude -p`)")  # fmt: skip
    p.add_argument("--wait", action="store_true", help="with --session: sleep over a usage limit")
    p.add_argument("--poll", type=int, default=1800, help="seconds to sleep when it names no "
                   "reset (1800)")  # fmt: skip
    p.add_argument("--claude", default="claude", help="the Claude Code command")
    p.add_argument("--settings", metavar="FILE", help="settings for the session")
    p.add_argument("--repo", default=".", help="the repository the session runs in")
    p.add_argument("--run", help="run id for the call log")
    p.set_defaults(func=cmd_start)

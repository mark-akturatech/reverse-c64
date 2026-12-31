"""`rc64 pipeline run | plan | status | stages`: the whole run, `/rc64 <input>` (rc64-run).

`run` takes an input file (a new workspace under `work/<name>/`, or the one `--workspace`
names) or an existing workspace (resume), and runs every stage not done, unattended: it waits at
a usage limit (`--no-wait`: exit 5), states an estimate before each stage, leaves out a unit that
makes no progress, and records everything in `.rc64/run/events.jsonl`. `--detach` starts it as
its own process with its output in `.rc64/run/run.log`, started again when it dies (`supervise`).
`stop` ends it. `plan` prints the order and every
stage's estimate with no call; `status` where a run stands; `stages` the stages found.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any

EXIT_INPUT = 2


def _paths(args: argparse.Namespace) -> tuple[Path | None, Path]:
    """The input file (or None for a workspace given) and the workspace."""
    given = Path(args.target)
    if given.is_dir() and (given / ".rc64" / "project.json").is_file():
        return None, given.resolve()
    if args.workspace:
        return given.resolve(), Path(args.workspace).resolve()
    name = re.sub(r"[^A-Za-z0-9_.-]+", "_", given.stem).strip("_.") or "program"
    return given.resolve(), (Path.cwd() / "work" / name).resolve()


def _init_args(args: argparse.Namespace) -> list[str]:
    out: list[str] = []
    for e in args.entry or []:
        out += ["--entry", e]
    if args.load:
        out += ["--load", args.load]
    if args.boot:
        out += ["--boot", args.boot]
    if args.member:
        out += ["--member", args.member]
    return out


def _options(args: argparse.Namespace) -> Any:
    from rc64.fullrun import runner  # noqa: PLC0415

    inp, ws = _paths(args)
    return runner.Options(ws=ws, input=inp, init_args=_init_args(args), member=args.member,
                          wait=not getattr(args, "no_wait", False),
                          sessions=getattr(args, "sessions", None),
                          from_stage=getattr(args, "from_stage", None),
                          retry_failed=getattr(args, "retry_failed", False), tier=args.tier,
                          per_batch=args.per_batch, claude=args.claude, settings=args.settings,
                          poll=args.poll, deep=args.deep, deep_tier=args.deep_tier,
                          restore=(Path(args.restore).resolve() if args.restore
                                   else None))  # fmt: skip


def _detach(args: argparse.Namespace, ws: Path) -> int:
    from rc64.fullrun import state  # noqa: PLC0415

    log = state.run_dir(ws) / "run.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    argv = [a for a in sys.argv[1:] if a != "--detach"]
    if not argv or argv[0] != "pipeline":
        argv = ["pipeline", "run", *argv]
    argv.append("--supervised")
    with log.open("a", encoding="utf-8") as fh:
        p = subprocess.Popen([sys.executable, "-m", "rc64.cli", *argv], stdout=fh,  # noqa: S603
                             stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             start_new_session=True, cwd=Path.cwd(),
                             env={**os.environ, "PYTHONUNBUFFERED": "1"})  # fmt: skip
    print(f"rc64 pipeline: started pid {p.pid} on {ws}; log {log}")
    print(f"follow it with `rc64 pipeline status {ws}` (or tail the log); end it with `rc64 "
          f"pipeline stop {ws}`")  # fmt: skip
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    from rc64.fullrun import runner, supervise, turn  # noqa: PLC0415

    try:
        o = _options(args)
        runner.check_input(o)
        if args.detach:
            return _detach(args, o.ws)
        if args.supervised:
            again = [a for a in sys.argv[1:] if a != "--supervised"]
            return supervise.run(o.ws, again, say=lambda s: print(s, flush=True))
        supervise.asked_to_stop(o.ws)
        turn.open_queue()
        return runner.run(o, say=lambda s: print(s, flush=True))
    except runner.RunError as exc:
        print(f"rc64 pipeline run: {exc}", file=sys.stderr)
        return EXIT_INPUT


def cmd_stop(args: argparse.Namespace) -> int:
    """The owner's end of a run: said in its events, then the process asked to go."""
    from rc64.fullrun import state  # noqa: PLC0415

    root = Path(args.target).resolve()
    if not state.path(root).is_file():
        print(f"rc64 pipeline stop: no run recorded in {root}", file=sys.stderr)
        return 1
    holder = _holder(root)
    evs = state.events(root)
    if holder is None and state.over(evs) is not None:
        print("no run in progress")
        return 0
    state.append(root, state.run_id(evs) or "", "-", "stop", why="rc64 pipeline stop")
    if holder is not None:
        os.kill(holder, signal.SIGTERM)
    print(f"stopped{f' pid {holder}' if holder else ''}; `rc64 pipeline run {root}` goes on "
          "from there")  # fmt: skip
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    from rc64.fullrun import estimate, runner, stages, state  # noqa: PLC0415
    from rc64.load import zipped  # noqa: PLC0415
    from rc64.store.workspace import Workspace  # noqa: PLC0415

    o = _options(args)
    try:
        runner.check_input(o)
    except runner.RunError as exc:
        print(f"rc64 pipeline plan: {exc}", file=sys.stderr)
        return EXIT_INPUT
    cat = stages.find(o.repo)
    ws = Workspace(o.ws)
    if o.input and not ws.exists() and zipped.is_zip(o.input):
        print("\n".join(zipped.pick(o.input, o.member).lines))
    evs = state.events(ws.root) if ws.exists() else []
    if o.deep is not None:  # (as a run started with these options would have it)
        evs = [*evs, {"event": "run", "stage": "-", "run": "", "deep": o.deep}]
    if tier := o.deep_tier or state.option(evs, "deep_tier"):
        os.environ[runner.DEEP_TIER] = tier
    st = state.stage_states(evs, cat)
    for p in cat.problems:
        print(f"stage declaration refused: {p}")
    print(f"plan for {o.ws}" + (f" from {o.input}" if o.input else ""))
    calls = output = 0
    unknown = False
    for s in cat.order:
        tag = st[s.name]["state"]
        if tag in ("done", "missing", "off"):
            print(f"  {s.name:12} {s.row:5} {tag}" + (f" (it runs with --{s.flag})"
                                                      if tag == "off" else ""))  # fmt: skip
            continue
        try:
            e = estimate.stage(ws if ws.exists() else None, s, evs, o.per_batch, o.repo,
                               state.failed_units(evs, s.name))  # fmt: skip
        except Exception as exc:  # noqa: BLE001 (a plan never fails on an estimate)
            e = {"lines": [f"{s.name}: estimate not made ({exc})"], "calls": None}
        print(f"  {s.name:12} {s.row:5} {tag}: {s.title}")
        for line in e["lines"]:
            print(f"      {line}")
        if e.get("calls") is None:
            unknown = True
        else:
            calls += e["calls"]
            output += e.get("output") or 0
    print(f"total: about {calls} model calls and {output:,} output tokens"
          + (" for the stages that can be estimated now; the rest after the static analysis"
             if unknown else ""))  # fmt: skip
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    from rc64.fullrun import stages, state  # noqa: PLC0415
    from rc64.store.workspace import Workspace  # noqa: PLC0415

    o = _options(args)
    ws = Workspace(o.ws)
    if not state.path(ws.root).is_file():
        print(f"rc64 pipeline status: no run recorded in {o.ws}", file=sys.stderr)
        return 1
    cat = stages.find(o.repo)
    evs = state.events(ws.root)
    st = state.stage_states(evs, cat)
    holder = _holder(ws.root)
    for v in st.values():  # (a run that was killed holds nothing: it is stopped, not running)
        if v["state"] == "running" and holder is None:
            v["state"] = "stopped (no run holds the workspace; start it again to resume)"
    rows = []
    for s in cat.order:
        row: dict[str, Any] = {"stage": s.name, "row": s.row, **st[s.name]}
        row["failed_units"] = sorted(state.failed_units(evs, s.name))
        if s.kind == "batch" and ws.exists() and not ws.facts_stale():
            row["units"] = _units(ws, s, set(row["failed_units"]))
            if row["state"] == "done":
                row["units"] = _settled(row["units"], row.get("last") or {})
        rows.append(row)
    if args.json:
        print(json.dumps({"run": state.run_id(evs), "stages": rows}, indent=1, default=str))
        return 0
    print(
        f"run {state.run_id(evs)} on {ws.root}"
        + (f" (in progress, pid {holder})" if holder else " (no run in progress)")
    )
    for r in rows:
        last = r.get("last") or {}
        u = r.get("units")
        utxt = (f"; units done {u['done']}, left {u['left']}, waiting {u['waiting']}, given up "
                f"{u['given_up']}" if u else "")  # fmt: skip
        if u and u.get("moved"):
            utxt += f" ({u['moved']} moved since by later stages, to be written again)"
        ftxt = f"; failed units {' '.join(r['failed_units'])}" if r["failed_units"] else ""
        why = f" ({last['why']})" if last.get("why") else ""
        when = f" at {last['at']}" if last.get("at") else ""
        print(f"  {r['stage']:12} {r['row']:5} {r['state']}{when}{why}{utxt}{ftxt}")
    return 0


def _holder(root: Path) -> int | None:
    """The pid of the live run holding the workspace's lock, or None."""
    from rc64.ai import batch  # noqa: PLC0415
    from rc64.fullrun import state  # noqa: PLC0415

    try:
        pid = int(json.loads((state.run_dir(root) / "lock").read_text()).get("pid") or 0)
    except (OSError, ValueError):
        return None
    return pid if pid and batch._alive(pid) else None


def _units(ws: Any, s: Any, exclude: set[str]) -> dict[str, int] | None:
    from rc64.ai import batch, plan  # noqa: PLC0415

    try:
        st = batch.left_status(ws, plan.load_tiers(None),
                               batch.Options(pass_=s.run["batch"], exclude=exclude))  # fmt: skip
    except Exception:  # noqa: BLE001 (status never fails on one pass)
        return None
    return batch.counts(st)


def _settled(live: dict[str, int] | None, last: dict[str, Any]) -> dict[str, int] | None:
    """A finished stage's counts: what it settled at, not today's recount. A later stage's
    renames move packets of settled units; those are `moved` (their answers stand until the
    integrate pass writes them again), never unfinished work of this stage."""
    was = last.get("units")
    if live is None:
        return was
    if was is None:  # (a `done` recorded before the counts were)
        was = {**live, "done": live["done"] + live["left"], "left": 0}
    return {**was, "moved": live["left"]}


def cmd_stages(args: argparse.Namespace) -> int:
    from rc64.fullrun import runner, stages  # noqa: PLC0415

    cat = stages.find(runner.REPO)
    for s in cat.order:
        what = "missing (planned, not built yet)" if s.planned else s.kind
        print(
            f"{s.name:18} {s.row:5} {what:34} needs {','.join(s.needs) or '-'}; after "
            f"{','.join(s.after) or '-'}; makes {','.join(s.makes) or '-'}  [{s.source}]"
        )
    for p in cat.problems:
        print(f"refused: {p}", file=sys.stderr)
    return EXIT_INPUT if cat.problems else 0


def add(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    pp = sub.add_parser("pipeline", help="the whole run, /rc64 <input>: every stage, unattended "
                        "and resumable")  # fmt: skip
    s = pp.add_subparsers(dest="pipeline_command", metavar="command")

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument(
            "target",
            help="an input file (.prg, .d64, .vsf, .crt, ..., or a .zip "
            "holding one) or a workspace",
        )
        p.add_argument("-w", "--workspace", help="the workspace for an input (default "
                       "work/<input name>)")  # fmt: skip
        p.add_argument("--entry", action="append", metavar="ADDR", help="rc64 init --entry")
        p.add_argument("--load", metavar="ADDR", help="rc64 init --load")
        p.add_argument("--boot", metavar="NAME", help="rc64 init --boot")
        p.add_argument("--member", metavar="NAME", help="a zip: the member to take (default: a "
                       "fixed rule; `plan` prints the list)")  # fmt: skip
        p.add_argument("--tier", default="medium", help="the tier of the orchestrating "
                       "sessions (default medium)")  # fmt: skip
        p.add_argument("--deep", action=argparse.BooleanOptionalAction, default=None,
                       help="also run the deep rewrite, one session over the whole program (off by "
                       "default; a resumed run keeps what it was started with)")  # fmt: skip
        p.add_argument("--restore", metavar="FILE", help="texts that somebody changed in this "
                       "copy, to put back before anything is read (`rc64 restore`)")  # fmt: skip
        p.add_argument("--deep-tier", metavar="TIER", help="its tier, or MODEL:EFFORT, in place "
                       "of the `deep` setting of tiers.json")  # fmt: skip
        p.add_argument("--per-batch", type=int, default=8, help="units per batch session")
        p.add_argument("--claude", default="claude", help="the claude command (tests: a fake)")
        p.add_argument("--settings", metavar="FILE", help="a settings file for the sessions "
                       "(rc64 never writes one)")  # fmt: skip
        p.add_argument("--poll", type=int, default=900, help="seconds to wait at a usage limit "
                       "that gives no reset time")  # fmt: skip

    p = s.add_parser("run", help="run every stage not done (resumes a stopped run)")
    common(p)
    p.add_argument("--no-wait", action="store_true", help="at a usage limit stop (exit 5)")
    p.add_argument("--sessions", type=int, help="stop after N sessions (an operator's stop)")
    p.add_argument("--from", dest="from_stage", metavar="STAGE",
                   help="run this stage and everything after it again")  # fmt: skip
    p.add_argument("--retry-failed", action="store_true", help="put the units left out back")
    p.add_argument("--detach", action="store_true", help="run as its own process; output in "
                   ".rc64/run/run.log")  # fmt: skip
    p.add_argument("--supervised", action="store_true", help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_run)
    p = s.add_parser("stop", help="stop the run of a workspace (it is not started again by itself)")
    p.add_argument("target", help="the workspace")
    p.set_defaults(func=cmd_stop)
    p = s.add_parser("plan", help="the order and each stage's estimate (no call)")
    common(p)
    p.set_defaults(func=cmd_plan)
    p = s.add_parser("status", help="where a run stands, per stage and unit")
    common(p)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_status)
    p = s.add_parser("stages", help="the stages found, their order, and the missing ones")
    p.set_defaults(func=cmd_stages)

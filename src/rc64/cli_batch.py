"""`rc64 ai batch run | carry | status`: unattended `claude -p` batches of `/re-routines` (or, with
`--pass variables`, `/re-variables` over the variable groups; `--pass data`, `/re-data` over the
data groups; `--pass integrate`, `/re-integrate` over the program; `--pass rewrite`,
`/re-rewrite` over its modules), resumable across usage windows.
`carry` writes what needs no model, with no session."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from rc64.store.workspace import Workspace, WorkspaceError


def _set(text: str | None, rid: bool = False, cells: bool = False,
         data: bool = False) -> set[str] | None:  # fmt: skip
    if not text:
        return None
    words = text.replace(",", " ").split()
    if cells:
        return {w if w.startswith("cell:") else f"cell:{w}" for w in words}
    if data:
        return {w if w.startswith("data:") else f"data:{w}" for w in words}
    if rid:
        from rc64.ai.routine_checks import rid_of  # noqa: PLC0415

        return {rid_of(w) for w in words}
    return set(words)


def _carry(ws: Workspace, pass_: str, run: str | None, exclude: set[str] | None = None) -> None:
    """Write what needs no model and say what was written and what must be asked."""
    from rc64.ai import write_stored  # noqa: PLC0415

    every = pass_ in ("all", "integrate")
    if not every and pass_ not in write_stored.PASSES:
        return
    res = write_stored.run(
        ws, write_stored.PASSES if every else (pass_,), architecture=every, exclude=exclude,
        run_id=run, say=lambda s: print(s, flush=True))  # fmt: skip
    print("\n".join(res.lines()), flush=True)


def cmd_run(args: argparse.Namespace) -> int:
    from rc64.ai import batch  # noqa: PLC0415

    try:
        ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
        cells = args.pass_ == "variables"
        data = args.pass_ == "data"
        o = batch.Options(allow=_set(args.allow_models),
                          only=_set(args.only, rid=not (cells or data), cells=cells, data=data),
                          per_batch=args.per_batch, tier=args.tier, claude=args.claude,
                          settings=args.settings, wait=args.wait, poll=args.poll,
                          batches=args.batches, pass_=args.pass_)  # fmt: skip
        if args.run:
            o.run = args.run
        o.before = lambda: _carry(ws, args.pass_, o.run)
        code, _stop = batch.run(ws, o)
    except (WorkspaceError, batch.BatchError, KeyError) as exc:
        print(f"rc64 ai batch run: {exc}", file=sys.stderr)
        return 2
    return code


def cmd_carry(args: argparse.Namespace) -> int:
    from rc64.ai import answers  # noqa: PLC0415

    try:
        ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
        if stale := ws.facts_stale():
            raise WorkspaceError(f"facts_stale: {stale}")
        _carry(ws, args.pass_, args.run, set((args.exclude or "").replace(",", " ").split()))
    except (WorkspaceError, answers.AnswerError, KeyError) as exc:
        print(f"rc64 ai batch carry: {exc}", file=sys.stderr)
        return 2
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    from rc64.ai import batch  # noqa: PLC0415

    try:
        ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
        cells = args.pass_ == "variables"
        data = args.pass_ == "data"
        only = _set(args.only, rid=not (cells or data), cells=cells, data=data)
        print("\n".join(batch.status_lines(ws, _set(args.allow_models), only, args.pass_)))
    except (WorkspaceError, KeyError) as exc:
        print(f"rc64 ai batch status: {exc}", file=sys.stderr)
        return 2
    return 0


def add(s: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    b = s.add_parser("batch", help="unattended claude -p batches of /re-routines (resumable)")
    sub = b.add_subparsers(dest="batch_command", metavar="command")

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("workspace", nargs="?")
        p.add_argument("--only", metavar="IDS", help="a subset (comma or space separated ids)")
        p.add_argument("--allow-models", metavar="KEYS",
                       help="tier-file model keys to ask (default: every model)")  # fmt: skip
        p.add_argument("--pass", dest="pass_",
                       choices=("routines", "labels", "variables", "data", "integrate", "rewrite",
                                "bugs", "docs"),
                       default="routines", help="the pass to run (default routines)")  # fmt: skip

    p = sub.add_parser("run", help="batches until settled, a usage limit (exit 5) or stuck")
    common(p)
    p.add_argument(
        "--per-batch",
        type=int,
        default=8,
        help="routines per session (the orchestrator's context; agents are not cut)",
    )
    p.add_argument("--tier", default="medium", help="the tier whose model and effort run the "
                   "orchestrating session (default medium)")  # fmt: skip
    p.add_argument("--claude", default="claude", help="the claude command (tests: a fake)")
    p.add_argument("--settings", metavar="FILE", help="a settings file for the session "
                   "(e.g. the hooks, once approved); rc64 never writes one")  # fmt: skip
    p.add_argument("--wait", action="store_true", help="at a usage limit, wait and go on")
    p.add_argument("--poll", type=int, default=900, help="seconds to wait when no reset is given")
    p.add_argument("--batches", type=int, help="stop after N sessions (a step-by-step run)")
    p.add_argument("--run", help="run name (default batch-<time>)")
    p.set_defaults(func=cmd_run)
    p = sub.add_parser("carry", help="write every unit whose answer is stored or carried, in one "
                       "process, to the fixpoint (no model, no session)")  # fmt: skip
    p.add_argument("workspace", nargs="?")
    p.add_argument("--pass", dest="pass_", choices=("routines", "variables", "data", "all"),
                   default="all", help="default all, and the architecture after them")  # fmt: skip
    p.add_argument("--exclude", metavar="IDS", help="units to leave alone (full ids)")
    p.add_argument("--run", help="run name for the call log")
    p.set_defaults(func=cmd_carry)
    p = sub.add_parser("status", help="the batches run, their stops and what is left")
    common(p)
    p.set_defaults(func=cmd_status)

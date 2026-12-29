"""`rc64 clean`: the source without what a crack left and, with --deep, without the bytes nothing
uses (clean-source). No model is called."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from rc64.store.workspace import Workspace


def cmd_clean(args: argparse.Namespace) -> int:
    from rc64.clean import run  # noqa: PLC0415
    from rc64.fullrun import state as pipeline_state  # noqa: PLC0415
    from rc64.trace.compare import CompareError  # noqa: PLC0415

    ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
    why = ws.facts_stale()
    if why:
        print(f"rc64: {why}", file=sys.stderr)
        return 2
    if args.undo:
        run.revert(ws)
        print(f"the exact source is at {ws.main_asm}")
        return 0
    deep = args.deep
    if deep is None:  # (as the run was started)
        deep = bool(pipeline_state.option(pipeline_state.events(ws.root), "deep"))
    try:
        got = run.make(ws, deep, args.frames, not args.no_vice, args.again,
                       lambda s: print(s, file=sys.stderr, flush=True))  # fmt: skip
    except (run.CleanError, CompareError) as exc:
        print(f"rc64 clean: {exc}", file=sys.stderr)
        return 1
    if not got.done:
        print(f"no clean source: {got.why}; {ws.main_asm} is the exact one")
        return 0
    s = got.state
    by: dict[str, int] = {}
    for u in s["units"]:
        by[u["kind"]] = by.get(u["kind"], 0) + u["cells"]
    print(f"removed {sum(by.values())} bytes ("
          + ", ".join(f"{k} {n}" for k, n in by.items())
          + f"), {len(s['changed'])} changed place(s) put back; the program has "
          f"{s['program']['bytes']} bytes: docs/REMOVED.md")  # fmt: skip
    for k in s["kept"]:
        print(f"  stays: {k['start']}-{k['end']} ({k['kind']}): {k['why']}")
    print(f"clean source: {ws.root / 'main.asm'}")
    print(f"exact source: {ws.main_asm}")
    return 0


def add(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    p = sub.add_parser(
        "clean",
        help="the source without a crack's leftovers (--deep: without anything nothing uses)",
        description="Remove what a crack left in the program, each piece tested first, and write "
        "the source again; the exact source moves to exact/. docs/REMOVED.md lists what went.",
    )
    p.add_argument("workspace", nargs="?")
    p.add_argument("--deep", action=argparse.BooleanOptionalAction, default=None,
                   help="also remove unexplained bytes, filler and code nothing can reach "
                   "(default: as the run of the workspace was started)")  # fmt: skip
    p.add_argument("--frames", type=int, default=1500, help="frames per script (default 1500)")
    p.add_argument("--no-vice", action="store_true", help="test on rc64's machine only")
    p.add_argument("--again", action="store_true", help="test again what was tested")
    p.add_argument("--undo", action="store_true", help="put the exact source back at the root")
    p.set_defaults(func=cmd_clean)

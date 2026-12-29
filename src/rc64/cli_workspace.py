"""`rc64 workspace move`: a workspace to another directory, its own paths following."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def cmd_move(args: argparse.Namespace) -> int:
    from rc64.store import move  # noqa: PLC0415

    try:
        n = move.move(Path(args.source), Path(args.dest))
    except (move.MoveError, OSError) as exc:
        print(f"rc64 workspace move: {exc}; nothing was moved", file=sys.stderr)
        return 1
    print(f"{Path(args.dest).resolve()} ({n} files named the old place and follow)")
    return 0


def add(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    p = sub.add_parser("workspace", help="move a workspace to another directory")
    s = p.add_subparsers(dest="workspace_command", metavar="command", required=True)
    m = s.add_parser("move", help="move it, with the paths inside it; refused while a run is on")
    m.add_argument("source", metavar="FROM")
    m.add_argument("dest", metavar="TO")
    m.set_defaults(func=cmd_move)

"""`rc64 docs` and `rc64 audit`: the generated docs and the obligation ledger."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from rc64.store.workspace import Workspace


def _ready(args: argparse.Namespace, name: str) -> Workspace | None:
    ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
    stale = ws.facts_stale()
    if stale:
        print(f"rc64 {name}: {stale}", file=sys.stderr)
        return None
    return ws


def cmd_docs(args: argparse.Namespace) -> int:
    from rc64 import pipeline  # noqa: PLC0415
    from rc64.render.memory_map import MapError  # noqa: PLC0415
    from rc64.render.tree import PlanError  # noqa: PLC0415

    ws = _ready(args, "docs")
    if ws is None:
        return 2
    try:
        files, notes = pipeline.docs(ws)
    except (MapError, PlanError) as exc:
        print(f"rc64 docs: {exc}", file=sys.stderr)
        return 1
    for p in files:
        print(f"wrote {p}")
    for n in notes:
        print(f"  note: {n}")
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    from rc64 import audit  # noqa: PLC0415

    ws = _ready(args, "audit")
    if ws is None:
        return 2
    led = audit.ledger(ws)
    if args.json:
        sys.stdout.write(audit.to_json(led))
    else:
        print("\n".join(audit.lines(led)))
    return 1 if audit.is_open(led) else 0


def add(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    p = sub.add_parser("docs", help="write docs/MEMORY_MAP.md, DATA_FORMATS.md and VERIFICATION.md")
    p.add_argument("workspace", nargs="?", help="workspace directory (default: found from here)")
    p.set_defaults(func=cmd_docs)
    p = sub.add_parser("audit", help="what is still owed per routine and data object")
    p.add_argument("workspace", nargs="?", help="workspace directory (default: found from here)")
    p.add_argument("--json", action="store_true", help="the whole ledger as one JSON object")
    p.set_defaults(func=cmd_audit)

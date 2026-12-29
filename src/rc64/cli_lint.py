"""`rc64 lint [WORKSPACE]`: faults in the rendered source a reader would see (`rc64.lint`)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from rc64.store.workspace import Workspace, WorkspaceError


def cmd_lint(args: argparse.Namespace) -> int:
    from rc64 import lint  # noqa: PLC0415
    from rc64.clean import view  # noqa: PLC0415
    from rc64.semantics import tables  # noqa: PLC0415

    try:
        ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
        ws = view.shown(ws)  # (what its reader opens)
        facts = tables.load(ws, moves=True)
    except WorkspaceError as exc:
        print(f"rc64 lint: {exc}", file=sys.stderr)
        return 2
    if not (ws.root / "main.asm").is_file():
        print("rc64 lint: no rendered source: run rc64 build first", file=sys.stderr)
        return 2
    found = lint.workspace(ws, facts)
    if args.json:
        print(json.dumps({"findings": [f.row() for f in found], "counts": lint.counts(found),
                          "tool_names": lint.tool_names(ws.root, facts)}, indent=1))  # fmt: skip
        return 1 if found else 0
    for f in found:
        print(f"{f.file}:{f.line}: {f.code}: {f.text}: {f.why}")
    print(lint.summary(found, ws.root, facts))
    return 1 if found else 0


def add(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    p = sub.add_parser(
        "lint",
        help="faults in the rendered source: tool names left, unnamed addresses, stale names",
        description="rc64 lint [WORKSPACE]: reads the rendered source tree and exits 1 on any "
        "finding (file, line, code, text); the last line counts them and the tool names left.",
    )
    p.add_argument("workspace", nargs="?")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_lint)

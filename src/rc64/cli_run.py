"""`rc64 run`: one routine, or a short sequence, of an analysed workspace on the sandbox.

Reads the facts, never writes them: `--save` puts the JSON report under `.rc64/runs/`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from rc64.store.workspace import Workspace


def _addr(text: str) -> int:
    t = text.strip()
    if t.startswith("r:"):
        t = t[2:]
    return int(t.lstrip("$"), 16)


def cmd_run(args: argparse.Namespace) -> int:
    from rc64.facts import Facts  # noqa: PLC0415
    from rc64.trace import check, sandbox  # noqa: PLC0415

    ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
    why = ws.facts_stale()
    if why:
        print(f"rc64: {why}", file=sys.stderr)
        return 1
    facts = Facts.load(ws)
    sets: dict[str, int] = {}
    for item in args.set or []:
        name, eq, value = item.partition("=")
        if not eq:
            print(f"rc64 run: --set {item}: expected CELL=VALUE", file=sys.stderr)
            return 2
        sets[name.strip()] = int(value.strip().lstrip("$"), 16) & 0xFF
    try:
        seq = [sandbox.Step(_addr(args.routine))] + [
            sandbox.Step(_addr(t)) for t in args.then or []
        ]
    except ValueError:
        print("rc64 run: a routine is an address such as r:$C000", file=sys.stderr)
        return 2
    seq[-1].times = max(1, args.times)
    try:
        report = sandbox.run(
            facts, facts.image, seq, args.context, sets, args.max_steps, check=args.check
        )
    except sandbox.SandboxError as exc:
        print(f"rc64 run: {exc}", file=sys.stderr)
        return 1
    if args.save:
        key = sandbox.run_key(ws.project()["sha256"], report)
        out = ws.dir / "runs" / f"{args.routine.replace('r:', '').lstrip('$').upper()}-{key}.json"
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n")
    if args.json:
        print(json.dumps(report, indent=1, sort_keys=True))
    else:
        print("\n".join(check.text(report)))
        if args.save:
            print(f"saved: {out}")
    # a disagreement the analysis already lists as an open question does not fail the check
    return 1 if any(not d.get("open") for d in report.get("check", [])) else 0


def add(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    p = sub.add_parser(
        "run",
        help="run a routine on the sandbox (the concrete core; no emulator) and report it",
    )
    p.add_argument("routine", help="the routine's entry: r:$C000 or an address")
    p.add_argument("-w", "--workspace")
    p.add_argument("--context", metavar="ID", help="an entry_state context (default: the first)")
    p.add_argument(
        "--set",
        action="append",
        metavar="CELL=VALUE",
        help="start a register, flag or cell with this value (A=$01, $C090=$12); repeatable",
    )
    p.add_argument(
        "--then", action="append", metavar="ROUTINE", help="run this routine next; repeatable"
    )
    p.add_argument("--times", type=int, default=1, help="run the last routine this many times")
    p.add_argument("--max-steps", type=int, default=1_000_000, help="step budget per run")
    p.add_argument("--check", action="store_true", help="compare the run with the analysis")
    p.add_argument("--json", action="store_true", help="print the report as JSON")
    p.add_argument("--save", action="store_true", help="write the report to .rc64/runs/")
    p.set_defaults(func=cmd_run)

"""`rc64 kb context`: print the KB context a model would be sent for a routine, a data object
or the whole program, and why each entry is in it."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from rc64.ai import kb_context
from rc64.ai.kb_context import Scope
from rc64.analyze.util import parse_hex
from rc64.facts import Facts
from rc64.kb.store import KB
from rc64.store.workspace import Workspace, WorkspaceError


def _scope(facts: Facts, target: str) -> Scope | str:
    """The scope a target names, or an error message."""
    if target == "program":
        return Scope.program()
    routines = {r.id: parse_hex(r.data["entry"]) for r in facts.of("routine")}
    objects = {r.id for r in facts.of("object")}
    if target in routines:
        return Scope.routine(target)
    if target in objects:
        return Scope.object(target)
    try:
        addr = parse_hex(target.split(":", 1)[-1])
    except ValueError:
        return f"{target!r} is not `program`, a routine (`$0810`, `r:$0810`) or an object id"
    rid = f"r:${addr:04X}"
    if rid in routines and not target.startswith(("d:", "u:", "c:")):
        return Scope.routine(rid)
    for o in facts.of("object"):
        if parse_hex(o.data["start"]) == addr and o.data.get("class") != "code":
            return Scope.object(o.id)
    near = sorted(routines, key=lambda r: (abs(routines[r] - addr), r))[:3]
    return f"${addr:04X} starts no routine or object; nearest routines: {', '.join(near) or '-'}"


def run(kb: KB, args: argparse.Namespace) -> int:
    try:
        ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
    except WorkspaceError as e:
        print(f"rc64 kb context: {e}", file=sys.stderr)
        return 2
    facts = Facts.load(ws)
    scope = _scope(facts, args.target)
    if isinstance(scope, str):
        print(f"rc64 kb context: {scope}", file=sys.stderr)
        return 2
    try:
        ctx = kb_context.build(facts, scope, args.profile, kb)
    except ValueError as e:
        print(f"rc64 kb context: {e}", file=sys.stderr)
        return 2
    if args.json:
        print(ctx.to_json())
        return 0
    print(ctx.block, end="")
    print(f"\nselection ({args.profile}, builder v{ctx.version}, core {ctx.core_sha[:12] or '-'}):")
    for eid, d in ctx.selection:
        print(f"  {eid} {d}")
        if args.why:
            for line in ctx.trace.get(eid, []):
                print(f"      {line}")
    if args.why:
        for key in sorted(k for k in ctx.trace if dict(ctx.selection).get(k) is None):
            print(f"  {key}:")
            for line in ctx.trace[key]:
                print(f"      {line}")
    return 0


def run_digest(kb: KB, args: argparse.Namespace) -> int:
    """`rc64 kb digest`: the compact KB layer for a routine (`--routine r:$X -w WS`) or for a
    JSON list of accesses (`--accesses FILE|-`)."""
    import json  # noqa: PLC0415

    from rc64.ai.kbctx import digest as dg  # noqa: PLC0415

    if bool(args.routine) == bool(args.accesses):
        print("rc64 kb digest: give --routine r:$XXXX or --accesses FILE (- for stdin)",
              file=sys.stderr)  # fmt: skip
        return 2
    try:
        if args.accesses:
            raw = sys.stdin.read() if args.accesses == "-" else Path(args.accesses).read_text()
            got = dg.digest_accesses(kb, dg.accesses_from_json(json.loads(raw)))
        else:
            ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
            facts = Facts.load(ws)
            scope = _scope(facts, args.routine)
            if isinstance(scope, str) or scope.kind != "routine":
                print(f"rc64 kb digest: {scope if isinstance(scope, str) else 'not a routine'}",
                      file=sys.stderr)  # fmt: skip
                return 2
            got = dg.digest(facts, kb, scope.ids[0])
    except (WorkspaceError, ValueError, KeyError, TypeError, json.JSONDecodeError) as e:
        print(f"rc64 kb digest: {e}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(got.to_json(), indent=1))
    else:
        print(got.text())
        print(got.techniques_text())
    return 0

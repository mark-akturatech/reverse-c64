"""`rc64 style`: the house-style checks. `check` reports over a workspace's
semantics (names, routine headers against the computed ABI, comments, terminology); `source`
over KickAssembler files. Both report and exit 0 (the write path refuses: `rc64 set`)."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from rc64.store.workspace import Workspace


def cmd_style(args: argparse.Namespace) -> int:
    from rc64.style import report, source, terms  # noqa: PLC0415

    if args.what == "tools":
        return _tools(args)

    if args.what == "check":
        from rc64.semantics import tables  # noqa: PLC0415

        ws = Workspace.find(Path(args.paths[0]) if args.paths else Path.cwd())
        tpath = Path(args.terms) if args.terms else terms.find(ws.root)
        found = report.workspace(tables.load(ws), terms.load(tpath))
        rows = [{"rule": f.rule, "where": f.key, "detail": f.detail} for f in found]
        head = f"{ws.root.name}: terms {tpath or 'none (no TERMINOLOGY.md)'}"
    else:
        tpath = Path(args.terms) if args.terms else None
        rep = source.check_files([Path(p) for p in args.paths], terms.load(tpath))
        rows = [
            {"rule": f.rule, "where": f"{f.file}:{f.line}", "detail": f.detail}
            for f in rep.findings
        ]
        head = "seen: " + ", ".join(f"{k} {v}" for k, v in sorted(rep.counts.items()))
    if args.rule:
        rows = [r for r in rows if r["rule"] in args.rule]
    if args.json:
        print(json.dumps(rows, indent=1))
        return 0
    print(head)
    by = Counter(r["rule"] for r in rows)
    print(
        f"findings {len(rows)}"
        + (": " + ", ".join(f"{k} {by[k]}" for k in sorted(by)) if by else "")
    )
    for r in rows[: args.limit]:
        print(f"  {r['rule']:24} {r['where']:18} {r['detail']}")
    if len(rows) > args.limit:
        print(f"  ... {len(rows) - args.limit} more (--limit N, --rule R, --json)")
    return 0


def _tools(args: argparse.Namespace) -> int:
    """The tool names left in the written source and pages; exit 1 when one
    is neither accounted for nor outside what was asked."""
    from rc64.semantics import tables  # noqa: PLC0415
    from rc64.style import tool_names  # noqa: PLC0415

    ws = Workspace.find(Path(args.paths[0]) if args.paths else Path.cwd())
    facts = tables.load(ws, moves=True)
    hits = tool_names.scan(ws.root, facts)
    bad = any(h.cls == "failure" for h in hits)
    if args.json:
        print(json.dumps({"summary": tool_names.summary(hits),
                          "hits": [h.row() for h in hits]}, indent=1))  # fmt: skip
        return int(bad)
    part = " (partly asked)" if tool_names.partial(facts) else ""
    print(f"{ws.root.name}{part}")
    print("\n".join(tool_names.lines(hits, args.partial)))
    return int(bad)


def add(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    p = sub.add_parser(
        "style",
        help="house-style findings: names, comment kinds, terminology, routine headers",
        description="rc64 style check [WORKSPACE] | rc64 style source FILE... [--terms FILE] | "
        "rc64 style tools [WORKSPACE]: tool names left in the source and docs (exit 1 on one "
        "nothing accounts for). "
        "Reports every house-style finding (the rules of the rc64-house-style skill); writes "
        "nothing and exits 0. A workspace's TERMINOLOGY.md is read from its root or docs/.",
    )
    p.add_argument("what", choices=("check", "source", "tools"))
    p.add_argument("--partial", action="store_true", help="tools: list every class, the "
                   "subjects no pass was asked about too")  # fmt: skip
    p.add_argument("paths", nargs="*", help="check: the workspace; source: .asm files")
    p.add_argument("--terms", help="a TERMINOLOGY.md to use")
    p.add_argument("--rule", action="append", default=[], help="only this rule (repeatable)")
    p.add_argument("--limit", type=int, default=40, help="findings listed (default 40)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_style)

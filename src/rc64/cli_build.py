"""`rc64 build` and `rc64 verify` in a workspace: the readable and orig trees, a runnable target,
the static build, and the gate on both trees (module-render)."""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

from rc64.store.workspace import Workspace


def _ws(arg: str | None) -> Workspace:
    return Workspace.find(Path(arg) if arg else Path.cwd())


def _require_facts(ws: Workspace) -> str | None:
    why = ws.facts_stale()
    if why:
        print(f"rc64: {why}", file=sys.stderr)
    return why


def _static(ws: Workspace) -> int:
    from rc64 import gate, verify  # noqa: PLC0415

    rep = gate.build_static(ws)
    rel = rep.root.relative_to(ws.root)
    print(f"wrote {rep.files} files: {rel}/main.asm (the facts alone, no semantics)")
    print(verify.report(rep.result))
    for d in rep.attributed[:10]:
        print(f"    {d['address']} differs: object {d['object']} at {d['file']}:{d['line']}")
    return rep.result.status.exit_code


def cmd_build(args: argparse.Namespace) -> int:
    from rc64 import pipeline  # noqa: PLC0415

    ws = _ws(args.workspace)
    if _require_facts(ws):
        return 2
    target = getattr(args, "target", "source") or "source"
    if getattr(args, "static", False):
        if target != "source":
            print("rc64 build: --static renders the source only", file=sys.stderr)
            return 2
        return _static(ws)
    if target == "source" and ws.boot is not None:
        from rc64 import parts_gate  # noqa: PLC0415

        for w in [ws] + [pw for _p, pw in parts_gate.part_workspaces(ws)]:
            rep = pipeline.build(w)
            print(f"wrote {len(rep.files)} files, {rep.lines} lines: {w.main_asm}")
        return 0
    if target == "source":
        rep = pipeline.build(ws)
        by: Counter[str] = Counter(
            str(p.relative_to(ws.root).parent) for p in rep.files if p != ws.main_asm
        )
        dirs = ", ".join(f"{d}/ {n}" for d, n in sorted(by.items()))
        print(f"wrote {len(rep.files)} files, {rep.lines} lines: {ws.main_asm}")
        print(f"  {dirs}")
        print(f"  the orig tree (drift assertions, addresses and bytes): build/orig/, "
              f"{rep.orig_files} files")  # fmt: skip
        for ln in rep.local:
            print(f"  {ln}")
        if rep.raw_left:
            first = ", ".join(dict.fromkeys(rep.raw_left))
            print(f"  {len(rep.raw_left)} addresses left in comments (no label names them): "
                  f"{first[:100]}")  # fmt: skip
        if rep.removed:
            print(f"  removed {len(rep.removed)} files the last build wrote and this one does not")
        if rep.named or rep.wanted:
            print(f"  {rep.named} values written as named constants; {rep.wanted} entries the code "
                  "selects have no name yet")  # fmt: skip
        for name in rep.unused_constants:
            print(f"  _constants.{name} names an entry no index set has: not used")
        print(f"main.asm: {ws.main_asm}")
        return 0
    try:
        tr = pipeline.build_target(ws, target, bool(getattr(args, "drop_unexplained", False)))
    except pipeline.TargetError as exc:
        print(f"rc64 build: {exc}", file=sys.stderr)
        return 2
    total = sum(e - s for s, e, _c in tr.dropped)
    print(f"wrote {tr.output} ({target}): {tr.kept} bytes kept, {total} dropped")
    for s, e, c in tr.dropped[:40]:
        print(f"  dropped ${s:04X}-${e - 1:04X} {e - s:6d} bytes  {c}")
    if len(tr.dropped) > 40:
        print(f"  ... {len(tr.dropped) - 40} more dropped ranges")
    if target == "pruned":
        print("  the kept set is inferred evidence: run the build to see whether it still works")
    for n in tr.notes:
        print(f"  note: {n}")
    return 0


def _clean(ws: Workspace) -> tuple[bool, str] | None:
    """The clean source at the root still gives the program that was tested."""
    from rc64.clean import run, view  # noqa: PLC0415

    if not view.applied(ws):
        return None
    try:
        same = run.tested(ws)
    except run.CleanError as exc:
        return False, str(exc)
    return same, ("the clean source gives the program that was tested" if same else
                  "the clean source is not the one that was tested: run `rc64 clean`")  # fmt: skip


def verify_workspace(ws: Workspace) -> int:
    from rc64 import pipeline, verify  # noqa: PLC0415

    if _require_facts(ws):
        return 2
    wv = pipeline.verify_workspace(ws)
    print(verify.report(wv.result))
    rd = wv.readable
    if rd.get("status") == "identical":
        print("  the readable tree assembles to the same bytes, with no warning")
    elif rd:
        print(f"  the readable tree does not match the orig tree: {rd['status']}")
        for d in rd.get("diffs", [])[:10]:
            print(f"    {d['address']} differs: object {d['object']} at {d['file']}:{d['line']}")
        for line in [*rd.get("errors", []), *rd.get("warnings", [])][:10]:
            print(f"    {line}")
    for w in wv.warnings:
        print(f"  assembler warning (fails the gate): {w}")
    for d in wv.attributed:
        what = "dropped" if d.get("dropped") else "extra" if d.get("extra") else "differs"
        print(f"    {d['address']} {what}: object {d['object']} at {d['file']}:{d['line']}")
    for a in wv.assets:
        print(f"  asset {a['file']} ({a['object']}): {a['problem']}")
    if wv.source_changed:
        print(
            f"  note: {len(wv.source_changed)} rendered files were edited since `rc64 build` "
            f"(first: {wv.source_changed[0]})"
        )
    if ws.boot is not None:
        from rc64 import parts_gate  # noqa: PLC0415

        cv = parts_gate.verify(ws, wv.result.status.name)
        for line in cv.lines:
            print(line)
        if not cv.ok:
            return max(1, wv.result.status.exit_code)
    clean = _clean(ws)
    if clean is not None:
        print(f"  {clean[1]}")
        return wv.result.status.exit_code or int(not clean[0])
    return wv.result.status.exit_code


def add(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    p = sub.add_parser("build", help="render main.asm from the facts, or a runnable target")
    p.add_argument(
        "--target",
        choices=("source", "restore", "pruned"),
        default="source",
        help="source: the readable tree at the root and the orig tree under build/orig/ "
        "(default); restore: a PRG that puts a snapshot back and continues it; pruned: only the "
        "bytes the analysis keeps (snapshot PRG, or a cartridge)",
    )
    p.add_argument(
        "--static",
        action="store_true",
        help="render the facts alone (no semantics: tool names, no prose, one module) into "
        "build/static/ and check it assembles to the input bytes",
    )
    p.add_argument(
        "--drop-unexplained",
        action="store_true",
        help="pruned only: also drop bytes no evidence explains (by default they are kept, "
        "because nothing proves them unused)",
    )
    p.add_argument("workspace", nargs="?")
    p.set_defaults(func=cmd_build)

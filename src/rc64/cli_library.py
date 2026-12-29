"""`rc64 ai library add | match | show | retire | use`: the routine library.
Nothing here calls a model or writes facts; only `add`, `retire` and `use` write, and only
the library document or the workspace's pin."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from rc64.store.workspace import Workspace, WorkspaceError


def _ws(arg: str | None) -> Workspace:
    return Workspace.find(Path(arg) if arg else Path.cwd())


def _path(args: argparse.Namespace, ws: Workspace | None, write: bool) -> Path | None:
    from rc64.ai import library  # noqa: PLC0415

    p = library.resolve(ws.root if ws else None, args.library)
    if p is None and write and not args.library:
        p = library.default_path()  # (`add` with nothing set writes the user default)
    return p


def cmd_add(args: argparse.Namespace) -> int:
    from rc64.ai import library  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415

    try:
        ws = _ws(args.workspace)
        path = _path(args, ws, write=True)
        if path is None:
            print("rc64 ai library: the library is off", file=sys.stderr)
            return 2
        doc = library.load(path)
        rep = library.add(doc, ws, Facts.load(ws))
    except (WorkspaceError, ValueError) as exc:
        print(f"rc64 ai library add: {exc}", file=sys.stderr)
        return 2
    if not args.dry_run:
        library.save(path, doc)
    if args.json:
        print(json.dumps({"library": str(path), **rep}, indent=1))
        return 0
    why = Counter(rep["left_out"].values())
    votes = Counter(v["vote"] for v in rep["votes"])
    print(f"library {path}{' (dry run, not written)' if args.dry_run else ''}")
    n = {k: len(rep[k]) for k in ("added", "changed", "kept", "retired")}
    counts = ", ".join(f"{k} {v}" for k, v in n.items())
    print(f"program {rep['program']} {rep['title']}: {counts}")
    print("left out: " + (", ".join(f"{k} {n}" for k, n in sorted(why.items())) or "none"))
    gone = ", ".join(f"{k} {n}" for k, n in rep["text_left_out"].items())
    print(f"text left out (it held a tool's name): {gone}")
    print("votes on other programs' entries: "
          + (", ".join(f"{k} {n}" for k, n in sorted(votes.items())) or "none"))  # fmt: skip
    return 0


def _rows(ws: Workspace, facts: Any, path: Path) -> list[dict[str, Any]]:
    from rc64.ai import library  # noqa: PLC0415
    from rc64.ai.library_match import Index, shapes  # noqa: PLC0415

    index = Index(library.load(path)["entries"])
    prog = library.program_of(ws, facts.semantics)[0]
    out = []
    for rid, s in sorted(shapes(facts).items()):
        found = index.match(s, prog)
        if found:
            out.append({"routine": rid, "length": s.length, "label": (facts.semantics.get(rid)
                        or {}).get("label"), "leads": [
                {"id": x.id, "grade": x.grade, "share": x.share, "label": x.entry.get("label"),
                 "also": list(x.also), "title": x.entry["source"].get("title")}
                for x in found]})  # fmt: skip
    return out


def cmd_match(args: argparse.Namespace) -> int:
    from rc64.facts import Facts  # noqa: PLC0415

    try:
        ws = _ws(args.workspace)
        path = _path(args, ws, write=False)
        if path is None or not path.is_file():
            print("rc64 ai library match: no library (see --library, RC64_LIBRARY)",
                  file=sys.stderr)  # fmt: skip
            return 2
        facts = Facts.load(ws)
        rows = _rows(ws, facts, path)
    except (WorkspaceError, ValueError) as exc:
        print(f"rc64 ai library match: {exc}", file=sys.stderr)
        return 2
    n = len(facts.of("routine"))
    grades = Counter(r["leads"][0]["grade"] for r in rows)
    if args.json:
        print(json.dumps({"library": str(path), "routines": n, "matched": len(rows),
                          "grades": dict(grades), "rows": rows}, indent=1))  # fmt: skip
        return 0
    for r in rows:
        own = f" (now {r['label']})" if r["label"] else ""
        for x in r["leads"]:
            share = f" {x['share']:.2f}" if x["grade"] == "near" else ""
            also = f" (+{len(x['also'])} alike)" if x["also"] else ""
            print(f"{r['routine']} {r['length']:4d} {x['grade']}{share} {x['label']}{also} "
                  f"[{x['id']}, {x['title']}]{own}")  # fmt: skip
    print(f"{len(rows)} of {n} routines matched: "
          + (", ".join(f"{g} {grades[g]}" for g in ("exact", "shape", "near") if grades[g])
             or "none"))  # fmt: skip
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    from rc64.ai import library  # noqa: PLC0415

    ws = None
    try:
        ws = _ws(args.workspace) if args.workspace else None
    except WorkspaceError:
        ws = None
    path = _path(args, ws, write=False)
    if path is None or not path.is_file():
        print("rc64 ai library show: no library", file=sys.stderr)
        return 2
    doc = library.load(path)
    if args.id:
        e = next((x for x in doc["entries"] if x["id"] == args.id), None)
        if e is None:
            print(f"rc64 ai library show: no entry {args.id}", file=sys.stderr)
            return 1
        print(json.dumps(e, indent=1, ensure_ascii=False))
        return 0
    print(f"library {path}: {len(doc['entries'])} entries")
    for sha, p in sorted(doc["programs"].items()):
        print(f"  {sha} {p['title']}: {p['entries']} active of {p['routines']} routines")
    for e in sorted(doc["entries"], key=lambda x: x["id"]):
        if args.all or e["status"] == "active":
            print(f"{e['id']} {e['status']} {e['length']:4d} {e['label']}")
    return 0


def cmd_retire(args: argparse.Namespace) -> int:
    from rc64.ai import library  # noqa: PLC0415

    path = _path(args, None, write=False)
    if path is None or not path.is_file():
        print("rc64 ai library retire: no library", file=sys.stderr)
        return 2
    doc = library.load(path)
    try:
        e = library.retire(doc, args.id, args.why)
    except KeyError as exc:
        print(f"rc64 ai library retire: {exc}", file=sys.stderr)
        return 1
    library.save(path, doc)
    print(f"retired {e['id']} ({e['label']}): {args.why}")
    return 0


def cmd_use(args: argparse.Namespace) -> int:
    from rc64.ai import library  # noqa: PLC0415

    try:
        ws = _ws(args.workspace)
    except WorkspaceError as exc:
        print(f"rc64 ai library use: {exc}", file=sys.stderr)
        return 2
    print(library.pin(ws.root, args.path))
    return 0


def add(s: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    lib = s.add_parser("library", help="the routine library: names from finished programs, "
                       "matched by shape (no model calls)")  # fmt: skip
    ls = lib.add_subparsers(dest="library_command", metavar="command", required=True)

    def common(p: argparse.ArgumentParser, ws: bool = True) -> None:
        if ws:
            p.add_argument("workspace", nargs="?")
        p.add_argument(
            "--library",
            help="the library file (default: RC64_LIBRARY, the "
            "workspace pin, ~/.local/share/rc64/routine-library.json); off = none",
        )

    p = ls.add_parser("add", help="put a finished workspace's standing routines in the library")
    common(p)
    p.add_argument("--dry-run", action="store_true", help="report only, write nothing")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_add)
    p = ls.add_parser("match", help="a workspace's routines with their leads and grades")
    common(p)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_match)
    p = ls.add_parser("show", help="the library's programs and entries, or one entry")
    common(p)
    p.add_argument("--id", help="one entry, as JSON")
    p.add_argument("--all", action="store_true", help="retired entries too")
    p.set_defaults(func=cmd_show)
    p = ls.add_parser("retire", help="take an entry out by hand, with the reason")
    common(p, ws=False)
    p.add_argument("id")
    p.add_argument("--why", required=True)
    p.set_defaults(func=cmd_retire)
    p = ls.add_parser("use", help="pin the workspace to a library file, or off")
    p.add_argument("path", help="the library file, or off")
    p.add_argument("workspace", nargs="?")
    p.set_defaults(func=cmd_use)

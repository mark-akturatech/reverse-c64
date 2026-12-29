"""`rc64 publish`: the finished program as a directory a stranger can open, read, build and play.
It makes `output/<name>/` from the settled records, checks it, shows
on VICE that the program runs, and only then puts it in place. Nothing is uploaded; no model is
called (the captions come from `rc64 ai publish`).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

REFUSED = 1


def _show(problems: list[Any], limit: int = 40) -> None:
    for p in problems[:limit]:
        print(f"  {p.says()}")
    if len(problems) > limit:
        print(f"  and {len(problems) - limit} more")


def _prove(rel: Any, b: Any, pictures: Path) -> tuple[bool, str]:
    """(it runs, what was seen)."""
    from rc64.publish import prove, write  # noqa: PLC0415

    try:
        got = write.proof(rel, b)
    except prove.ProveError as exc:
        return False, f"the program could not be tried on VICE: {exc}"
    pictures.mkdir(parents=True, exist_ok=True)
    for name, p in (("original", got.first), ("release", got.seen)):
        if p is not None:
            (pictures / f"{name}.png").write_bytes(prove.png(p))
    if got.ok and rel.plan.state is not None:
        differs = write.in_step(rel, b)
        if differs:
            return False, f"{rel.runs} does not run as the original does: {differs}"
    if not got.ok:
        return False, f"{rel.runs} does not run when it is opened: {got.why}"
    return True, (f"x64sc {rel.runs}: reaches the first screen of the original "
                  f"({got.same:.1%} of the picture; "
                  f"{pictures})" + (f"; {got.why}" if got.why else "")
                  + ("; in step with it from its first instruction on"
                     if rel.plan.state is not None else ""))  # fmt: skip


def cmd_publish(args: argparse.Namespace) -> int:
    from rc64.clean import view  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415
    from rc64.publish import records, runnable, write  # noqa: PLC0415
    from rc64.store.workspace import Workspace, WorkspaceError  # noqa: PLC0415

    if args.check:
        return _check(Path(args.workspace or "."), args.no_run)
    try:
        ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
        lacks = write.missing(records.Book.of(ws, Facts.load(ws)))
        b = records.Book.of(view.shown(ws))
    except (WorkspaceError, OSError) as exc:
        print(f"rc64 publish: {exc}", file=sys.stderr)
        return 2
    draft = bool(args.draft and (lacks or args.no_run))
    if lacks and not args.draft:
        print(f"{b.title} is not finished:")
        for m in lacks:
            print(f"  - {m}")
        print("no release was written (--draft writes one that says so)")
        return REFUSED
    if args.no_run and not args.draft:
        print("rc64 publish: a release is only written when the program was seen to run (--no-run "
              "goes with --draft)", file=sys.stderr)  # fmt: skip
        return 2
    dest = write.dest_of(ws, b.name, draft, Path(args.dest).resolve() if args.dest else None)
    why = write.foreign(ws, dest) if not draft else None
    if why:
        print(f"rc64 publish: {why}; nothing was replaced", file=sys.stderr)
        return 2
    said = [*lacks, *(["the program has not been tried on an emulator"] if args.no_run else [])]
    try:
        with write.workspace_tmp(ws) as tmp:
            rel = write.make(b, Path(tmp) / b.name, said if draft else [], not args.no_run)
            problems = write.judge(rel, b, draft)
            ran, seen = (False, "not tried on an emulator") if args.no_run else _prove(
                rel, b, ws.dir / "release")  # fmt: skip
            bad = [p for p in problems if not (draft and p.rule in DRAFT_MAY)]
            if problems:
                print(f"{len(problems)} finding(s) of the publish check:")
                _show(problems)
            print(seen)
            if args.draft and bad and ran and all(p.rule in DRAFT_MAY for p in bad):
                return _again(args, b, ws, bad)
            if bad or not ran and not draft:
                print(
                    "no release was written" + (f"; {dest} is as it was" if dest.exists() else "")
                )
                return REFUSED
            write.place(rel, ws, dest, draft)
            write.keep(rel, ws)
    except (write.PublishError, runnable.RunnableError, write.ToolchainError) as exc:
        print(f"rc64 publish: {exc}; no release was written", file=sys.stderr)
        return REFUSED
    _report(rel, b, dest, draft, said)
    return 0


def _again(args: argparse.Namespace, b: Any, ws: Any, bad: list[Any]) -> int:
    """A finished program with findings a draft may have: written as one."""
    from rc64.publish import write  # noqa: PLC0415

    said = [f"{len(bad)} finding(s) of the publish check are open"]
    dest = write.dest_of(ws, b.name, True, Path(args.dest).resolve() if args.dest else None)
    with write.workspace_tmp(ws) as tmp:
        rel = write.make(b, Path(tmp) / b.name, said, True)
        write.place(rel, ws, dest, True)
        write.keep(rel, ws)
    _report(rel, b, dest, True, said)
    return 0


# what a draft may still hold: it is reported, and its README says that the work is not finished
DRAFT_MAY = {"tool_name", "tool_word", "address", "unprocessed", "open", "picture", "unreferenced",
             "removed"}  # fmt: skip


def _report(rel: Any, b: Any, dest: Path, draft: bool, said: list[str]) -> None:
    from rc64.publish import check, readme, write  # noqa: PLC0415

    files = check.files_of(dest)
    n = {d: sum(f.startswith(d) for f in files) for d in ("src/", "assets/", "docs/", "resources/")}
    print(f"{'draft' if draft else 'release'}: {dest}")
    print(f"  {len(files)} files: {rel.runs} (git-ignored)"
          + "".join(f", {k} {v}" for k, v in n.items() if v))  # fmt: skip
    print(f"  not in it, in the workspace's docs/: {', '.join(sorted(rel.stays))}"
          f" ({rel.open} open question(s))")  # fmt: skip
    for x in write.stuck(b.ws):
        print(f"  A CRACK'S LEFTOVER IS STILL IN THE SOURCE: {x}")
    if not readme.editor(b):
        print(
            "  no captions were written yet (/re-publish): pictures carry the pages' own sentences"
        )
    if draft:
        print("  not finished: " + "; ".join(said))
    if rel.left_out:
        print("  not in resources/:")
        for x in rel.left_out[:20]:
            print(f"    {x}")
        if len(rel.left_out) > 20:
            print(f"    and {len(rel.left_out) - 20} more")


def _check(root: Path, no_run: bool) -> int:
    """`--check DIR`: a release that is there, from its files; with the workspace it lies in, by the
    program's own names and on VICE too."""
    from rc64.clean import view  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415
    from rc64.publish import check, records, write  # noqa: PLC0415
    from rc64.store.workspace import Workspace, WorkspaceError  # noqa: PLC0415

    if (root / ".rc64").is_dir():
        got = write.placed(Workspace(root)).get("dest")
        if not got:
            print(f"rc64 publish --check: {root} has no release yet", file=sys.stderr)
            return 2
        root = Path(got)
    if not (root / "main.asm").is_file() or not (root / "README.md").is_file():
        print(f"rc64 publish --check: {root} is no release", file=sys.stderr)
        return 2
    try:
        ws = view.shown(write.workspace_of(root))
        facts = Facts.load(ws)
    except (WorkspaceError, OSError):
        ws, facts = None, None
    name = root.resolve().name.removesuffix("-draft")
    program = None
    if ws is not None and (ws.root / "build" / "main.prg").is_file():
        program = (ws.root / "build" / "main.prg").read_bytes()
    problems = (check.directory(root, facts) + check.rebuilt(root, program)
                + check.standing(root, name))  # fmt: skip
    ran, seen = True, "not tried on an emulator"
    if ws is not None and facts is not None and program and not no_run and not problems:
        b = records.Book.of(ws, facts)
        rel = write.opened(b, root, program)
        ran, seen = _prove(rel, b, ws.dir / "release")
    print(f"{root}: {len(problems)} finding(s)")
    _show(problems)
    print(seen)
    return REFUSED if problems or not ran else 0


def add(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    p = sub.add_parser(
        "publish",
        help="write a finished program as a directory a stranger can open, build and play",
        description="Make output/<name>/ as docs/RELEASE-LAYOUT.md has it: README, source, "
        "data, docs, pictures, "
        "sound and a program that runs when it is opened. Refused with the list of what is missing "
        "when the work is not finished. Nothing is uploaded.",
    )
    p.add_argument("workspace", nargs="?", help="the workspace (with --check also a release)")
    p.add_argument("--draft", action="store_true",
                   help="write an unfinished program too, its README opening with what is "
                        "missing")  # fmt: skip
    p.add_argument("--check", action="store_true", help="only check a release that is there")
    p.add_argument("--dest", metavar="DIR", help="write there instead of output/<name>/")
    p.add_argument(
        "--no-run", action="store_true", help="do not start VICE (with --draft or --check)"
    )
    p.set_defaults(func=cmd_publish)

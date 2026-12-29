"""Semantics commands: `rc64 set` (names, purposes, comments) and `rc64 propose` (changes to the
facts, checked by the `proposals` pass). Exit codes: 0 written, 1 refused by a validator, 2 bad
usage."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from rc64.store.workspace import Workspace, WorkspaceError


def _ws(arg: str | None) -> Workspace:
    return Workspace.find(Path(arg) if arg else Path.cwd())


def cmd_set(args: argparse.Namespace) -> int:
    from rc64.semantics import setter  # noqa: PLC0415
    from rc64.semantics.lock import LockTimeout  # noqa: PLC0415
    from rc64.semantics.naming import Refused  # noqa: PLC0415

    field, rest = args.field, list(args.value)
    want = {"confirm": 0, "comment": 2, "block": 2}.get(field, 1)
    if len(rest) != want:
        form = {
            0: "rc64 set confirm <id>",
            2: f"rc64 set {field} <id> <instruction address> <text|null>",
        }.get(want, f"rc64 set {field} <id> <value|null>")
        print(f"rc64 set: usage: {form}", file=sys.stderr)
        return 2
    at = rest[0] if field in ("comment", "block") else None
    raw = rest[-1] if rest else None
    value = None if raw is None or raw == "null" else raw
    try:
        ws = _ws(args.workspace)
        rec = setter.apply(ws, field, args.id, value, at, check=args.check)
    except Refused as exc:
        print(f"rc64 set: refused: {exc}", file=sys.stderr)
        return 2 if exc.code in ("unknown_field", "bad_usage") else 1
    except (WorkspaceError, LockTimeout) as exc:
        print(f"rc64 set: {exc}", file=sys.stderr)
        return 2
    if args.check:
        print(f"{args.id}: {field} ok (checked, not written)")
        return 0
    shown = "deleted" if value is None and field != "confirm" else "written"
    print(f"{args.id}: {field} {shown}" + ("" if rec else " (record now empty, removed)"))
    return 0


OPTS = ("role", "kind", "stride", "end", "at", "size", "terminator", "grammar", "reason")


def cmd_propose(args: argparse.Namespace) -> int:
    import getpass  # noqa: PLC0415
    import json  # noqa: PLC0415

    from rc64.proposals import commands, filing  # noqa: PLC0415
    from rc64.semantics.lock import LockTimeout  # noqa: PLC0415

    if args.reasons:
        for code, (outcome, meaning) in commands.REASONS.items():
            print(f"{code:22} {outcome:10} {meaning}")
        return 0
    if args.pcommand is None:
        print("rc64 propose: usage: rc64 propose <command> ... (see --help)", file=sys.stderr)
        return 2
    try:
        ws = _ws(args.workspace)
        if args.pcommand == "list":
            rows = filing.listing(ws)
            if args.json:
                print(json.dumps(rows, indent=1))
            else:
                print("\n".join(filing.listing_lines(rows)) if rows else "no proposals")
            return 0
        body = commands.build(args.pcommand, list(args.words), {k: getattr(args, k) for k in OPTS})
        author = args.author or getpass.getuser()
        got = filing.file(ws, body, args.evidence or [], args.why or "", author)
    except commands.BadCommand as exc:
        print(f"rc64 propose: {exc}", file=sys.stderr)
        return 2
    except filing.NotFiled as exc:
        print(str(exc) if exc.code != "duplicate" else f"duplicate: {exc.detail}", file=sys.stderr)
        return 2
    except (WorkspaceError, LockTimeout) as exc:
        print(f"rc64 propose: {exc}", file=sys.stderr)
        return 2
    print(got.proposal["id"])
    print(got.expected)
    return 0


def cmd_review(args: argparse.Namespace) -> int:
    import json  # noqa: PLC0415

    from rc64 import review  # noqa: PLC0415

    try:
        ws = _ws(args.workspace)
        if not ws.facts_path.is_file():
            print("rc64 review: no facts yet: run `rc64 analyze`", file=sys.stderr)
            return 2
        found = review.collect(ws)
    except WorkspaceError as exc:
        print(f"rc64 review: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(found, indent=1) if args.json else "\n".join(review.lines(found)))
    return 0


def add(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    v = sub.add_parser(
        "review",
        help="what to look at after the facts moved: stale names, refused proposals",
        description="Lists semantics records that are stale, absorbed, orphaned or unstamped, "
        "new unnamed pieces left by splits, and deferred, refused and lapsed proposals. "
        "Reads the store and never writes.",
    )
    v.add_argument("workspace", nargs="?")
    v.add_argument("--json", action="store_true")
    v.set_defaults(func=cmd_review)
    from rc64.proposals.commands import COMMANDS  # noqa: PLC0415

    q = sub.add_parser(
        "propose",
        help="ask for a change to the facts, with evidence (checked by `rc64 analyze`)",
        description="rc64 propose <command> ... --evidence <id>... [--why TEXT] [--author NAME]. "
        "Commands: "
        + "; ".join(c.usage for c in COMMANDS.values())
        + ". `rc64 propose list [--json]` shows every proposal with its outcome; "
        "`rc64 propose --reasons` prints the reason codes.",
    )
    q.add_argument("pcommand", nargs="?", metavar="command")
    q.add_argument("words", nargs="*")
    q.add_argument("--evidence", nargs="+", action="extend", metavar="ID")
    q.add_argument("--why")
    q.add_argument("--author")
    for o in OPTS:
        q.add_argument(f"--{o}")
    q.add_argument("--reasons", action="store_true", help="print every reason code")
    q.add_argument("--json", action="store_true", help="with `list`: print JSON")
    q.add_argument("-w", "--workspace")
    q.set_defaults(func=cmd_propose)
    p = sub.add_parser(
        "set",
        help="write a name, purpose or comment to semantics.json (the only write path)",
        description="rc64 set <field> <id> <value>: a string replaces, `null` deletes, "
        "structured fields take JSON. `rc64 set comment <id> <ins> <text>` keys a comment by "
        "instruction (`block` the same for a comment above it); `rc64 set confirm <id>` "
        "restamps a reviewed record. Ids: r: routines, "
        "c:/d:/u: objects, v: cells, l: code labels inside a routine (and `smc__` operands). "
        "`--check` runs every validator and writes nothing.",
    )
    p.add_argument("field")
    p.add_argument("id", help="object, routine or variable id (r:$6100, d:$2000, v:$00FB)")
    p.add_argument("value", nargs="*")
    p.add_argument("-w", "--workspace")
    p.add_argument(
        "--check", action="store_true", help="validate only: print ok or the refusal, write nothing"
    )
    p.set_defaults(func=cmd_set)

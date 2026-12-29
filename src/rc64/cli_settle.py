"""`rc64 ai routines settle | requeue`: what is left to ask until the
fixpoint, and re-queueing a routine by hand. Nothing here calls a model."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from rc64.store.workspace import WorkspaceError

REQUEUE = "routine-requeue"
REVIEW = "routine-review"


def _ids(text: str | None) -> set[str] | None:
    if not text:
        return None
    from rc64.ai.routine_checks import rid_of  # noqa: PLC0415

    return {rid_of(x) for x in text.replace(",", " ").split()}


def cmd_settle(args: argparse.Namespace) -> int:
    from rc64.ai import plan, settle  # noqa: PLC0415
    from rc64.semantics import rewritten  # noqa: PLC0415
    from rc64.store.workspace import Workspace  # noqa: PLC0415

    try:
        ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
        cfg = plan.load_tiers(Path(args.tiers) if args.tiers else None)
        allow = set(args.allow_models.replace(",", " ").split()) if args.allow_models else None
        st = settle.status(ws, rewritten.load(ws), cfg, allow, _ids(args.only))
    except (WorkspaceError, KeyError) as exc:
        print(f"rc64 ai routines settle: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(st, indent=1, ensure_ascii=False))
    else:
        print("\n".join(settle.text(st)))
    return 0


def cmd_requeue(args: argparse.Namespace) -> int:
    """Re-queue a routine with an answer, saying why (it shows in its next packet); stored as a
    record whose action re-files it, so a replay rebuilds the re-queue in store order."""
    from rc64.ai import answers, routine_checks, routine_queue  # noqa: PLC0415
    from rc64.store.workspace import Workspace  # noqa: PLC0415

    try:
        ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
        rid = routine_checks.rid_of(args.routine)
        sem = ws.semantics()
        if routine_queue.version_of(sem, rid) == 0:
            raise KeyError(f"{rid} has no draft yet: it is asked anyway")
        row = routine_queue.file_requeue(ws.root, sem, rid, args.why)
        if answers.mode() != "replay":
            body = json.dumps({"subject": rid, "why": args.why}, sort_keys=True)
            act = ["ai", "routines", "requeue", rid, "--why", args.why]
            store = answers.Store(answers.store_path(ws.root, args.store))
            store.put(answers.make(REQUEUE, rid, body, row,
                                   prompt_version=routine_checks.CHECKS_VERSION,
                                   actions=[act]), body)  # fmt: skip
    except (WorkspaceError, KeyError, answers.AnswerError) as exc:
        print(f"rc64 ai routines requeue: {exc}", file=sys.stderr)
        return 2
    print(f"{rid} re-queued at version {row['version']}: {args.why}")
    return 0


def cmd_review(args: argparse.Namespace) -> int:
    """Derive the review items (and partial answers) from the store, the check log and the
    architect queue, write them and `docs/REVIEW.md`; or resolve one item."""
    from rc64.ai import answers, review  # noqa: PLC0415
    from rc64.ai.routine_checks import rid_of  # noqa: PLC0415
    from rc64.store.workspace import Workspace  # noqa: PLC0415

    try:
        ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
        rids = [rid_of(x) for x in args.routines]
        if args.resolve:
            if len(rids) != 1 or not args.why:
                raise KeyError("--resolve takes one routine and --why")
            it = review.resolve(ws, rids[0], args.resolve, args.why)
            review.docs(ws, ws.semantics())
            _store(ws, args, rids[0], ["--resolve", args.resolve, "--why", args.why])
            print(f"{rids[0]}: resolved {it['kind']} {it['text']!r}: {args.why}")
            return 0
        got = review.run(ws, answers.store_path(ws.root, args.store), rids or None)
        if any(d.get("version") for d in got):
            # partial drafts move their callers' packets: stored, so a replay writes them at the
            # point the live run did (not only in its closing backfill)
            _store(ws, args, "_program", list(args.routines))
    except (WorkspaceError, KeyError, answers.AnswerError) as exc:
        print(f"rc64 ai routines review: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(got, indent=1, ensure_ascii=False))
        return 0
    ask = []
    for d in got:
        if not d["items"] and not d.get("attempt"):
            continue
        what = f"partial version {d['version']}" if d.get("version") else "no write"
        print(f"{d['routine']}: {d['items']} review item(s); {what}; {d['decision']}")
        if d.get("needs_second"):
            ask.append(f"{d['routine']} --at-tier {d['attempt']['tier']}")
    for a in ask:
        print(f"ask: rc64 ai routines second {a}   (then review again)")
    print(f"docs/REVIEW.md written ({sum(d['items'] for d in got)} open items)")
    return 0


def _store(ws: Any, args: argparse.Namespace, subject: str, rest: list[str]) -> None:
    """A live review that wrote something, as a store record whose action runs it again."""
    from rc64.ai import answers  # noqa: PLC0415
    from rc64.ai.routine_checks import CHECKS_VERSION  # noqa: PLC0415

    if answers.mode() == "replay":
        return
    act = ["ai", "routines", "review", *([] if subject == "_program" else [subject]), *rest]
    body = json.dumps({"subject": subject, "action": act, "at": answers.now()}, sort_keys=True)
    store = answers.Store(answers.store_path(ws.root, args.store))
    store.put(answers.make(REVIEW, subject, body, {"action": act}, prompt_version=CHECKS_VERSION,
                           actions=[act]), body)  # fmt: skip


def add(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    p = sub.add_parser("review", help="review items and partial answers, from the store")
    p.add_argument("routines", nargs="*", help="r:$XXXX ... (default: every routine answered)")
    p.add_argument("--workspace", "-w")
    p.add_argument("--store", help="answer store (default .rc64/ai/answers.jsonl)")
    p.add_argument("--resolve", metavar="ID", help="resolve one item (its id) on one routine")
    p.add_argument("--why", help="the resolution")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_review)
    p = sub.add_parser("settle", help="what is left to ask until the fixpoint (no round count)")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--only", metavar="IDS", help="a subset (comma or space separated ids)")
    p.add_argument("--allow-models", metavar="KEYS", help="model keys of the tier file to ask")
    p.add_argument("--tiers", metavar="FILE", help="another tier file")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_settle)
    p = sub.add_parser("requeue", help="re-queue a routine with an answer, saying why")
    p.add_argument("routine", help="r:$XXXX or an address")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--why", required=True, help="why it is asked again (shown in its packet)")
    p.add_argument("--store", help="answer store (default .rc64/ai/answers.jsonl)")
    p.set_defaults(func=cmd_requeue)

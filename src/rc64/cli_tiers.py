"""`rc64 ai plan` and `rc64 ai outcome`: tiers per task and the escalation ladder.

Nothing here calls a model. A skill reads `rc64 ai plan --json` (or `--subject S --json` for the
next attempt of one task), runs its subagent with the model and effort given, then records what
came back with `rc64 ai outcome`, which moves the task on the ladder and logs the call.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from rc64.store.workspace import Workspace, WorkspaceError


def _ws(arg: str | None) -> Workspace:
    return Workspace.find(Path(arg) if arg else Path.cwd())


KINDS = ("overview", "research", "brief", "routine", "cell", "data", "island", "sound")


def _plan(args: argparse.Namespace, ws: Workspace) -> tuple[Any, list[dict[str, Any]]]:
    from rc64.ai import plan  # noqa: PLC0415

    cfg = plan.load_tiers(Path(args.tiers) if args.tiers else None)
    kinds = [args.kind] if getattr(args, "kind", None) else None
    rows = plan.build(ws, cfg, kinds)
    if args.subject:
        rows = [r for r in rows if r["subject"] == args.subject]
    return cfg, rows


def cmd_plan(args: argparse.Namespace) -> int:
    from rc64.ai import plan, tiers  # noqa: PLC0415

    try:
        ws = _ws(args.workspace)
        _, rows = _plan(args, ws)
    except (tiers.TierError, WorkspaceError) as exc:
        print(f"rc64 ai plan: {exc}", file=sys.stderr)
        return 2
    if args.subject and not rows:
        print(f"rc64 ai plan: no task {args.subject}", file=sys.stderr)
        return 1
    if args.json:
        out: Any = rows[0] if args.subject else {
            "tasks": [] if args.summary else rows,
            "distribution": plan.distribution(rows),
        }  # fmt: skip
        print(json.dumps(out, indent=1))
    else:
        print("\n".join(plan.lines(rows, args.summary)))
    return 0


def cmd_outcome(args: argparse.Namespace) -> int:
    from rc64.ai import answers, calls, tiers, transcripts  # noqa: PLC0415

    if not args.subject:
        print("rc64 ai outcome: --subject is required", file=sys.stderr)
        return 2
    try:
        ws = _ws(args.workspace)
        cfg, rows = _plan(args, ws)
        if not rows:
            print(f"rc64 ai outcome: no task {args.subject}", file=sys.stderr)
            return 1
        task = rows[0]
        events = tiers.task_events(ws.root, task["kind"], task["subject"], args.key)
        ev, lad = tiers.attempt(
            cfg,
            ws.root,
            task,
            events,
            args.outcome,
            evidence=args.evidence,
            run=args.run,
            key=args.key,
        )
        tokens = json.loads(args.tokens) if args.tokens else None
        if tokens is None and args.agent and args.source == "live":
            tokens = transcripts.usage(transcripts.find_agent(args.agent))["tokens"]
        rec = calls.entry(
            args.task or task["agent"],
            task["subject"],
            run=args.run,
            key=args.key,
            tier=ev["tier"],
            model=ev["model"],
            effort=ev["effort"],
            tokens=tokens,
            outcome=args.outcome,
            source=args.source,
            agent=args.agent,
        )
        calls.append(calls.log_path(ws.root), rec)
    except (tiers.TierError, answers.AnswerError, transcripts.TranscriptError) as exc:
        print(f"rc64 ai outcome: refused: {exc}", file=sys.stderr)
        return 1
    except (WorkspaceError, json.JSONDecodeError) as exc:
        print(f"rc64 ai outcome: {exc}", file=sys.stderr)
        return 2
    head = f"{task['subject']}: {args.outcome} at {ev['tier']} ({ev['model']} {ev['effort']})"
    if lad.state == "done":
        print(f"{head}; done")
    elif lad.state == "given_up":
        print(f"{head}; given up -> {tiers.unknowns_path(ws.root)}")
    else:
        t = cfg.by_name[lad.tier]
        left = t.attempts - lad.failures
        print(f"{head}; next {t.name} ({t.model_id} {t.effort}, agent model {t.agent_model}), "
              f"{left} attempt{'s' if left != 1 else ''} left there")  # fmt: skip
    return 0


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("workspace", nargs="?")
    p.add_argument(
        "--tiers", metavar="FILE", help="another tier file (default src/rc64/ai/tiers.json)"
    )
    p.add_argument("--subject", help="one task, e.g. r:$0810, cell:$00FB, d:$2000")


def add(s: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    p = s.add_parser(
        "plan", help="every AI task scored from facts: tier, model, effort and why (no calls)"
    )
    _common(p)
    p.add_argument("--kind", choices=KINDS)
    p.add_argument("--json", action="store_true", help="for skills; with --subject one task")
    p.add_argument("--summary", action="store_true", help="only the tasks per kind and tier")
    p.set_defaults(func=cmd_plan)
    p = s.add_parser(
        "outcome",
        help="record one attempt's result: escalate, finish or give up, and log the call",
    )
    _common(p)
    p.add_argument(
        "--outcome", required=True, choices=("accepted", "refused", "disagree", "unknown", "error")
    )
    p.add_argument("--kind", choices=KINDS, help="the task's kind (`program` is two tasks)")
    p.add_argument("--evidence", help="why it failed: the verifier's refusal, the two names")
    p.add_argument("--task", help="the agent task logged (default the kind's agent)")
    p.add_argument("--run")
    p.add_argument("--key", help="the answer key of the packet")
    p.add_argument("--tokens", help="JSON token counts (default: from --agent's transcript)")
    p.add_argument("--source", default="live", choices=("live", "cache", "replay"))
    p.add_argument("--agent", help="the subagent id")
    p.set_defaults(func=cmd_outcome)

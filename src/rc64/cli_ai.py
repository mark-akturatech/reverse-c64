"""`rc64 ai`: recorded answers, the answer cache and the cost report (ai-answers, ai-cost specs);
`plan` and `outcome` (tiers per task and escalation) live in `rc64.cli_tiers`.

Nothing here calls a model. A skill hashes what it will send (`key`), asks the cache (`lookup`:
exit 0 hit, 10 miss, 11 a miss under replay), records what came back (`record`) and logs the call
(`log`); `cost` reports a run and `tokens` reads a subagent's usage from its transcript.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from rc64.store.workspace import Workspace, WorkspaceError

MISS = 10
REPLAY_MISS = 11


def _root(arg: str | None, needed: bool) -> Path | None:
    try:
        return Workspace.find(Path(arg) if arg else Path.cwd()).root
    except WorkspaceError:
        if needed:
            raise
        return None


def _packet(args: argparse.Namespace) -> str | None:
    if not getattr(args, "packet", None):
        return None
    if args.packet == "-":
        return sys.stdin.read()
    return Path(args.packet).read_text(encoding="utf-8")


def _store(args: argparse.Namespace) -> Any:
    from rc64.ai import answers  # noqa: PLC0415

    given = args.store
    root = _root(args.workspace, needed=not given and not _env("RC64_AI_ANSWERS"))
    return answers.Store(answers.store_path(root, given))


def _env(name: str) -> str | None:
    import os  # noqa: PLC0415

    return os.environ.get(name)


def cmd_key(args: argparse.Namespace) -> int:
    from rc64.ai import answers  # noqa: PLC0415

    packet = _packet(args)
    if packet is None:
        print("rc64 ai key: --packet FILE is required", file=sys.stderr)
        return 2
    print(answers.key(args.task, packet, args.prompt_version))
    return 0


def cmd_lookup(args: argparse.Namespace) -> int:
    from rc64.ai import answers  # noqa: PLC0415

    try:
        store = _store(args)
        mode = answers.mode()
        if args.batch:
            items = [
                json.loads(ln)
                for ln in Path(args.batch).read_text(encoding="utf-8").splitlines()
                if ln.strip()
            ]
            rows = answers.batch(store, items)
            for r in rows:
                print(f"{r['key']}  {r['status']:3}  {r['task']}  {r['subject'] or '-'}")
            ask = sum(1 for r in rows if r["status"] == "ask")
            print(f"{len(rows)} packets: {len(rows) - ask} hit, {ask} to ask (mode {mode})")
            if ask and mode == "replay":
                print("rc64 ai lookup: replay mode: packets above have no answer", file=sys.stderr)
                return REPLAY_MISS
            return 0
        packet = _packet(args)
        if args.key:
            k = args.key
        elif args.task and packet is not None:
            k = answers.key(args.task, packet, args.prompt_version)
        else:
            print("rc64 ai lookup: give --key, or --task and --packet", file=sys.stderr)
            return 2
        rec = answers.lookup(store, k)
    except (answers.AnswerError, WorkspaceError, OSError, json.JSONDecodeError) as exc:
        print(f"rc64 ai lookup: {exc}", file=sys.stderr)
        return 2
    if rec is not None:
        print(json.dumps(rec, indent=1, ensure_ascii=False))
        return 0
    if mode == "replay":
        print(
            f"rc64 ai lookup: replay mode and no recorded answer for {args.subject or '-'} "
            f"({k}); a replay never calls a model",
            file=sys.stderr,
        )
        return REPLAY_MISS
    print(f"miss {k}")
    return MISS


def cmd_record(args: argparse.Namespace) -> int:
    from rc64.ai import answers  # noqa: PLC0415

    try:
        store = _store(args)
        packet = _packet(args)
        if args.record:
            text = sys.stdin.read() if args.record == "-" else Path(args.record).read_text()
            rec = json.loads(text)
            if isinstance(rec, dict):
                rec.setdefault("recorded", answers.now())
        else:
            if packet is None or not args.task or not args.subject or args.answer is None:
                print(
                    "rc64 ai record: give --record FILE, or --task, --subject, --packet and "
                    "--answer",
                    file=sys.stderr,
                )
                return 2
            rec = answers.make(
                args.task,
                args.subject,
                packet,
                json.loads(args.answer),
                prompt_version=args.prompt_version,
                actions=json.loads(args.actions) if args.actions else [],
                model=args.model,
                tier=args.tier,
                effort=args.effort,
                tokens=json.loads(args.tokens) if args.tokens else None,
                outcome=args.outcome,
                source=args.source,
            )
        store.put(rec, packet)
    except (answers.AnswerError, WorkspaceError, OSError, json.JSONDecodeError) as exc:
        print(f"rc64 ai record: refused: {exc}", file=sys.stderr)
        return 1
    print(f"recorded {rec['key']} ({rec['task']} {rec['subject']}) -> {store.path}")
    return 0


def cmd_answers(args: argparse.Namespace) -> int:
    from rc64.ai import answers  # noqa: PLC0415

    try:
        store = _store(args)
        recs = store.records()
    except (answers.AnswerError, WorkspaceError) as exc:
        print(f"rc64 ai answers: {exc}", file=sys.stderr)
        return 2
    latest = {r["key"]: r for r in recs}
    for r in latest.values():
        print(f"{r['key'][:19]}  {r['task']}  {r['subject']}  {r['outcome']}  {r['source']}")
    print(f"{len(latest)} answers ({len(recs)} records) in {store.path}")
    return 0


def _tokens(args: argparse.Namespace) -> dict[str, Any]:
    from rc64.ai import transcripts  # noqa: PLC0415

    if args.result:
        return transcripts.result_usage(Path(args.result))
    if args.transcript:
        return transcripts.usage(Path(args.transcript))
    return transcripts.usage(transcripts.find_agent(args.agent))


def cmd_tokens(args: argparse.Namespace) -> int:
    from rc64.ai import transcripts  # noqa: PLC0415

    if not (args.agent or args.transcript or args.result):
        print(
            "rc64 ai tokens: give --agent ID, --transcript FILE or --result FILE", file=sys.stderr
        )
        return 2
    try:
        print(json.dumps(_tokens(args), indent=1))
    except transcripts.TranscriptError as exc:
        print(f"rc64 ai tokens: {exc}", file=sys.stderr)
        return 2
    return 0


def cmd_log(args: argparse.Namespace) -> int:
    from rc64.ai import answers, calls, transcripts  # noqa: PLC0415

    try:
        path = calls.log_path(_root(args.workspace, needed=not args.log), args.log)
        tokens = json.loads(args.tokens) if args.tokens else None
        if tokens is None and args.agent and args.source == "live":
            tokens = transcripts.usage(transcripts.find_agent(args.agent))["tokens"]
        rec = calls.entry(
            args.task,
            args.subject,
            run=args.run,
            key=args.key,
            tier=args.tier,
            model=args.model,
            effort=args.effort,
            tokens=tokens,
            outcome=args.outcome,
            source=args.source,
            agent=args.agent,
        )
        calls.append(path, rec)
    except (answers.AnswerError, transcripts.TranscriptError, WorkspaceError) as exc:
        print(f"rc64 ai log: {exc}", file=sys.stderr)
        return 2
    print(f"logged {rec['source']} {rec['task']} {rec['subject']} ({rec['run']}) -> {path}")
    return 0


def cmd_cost(args: argparse.Namespace) -> int:
    from rc64.ai import calls  # noqa: PLC0415

    try:
        path = calls.log_path(_root(args.workspace, needed=not args.log), args.log)
    except WorkspaceError as exc:
        print(f"rc64 ai cost: {exc}", file=sys.stderr)
        return 2
    runs = calls.report(calls.read(path), args.run)
    print(json.dumps(runs, indent=1) if args.json else "\n".join(calls.lines(runs)))
    return 0


def _common(p: argparse.ArgumentParser, store: bool = True) -> None:
    p.add_argument("-w", "--workspace")
    if store:
        p.add_argument("--store", help="answer store (default .rc64/ai/answers.jsonl)")


def _packet_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--task", help="the agent's task, e.g. routine-analyst")
    p.add_argument("--packet", metavar="FILE", help="the exact input the agent saw (- = stdin)")
    p.add_argument("--prompt-version", default="", help="the skill's prompt version")
    p.add_argument("--subject", help="what the answer is about, e.g. r:$0810")


def add(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    ai = sub.add_parser(
        "ai",
        help="recorded model answers, the answer cache and the cost report (no model calls)",
        description="RC64_AI_MODE=live|replay|refresh sets how lookups treat a miss; "
        "RC64_AI_ANSWERS a store outside the workspace; RC64_AI_RUN the run id of logged calls.",
    )
    s = ai.add_subparsers(dest="ai_command", metavar="command")
    p = s.add_parser("key", help="the answer key of a packet")
    _packet_args(p)
    p.set_defaults(func=cmd_key)
    p = s.add_parser("lookup", help="the recorded answer for a packet (exit 10 miss, 11 replay)")
    _common(p)
    _packet_args(p)
    p.add_argument("--key")
    p.add_argument("--batch", metavar="FILE", help="JSON lines of task/subject/packet: hit or ask")
    p.set_defaults(func=cmd_lookup)
    p = s.add_parser("record", help="append an answer record to the store")
    _common(p)
    _packet_args(p)
    p.add_argument("--record", metavar="FILE", help="a whole record as JSON (- = stdin)")
    p.add_argument("--answer", help="the answer as JSON")
    p.add_argument("--actions", help="JSON list of rc64 argument lists the answer implies")
    p.add_argument("--model")
    p.add_argument("--tier")
    p.add_argument("--effort")
    p.add_argument("--tokens", help='JSON {"input":..,"output":..,"cache_read":..}')
    p.add_argument("--outcome", default="accepted")
    p.add_argument("--source", default="live", choices=("live", "synthetic"))
    p.set_defaults(func=cmd_record)
    p = s.add_parser("answers", help="list the answers in the store")
    _common(p)
    p.set_defaults(func=cmd_answers)
    p = s.add_parser("tokens", help="token usage of a subagent or a `claude -p` result")
    p.add_argument("--agent", help="subagent id (agent-<id>.jsonl under ~/.claude/projects)")
    p.add_argument("--transcript", metavar="FILE")
    p.add_argument("--result", metavar="FILE", help="a `claude -p --output-format json` result")
    p.set_defaults(func=cmd_tokens)
    p = s.add_parser("log", help="log one model call (or a cache hit or replay)")
    _common(p, store=False)
    p.add_argument("--log", metavar="FILE", help="call log (default .rc64/ai/calls.jsonl)")
    p.add_argument("--task", required=True)
    p.add_argument("--subject", required=True)
    p.add_argument("--run")
    p.add_argument("--key")
    p.add_argument("--tier")
    p.add_argument("--model")
    p.add_argument("--effort")
    p.add_argument("--tokens", help="JSON token counts (default: from --agent's transcript)")
    p.add_argument("--outcome", default="accepted")
    p.add_argument("--source", default="live", choices=("live", "cache", "replay"))
    p.add_argument("--agent", help="the subagent id")
    p.set_defaults(func=cmd_log)
    p = s.add_parser("cost", help="calls, tokens and outcomes per run")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--log", metavar="FILE")
    p.add_argument("--run")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_cost)
    from rc64 import cli_brief, cli_overview, cli_research, cli_routines, cli_tiers  # noqa: PLC0415

    cli_tiers.add(s)
    cli_overview.add(s)
    from rc64 import cli_start_ai  # noqa: PLC0415

    cli_start_ai.add(s)
    cli_research.add(s)
    cli_brief.add(s)
    cli_routines.add(s)
    from rc64 import cli_batch, cli_data, cli_pokes, cli_variables  # noqa: PLC0415

    cli_variables.add(s)
    cli_data.add(s)
    cli_pokes.add(s)
    from rc64 import cli_architect  # noqa: PLC0415

    cli_architect.add(s)
    from rc64 import cli_docs_ai  # noqa: PLC0415

    cli_docs_ai.add(s)
    from rc64 import cli_sound  # noqa: PLC0415

    cli_sound.add(s)
    from rc64 import cli_bugs_ai  # noqa: PLC0415

    cli_bugs_ai.add(s)
    from rc64 import cli_deep, cli_look, cli_questions, cli_rewrite  # noqa: PLC0415

    cli_rewrite.add(s)
    cli_look.add(s)
    cli_questions.add(s)
    cli_deep.add(s)

    from rc64 import cli_publish_ai, cli_values  # noqa: PLC0415

    cli_publish_ai.add(s)
    cli_values.add(s)
    cli_batch.add(s)
    from rc64 import cli_triage  # noqa: PLC0415

    cli_triage.add_reask(s)
    from rc64 import cli_library  # noqa: PLC0415

    cli_library.add(s)

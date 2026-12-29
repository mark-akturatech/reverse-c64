"""`rc64 ai architect`: the architect's deterministic side.

`queue` lists the reconciliation set (routines and groups whose packets moved, the architect
queue); `packet` builds the whole-program packet and says whether the answer store holds an
answer for it (a moved answer is triaged); `check` runs the free checks; `record` stores one
model attempt under the packet's key and moves the ladder (logging the call); `write` writes
`_program.architecture`, each routine's module, the renames, `TERMINOLOGY.md` and
`docs/ARCHITECTURE.md` from an answer file or from the store (a cache hit or a replay); `show`
prints the architecture. No model calls.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from rc64.store.workspace import Workspace, WorkspaceError

REFUSED = 1
MISS = 10
REPLAY_MISS = 11


def _ws(arg: str | None) -> Workspace:
    return Workspace.find(Path(arg) if arg else Path.cwd())


def _context(args: argparse.Namespace) -> dict[str, Any]:
    from rc64.ai import answers, architect_packet, plan  # noqa: PLC0415
    from rc64.semantics import rewritten  # noqa: PLC0415

    ws = _ws(args.workspace)
    facts = rewritten.load(ws)
    text = architect_packet.build(ws, facts)
    key = answers.key(architect_packet.TASK, text, architect_packet.PROMPT_VERSION)
    store = answers.Store(answers.store_path(ws.root, getattr(args, "store", None)))
    cfg = plan.load_tiers(Path(args.tiers) if getattr(args, "tiers", None) else None)
    rows = plan.build(ws, cfg, ["architect"], facts, {(architect_packet.TASK, "program"): key})
    if not rows:
        raise WorkspaceError("no architect task: write the overview first (/re-overview)")
    return {"ws": ws, "facts": facts, "packet": text, "key": key, "store": store, "cfg": cfg,
            "task": rows[0]}  # fmt: skip


def _read(path: str) -> tuple[Any, str | None]:
    text = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    try:
        return json.loads(text), None
    except json.JSONDecodeError as exc:
        return text, f"not JSON: {exc.msg} at line {exc.lineno}"


def _findings(ws: Workspace, facts: Any, answer: Any, err: str | None) -> list[Any]:
    from rc64.ai import architect, words  # noqa: PLC0415
    from rc64.ai.overview import Finding  # noqa: PLC0415

    if err:
        return [Finding("schema", "answer", err)]
    return [*architect.check(answer, ws, facts), *words.live(answer)]


def cmd_queue(args: argparse.Namespace) -> int:
    from rc64.ai import reconcile  # noqa: PLC0415
    from rc64.semantics import rewritten  # noqa: PLC0415

    try:
        ws = _ws(args.workspace)
        rs = reconcile.gather(ws, rewritten.load(ws))
    except (WorkspaceError, KeyError) as exc:
        print(f"rc64 ai architect queue: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(rs, indent=1))
    else:
        print("\n".join(reconcile.lines(rs)))
    return 0


def cmd_packet(args: argparse.Namespace) -> int:
    from rc64.ai import answers, architect_packet, packet_files  # noqa: PLC0415

    try:
        c = _context(args)
        mode = answers.mode()
        hit = answers.settled(c["store"], c["key"], c["task"]["attempts_left"]) is not None
        tri = None
        if not hit:  # a moved answer: carried, questioned or re-asked (architect D8)
            from rc64.cli_program_triage import moved  # noqa: PLC0415

            got, tri = moved("architect", c)
            hit = got is not None
    except (WorkspaceError, answers.AnswerError) as exc:
        print(f"rc64 ai architect packet: {exc}", file=sys.stderr)
        return 2
    out = Path(args.out) if args.out else c["ws"].dir / "ai" / "architect" / "packet.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    from rc64.semantics.shown import packet_text  # noqa: PLC0415

    shown = packet_text(lambda: architect_packet.build(c["ws"], c["facts"]))
    parts = packet_files.write_parts(out, shown)
    t = c["task"]
    info = {
        "packet": str(out), "packet_parts": [str(p) for p in parts],
        "answer_file": str(out.with_name("answer.json")), "chars": len(shown), "key": c["key"],
        "prompt_version": architect_packet.PROMPT_VERSION,
        "answer": "hit" if hit else "ask", "mode": mode, "triage": tri,
        **{k: t[k] for k in ("tier", "model", "agent_model", "effort", "agent", "attempts_left",
                             "state")},
    }  # fmt: skip
    if args.json:
        print(json.dumps(info, indent=1))
    else:
        print(f"packet {out} ({info['chars']:,} chars, {len(parts)} part(s))")
        print(f"key {info['key']} ({architect_packet.PROMPT_VERSION}): {info['answer']} "
              f"(mode {mode})")  # fmt: skip
        print(f"task architect program: {t['tier']} ({t['model']}, agent model "
              f"{t['agent_model']}, effort {t['effort']}), {t['attempts_left']} attempt(s) left, "
              f"{t['state']}")  # fmt: skip
    if not hit and mode == "replay":
        print("rc64 ai architect packet: replay mode and no recorded answer", file=sys.stderr)
        return REPLAY_MISS
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    from rc64.facts import Facts  # noqa: PLC0415

    try:
        ws = _ws(args.workspace)
        answer, err = _read(args.answer)
        found = _findings(ws, Facts.load(ws), answer, err)
    except (WorkspaceError, OSError) as exc:
        print(f"rc64 ai architect check: {exc}", file=sys.stderr)
        return 2
    for f in found:
        print(f.text())
    print("ok: every check passes" if not found else f"refused: {len(found)} finding(s)")
    return REFUSED if found else 0


def cmd_record(args: argparse.Namespace) -> int:
    from rc64.ai import answers, architect, calls, packet_archive, tiers, transcripts  # noqa: PLC0415

    try:
        c = _context(args)
        answer, err = _read(args.answer)
        found = _findings(c["ws"], c["facts"], answer, err)
        outcome = args.outcome or ("refused" if found else "accepted")
        tokens = json.loads(args.tokens) if args.tokens else None
        if tokens is None and args.agent:
            tokens = transcripts.usage(transcripts.find_agent(args.agent))["tokens"]
        task = c["task"]
        events = tiers.task_events(c["ws"].root, task["kind"], task["subject"], c["key"])
        lad = tiers.fold(c["cfg"], task["base_tier"], events)
        tier = c["cfg"].by_name[lad.tier]
        rec = answers.make(
            architect.TASK, architect.SUBJECT, c["packet"], answer,
            prompt_version=architect.PROMPT_VERSION,
            actions=[["ai", "architect", "write"]] if outcome == "accepted" else [],
            model=tier.model_id, tier=tier.name, effort=tier.effort, tokens=tokens,
            outcome=outcome,
        )  # fmt: skip
        evidence = "; ".join(f.text() for f in found[:6]) or None
        ev, lad = tiers.attempt(c["cfg"], c["ws"].root, task, events, outcome,
                                evidence=evidence, run=args.run, key=c["key"])  # fmt: skip
        c["store"].put(rec, c["packet"])
        packet_archive.save(c["ws"].root, c["key"], c["packet"])
        calls.append(calls.log_path(c["ws"].root),
                     calls.entry(architect.TASK, architect.SUBJECT, run=args.run, key=c["key"],
                                 tier=ev["tier"], model=ev["model"], effort=ev["effort"],
                                 tokens=tokens, outcome=outcome, source="live",
                                 agent=args.agent))  # fmt: skip
    except (tiers.TierError, answers.AnswerError, transcripts.TranscriptError) as exc:
        print(f"rc64 ai architect record: refused: {exc}", file=sys.stderr)
        return REFUSED
    except (WorkspaceError, OSError, json.JSONDecodeError) as exc:
        print(f"rc64 ai architect record: {exc}", file=sys.stderr)
        return 2
    for f in found:
        print(f.text())
    print(f"recorded {outcome} at {ev['tier']} ({ev['model']} {ev['effort']}) under {c['key']}; "
          f"task {lad.state.replace('_', ' ')}")  # fmt: skip
    return 0 if outcome == "accepted" else REFUSED


def cmd_write(args: argparse.Namespace) -> int:  # noqa: PLR0911
    from rc64.ai import answers, architect, calls, packet_archive  # noqa: PLC0415

    try:
        c = _context(args)
        if args.answer:
            answer, err = _read(args.answer)
            if err is not None:
                print(f"rc64 ai architect write: refused: {err}", file=sys.stderr)
                return REFUSED
        else:
            rec = answers.lookup(c["store"], c["key"])
            mode = answers.mode()
            if rec is None:
                print(f"rc64 ai architect write: no recorded answer for the current packet "
                      f"({c['key']}, mode {mode}); a replay never calls a model",
                      file=sys.stderr)  # fmt: skip
                return REPLAY_MISS if mode == "replay" else MISS
            if rec["outcome"] != "accepted":
                print(f"rc64 ai architect write: the stored answer was {rec['outcome']}",
                      file=sys.stderr)  # fmt: skip
                return REFUSED
            answer = rec["answer"]
            calls.append(calls.log_path(c["ws"].root),
                         calls.entry(architect.TASK, architect.SUBJECT, run=args.run,
                                     key=c["key"], tier=rec["tier"], model=rec["model"],
                                     effort=rec["effort"], outcome="accepted",
                                     source="replay" if mode == "replay" else "cache"))  # fmt: skip
        new = architect.write(c["ws"], answer, c["key"], c["facts"],
                              architect.settled_before(c["store"].records(), c["key"]))  # fmt: skip
        packet_archive.save(c["ws"].root, c["key"], c["packet"])
    except architect.ArchitectError as exc:
        for f in exc.findings:
            print(f.text())
        print(f"rc64 ai architect write: refused: {exc}", file=sys.stderr)
        return REFUSED
    except (WorkspaceError, answers.AnswerError, OSError) as exc:
        print(f"rc64 ai architect write: {exc}", file=sys.stderr)
        return 2
    print(f"wrote _program.architecture version {new['version']} (draft): "
          f"{len(new['modules'])} modules, {len(new['state_machines'])} state machines, "
          f"{len(new['renames'])} renames, {len(new['terms'])} terms; TERMINOLOGY.md, "
          "docs/ARCHITECTURE.md")  # fmt: skip
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    from rc64.ai import architect  # noqa: PLC0415

    try:
        rec = architect.current(_ws(args.workspace).semantics())
    except WorkspaceError as exc:
        print(f"rc64 ai architect show: {exc}", file=sys.stderr)
        return 2
    if rec is None:
        print("no architecture yet: run /re-integrate (rc64 ai architect packet)")
        return 1
    print(architect.dumps(rec) if args.json else "\n".join(architect.show_lines(rec)))
    return 0


def add(s: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    ar = s.add_parser(
        "architect",
        help="the whole-program architect: modules, states, interrupts, terms, reconciliation",
        description="The deterministic side of the architect.",
    )
    sub = ar.add_subparsers(dest="architect_command", metavar="command")

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("workspace", nargs="?")
        p.add_argument("--store", help="answer store (default .rc64/ai/answers.jsonl)")
        p.add_argument("--tiers", metavar="FILE", help="another tier file")

    p = sub.add_parser("queue", help="the reconciliation set: moved routines and groups, items")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_queue)
    p = sub.add_parser("packet", help="write the architect's packet; key, hit or ask, tier")
    common(p)
    p.add_argument("--out", metavar="FILE", help="default .rc64/ai/architect/packet.txt")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_packet)
    p = sub.add_parser("check", help="the free checks on an answer (exit 1 refused)")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--answer", required=True, metavar="FILE")
    p.set_defaults(func=cmd_check)
    p = sub.add_parser("record", help="store one attempt's answer and move the ladder")
    common(p)
    p.add_argument("--answer", required=True, metavar="FILE")
    p.add_argument("--agent", help="the subagent id (tokens from its transcript)")
    p.add_argument("--tokens", help='JSON {"input":..,"output":..,"cache_read":..}')
    p.add_argument("--outcome", choices=("error", "unknown"))
    p.add_argument("--run")
    p.set_defaults(func=cmd_record)
    p = sub.add_parser("write", help="write the architecture from an answer, or from the store")
    common(p)
    p.add_argument("--answer", metavar="FILE")
    p.add_argument("--run")
    p.set_defaults(func=cmd_write)
    from rc64 import cli_program_triage  # noqa: PLC0415

    cli_program_triage.add(sub, "architect")
    p = sub.add_parser("show", help="the current architecture")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_show)

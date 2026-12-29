"""`rc64 ai routines labels`: names for a routine's branch targets that its accepted answer left
with a tool's name (run-hardening 5a.2). Nothing here calls a model.

Without a file it writes the sealed question and prints its key, `hit` or `ask`, and the model and
effort for a `routine-namer`. `--answer FILE` checks the agent's answer, stores it under the key
and writes the names; `--write` writes the stored answer (a cache hit or a replay); `--list` says
which routines still have targets to name.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from rc64.store.workspace import Workspace, WorkspaceError

REFUSED = 1
REPLAY_MISS = 11


def open_routines(facts: Any) -> list[tuple[str, int]]:
    """(routine, targets left) for every answered routine with a tool-named branch target."""
    from rc64.ai import code_labels, routine_queue  # noqa: PLC0415

    out = []
    for rid in routine_queue.order(facts):
        if routine_queue.version_of(facts.semantics, rid):
            n = len(code_labels.unnamed(facts, rid))
            if n:
                out.append((rid, n))
    return out


def _stored(store: Any, key: str, rid: str) -> dict[str, Any] | None:
    """The record for `key`; a bench replay names its record (`RC64_AI_RECORD`), as the routine
    answers' `--as-recorded` does."""
    from rc64.ai import answers, code_labels  # noqa: PLC0415

    at = os.environ.get("RC64_AI_RECORD", "")
    if answers.mode() == "replay" and at.isdigit():
        recs = store.records()
        rec = recs[int(at)] if int(at) < len(recs) else {}
        if rec.get("task") == code_labels.TASK and rec.get("subject") == rid:
            return dict(rec)
    got = answers.lookup(store, key)
    return None if got is None else dict(got)


def cmd_list(args: argparse.Namespace) -> int:
    from rc64.facts import Facts  # noqa: PLC0415

    ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
    rows = open_routines(Facts.load(ws))
    if args.json:
        print(json.dumps([{"routine": r, "targets": n} for r, n in rows], indent=1))
        return 0
    for r, n in rows:
        print(f"{r}  {n} branch target(s) to name")
    print(f"{len(rows)} answered routine(s), {sum(n for _r, n in rows)} branch target(s) to name")
    return 0


def cmd_labels(args: argparse.Namespace) -> int:  # noqa: PLR0911
    from rc64.ai import answers, calls, code_labels, packet_archive, packet_files, plan  # noqa: PLC0415  # noqa: PLC0415
    from rc64.ai.overview import Finding  # noqa: PLC0415
    from rc64.ai.routine_checks import rid_of  # noqa: PLC0415
    from rc64.cli_routines import _read, _tokens  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415
    from rc64.semantics.naming import Refused  # noqa: PLC0415

    say = "rc64 ai routines labels"
    try:
        if args.list or not args.routine:
            args.workspace = args.workspace or (args.routine if args.list else None)
            return cmd_list(args)
        ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
        facts, rid = Facts.load(ws), rid_of(args.routine)
        store = answers.Store(answers.store_path(ws.root, args.store))
        cfg = plan.load_tiers(Path(args.tiers) if args.tiers else None)
        tier, mode = cfg.check_tier("labels", "trivial"), answers.mode()
        q = code_labels.question(facts, rid)
        key = answers.key(code_labels.TASK, q[1], code_labels.VERSION) if q else ""
        rec = _stored(store, key, rid)
        if q is None and rec is None:
            print(f"{rid}: every branch target has a name")
            return 0
        if args.answer:
            packet_files.same_question(args.answer, key)
    except (WorkspaceError, answers.AnswerError, KeyError) as exc:
        print(f"{say}: {exc}", file=sys.stderr)
        return 2
    info: dict[str, Any] = {"routine": rid, "key": key, "answer": "hit" if rec else "ask",
            "mode": mode, "tier": tier.name, "model": tier.model_id,
            "agent_model": tier.agent_model, "effort": tier.effort,
            "agent": "routine-namer"}  # fmt: skip
    if not args.answer and not args.write:
        assert q is not None
        d = packet_files.sealed_dir(key, {"workspace": str(ws.root), "routine": rid,
                                          "check": "labels", "key": key})  # fmt: skip
        parts = packet_files.write_parts(d / "labels-packet.txt", q[0])
        afile = d / "labels.json"
        pending = None if rec else packet_files.pending_answer(
            afile, key, packet_files.names_routine(rid))  # fmt: skip
        if rec is None and pending is None and mode != "replay":
            packet_files.mark_pending(afile, key, answers.now())
        info |= {"packet": str(parts[0]), "packet_parts": [str(x) for x in parts],
                 "pending_answer": str(pending) if pending else None, "answer_file": str(afile),
                 "targets": code_labels.unnamed(facts, rid)}  # fmt: skip
        text = (f"labels packet {parts[0]}\nkey {key}: {info['answer']} (mode {mode}); "
                f"{tier.name} (agent model {tier.agent_model}, effort {tier.effort}), agent "
                "routine-namer")  # fmt: skip
        print(json.dumps(info, indent=1) if args.json else text)
        return REPLAY_MISS if rec is None and mode == "replay" else 0
    tokens, live = None, bool(args.answer)
    if live:
        answer, err = _read(args.answer)
        tokens = _tokens(args.tokens, args.agent)
    elif rec is None:
        print(f"{say}: no recorded answer for {key} (mode {mode})", file=sys.stderr)
        return REPLAY_MISS if mode == "replay" else 10
    else:
        answer, err, key = rec["answer"], None, str(rec["key"])
    found = ([Finding("schema", "answer", err)] if err
             else code_labels.check(answer, facts, ws, rid) if live else [])  # fmt: skip
    outcome = "refused" if found else "accepted"
    if live and q is not None:
        store.put(answers.make(
            code_labels.TASK, rid, q[1], answer, prompt_version=code_labels.VERSION,
            actions=[] if found else [["ai", "routines", "labels", rid, "--write"]],
            model=tier.model_id, tier=tier.name, effort=tier.effort, tokens=tokens,
            outcome=outcome), q[1])  # fmt: skip
        packet_archive.save(ws.root, key, q[1])
    calls.append(calls.log_path(ws.root), calls.entry(
        code_labels.TASK, rid, run=args.run, key=key, tier=tier.name, model=tier.model_id,
        effort=tier.effort, tokens=tokens, outcome=outcome, agent=args.agent if live else None,
        source="live" if live else "replay" if mode == "replay" else "cache"))  # fmt: skip
    if not found:
        try:
            n = code_labels.write(ws, answer, key, facts, rid)
        except Refused as exc:
            found = [Finding(exc.code, "code_labels", exc.detail)]
    if found:
        for f in found:
            print(f.text())
        print(f"{say}: refused", file=sys.stderr)
        return REFUSED
    print(f"{rid}: {n} branch target(s) named")
    return 0


def add(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    p = sub.add_parser("labels", help="names for branch targets a routine's answer left unnamed")
    p.add_argument("routine", nargs="?", help="r:$XXXX or an address")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--list", action="store_true", help="the routines with targets left")
    p.add_argument("--store", help="answer store (default .rc64/ai/answers.jsonl)")
    p.add_argument("--tiers", metavar="FILE", help="another tier file")
    p.add_argument("--answer", metavar="FILE", help="the agent's answer: check, store, write")
    p.add_argument("--write", action="store_true", help="write the stored answer")
    p.add_argument("--agent", help="the subagent id (tokens from its transcript)")
    p.add_argument("--tokens", help='JSON {"input":..,"output":..,"cache_read":..}')
    p.add_argument("--run")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_labels)

"""`rc64 ai variables`: the variable pass's deterministic side.

`queue` lists the variable groups with their state; `packet` writes one group's packet and says
`hit` or `ask` with the tier; `check` runs the free checks on an answer; `record` stores one
attempt under the packet key and moves the group's ladder (kind `cell`), logging the call;
`write` writes the records from an answer file or from the store (cache or replay); `show`
prints a group's records or, with `--game`, the game variables. Nothing here calls a model or
writes facts.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from rc64.cli_overview import MISS, REFUSED, REPLAY_MISS, _read_answer, _ws
from rc64.store.workspace import WorkspaceError

KIND = "cell"


def task_dir(ws: Any, gid: str) -> Path:
    return Path(ws.dir) / "ai" / "variables" / gid.replace(":", "_").replace("$", "")


def _context(args: argparse.Namespace, facts: Any = None) -> dict[str, Any]:
    from rc64.ai import answers, plan, var_groups, var_packet  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415
    from rc64.semantics import rewritten  # noqa: PLC0415

    ws = _ws(args.workspace)
    facts = rewritten.base_facts(facts if facts is not None else Facts.load(ws))
    g = var_groups.group_of(facts, args.group)
    full = var_packet.build(ws, facts, g.gid)
    c: dict[str, Any] = {
        "ws": ws,
        "facts": facts,
        "group": g,
        "full": full,
        "key": var_packet.key(full),
    }
    c["store"] = answers.Store(answers.store_path(ws.root, getattr(args, "store", None)))
    c["cfg"] = plan.load_tiers(Path(args.tiers) if getattr(args, "tiers", None) else None)
    from rc64.ai import carry, routine_packet  # noqa: PLC0415

    won = carry.earned(c["store"], var_packet.TASK, g.gid, routine_packet.keyed(full))
    rows = plan.build(ws, c["cfg"], [KIND], facts, {(KIND, g.gid): c["key"]}, won)
    c["task"] = next(r for r in rows if r["subject"] == g.gid)
    return c


def queue_rows(
    ws: Any, facts: Any, cfg_file: str | None = None, store: str | None = None
) -> list[dict[str, Any]]:
    """Every group with its key, task state, tier and whether its answer is written."""
    from rc64.ai import answers, plan, var_groups, var_packet  # noqa: PLC0415

    cfg = plan.load_tiers(Path(cfg_file) if cfg_file else None)
    st = answers.Store(answers.store_path(ws.root, store))
    keys = {}
    for g in var_groups.groups(facts):
        keys[(KIND, g.gid)] = var_packet.key(var_packet.build(ws, facts, g.gid))
    tasks = {r["subject"]: r for r in plan.build(ws, cfg, [KIND], facts, keys)}
    sem = facts.semantics
    out = []
    for g in var_groups.groups(facts):
        k = keys[(KIND, g.gid)]
        t = tasks[g.gid]
        rec = answers.lookup(st, k)
        from rc64.ai.var_check import key_of  # noqa: PLC0415

        written = all(
            ((sem.get(key_of(facts, c)) or {}).get("ai") or {}).get("key") == k for c in g.cells
        )
        out.append(
            {
                "group": g.gid,
                "cells": [f"${c:04X}" for c in g.cells],
                "key": k,
                "tier": t["tier"],
                "state": t["state"],
                "agent_model": t["agent_model"],
                "effort": t["effort"],
                "stored": rec["outcome"] if rec else None,
                "written": written,
            }
        )
    return out


def cmd_queue(args: argparse.Namespace) -> int:
    from rc64.facts import Facts  # noqa: PLC0415
    from rc64.semantics import rewritten  # noqa: PLC0415

    try:
        from rc64.ai import var_write  # noqa: PLC0415

        ws = _ws(args.workspace)
        kb = var_write.system_names(ws, Facts.load(ws))
        rows = queue_rows(ws, rewritten.load(ws), args.tiers, args.store)
    except (WorkspaceError, KeyError) as exc:
        print(f"rc64 ai variables queue: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(rows, indent=1))
        return 0
    left = [r for r in rows if not r["written"]]
    if kb:
        print(f"KB names written for the system cells used as such: {', '.join(kb)}")
    for r in rows:
        mark = "written" if r["written"] else ("stored " + r["stored"] if r["stored"] else "ask")
        print(f"{r['group']:12} {len(r['cells']):2} cells  {r['tier']:8} {r['state']:10} {mark}")
    print(f"{len(rows)} groups, {len(rows) - len(left)} written, {len(left)} left")
    return 0


def cmd_packet(args: argparse.Namespace) -> int:
    from rc64.ai import answers, packet_files, var_packet  # noqa: PLC0415
    from rc64.semantics.shown import packet_text  # noqa: PLC0415

    try:
        c = _context(args)
        mode = answers.mode()
        rec = answers.lookup(c["store"], c["key"])
    except (WorkspaceError, answers.AnswerError, KeyError) as exc:
        print(f"rc64 ai variables packet: {exc}", file=sys.stderr)
        return 2
    hit = rec is not None and rec["outcome"] == "accepted"
    tri = None
    if rec is None:  # a moved answer: carried, questioned or re-asked (ai-token-economy)
        from rc64.cli_triage import _text, moved  # noqa: PLC0415

        got, tri = moved(c)
        hit = hit or got is not None
        rec = got or rec
        if tri and tri.get("start_tier"):
            c = _context(args)  # asked again from the tier the earlier answer earned
    d = task_dir(c["ws"], c["group"].gid)
    out = Path(args.out) if args.out else d / "packet.txt"
    parts = packet_files.write_parts(
        out, packet_text(lambda: var_packet.build(c["ws"], c["facts"], c["group"].gid))
    )
    afile = d / "answer.json"
    pending = (
        None
        if hit
        else packet_files.pending_answer(
            afile,
            c["key"],
            packet_files.names_all("cells", "cell", [f"${x:04X}" for x in c["group"].cells]),
        )
    )
    if not hit and pending is None and mode != "replay":
        packet_files.mark_pending(afile, c["key"], answers.now())
    t = c["task"]
    info = {
        "group": c["group"].gid,
        "cells": [f"${x:04X}" for x in c["group"].cells],
        "packet": str(out),
        "packet_parts": [str(x) for x in parts],
        "pending_answer": str(pending) if pending else None,
        "answer_file": str(afile),
        "chars": len(c["full"]),
        "key": c["key"],
        "prompt_version": var_packet.PROMPT_VERSION,
        "answer": "hit" if hit else "ask",
        "stored": rec["outcome"] if rec else None,
        "mode": mode,
        **{
            k: t[k]
            for k in (
                "tier",
                "model",
                "agent_model",
                "effort",
                "agent",
                "attempts_left",
                "state",
                "reasons",
            )
        },
        "triage": tri,
    }
    if args.json:
        print(json.dumps(info, indent=1))
    else:
        print(f"packet {out} ({info['chars']:,} chars)")
        if pending:
            print(f"pending answer {pending}: record it, do not ask again")
        print(f"key {info['key']}: {info['answer']} (mode {mode})")
        print(
            f"task {KIND} {c['group'].gid}: {t['tier']} ({t['model']}, agent model "
            f"{t['agent_model']}, effort {t['effort']}), {t['attempts_left']} attempt(s) left, "
            f"{t['state']}; agent {t['agent']}"
        )
        if tri:
            print(_text(c["group"].gid, tri))
    if not hit and mode == "replay":
        print("rc64 ai variables packet: replay mode and no recorded answer", file=sys.stderr)
        return REPLAY_MISS
    return 0


def _print(found: list[Any]) -> None:
    for f in found:
        print(f.text())


def cmd_check(args: argparse.Namespace) -> int:
    from rc64.ai import var_check, words  # noqa: PLC0415
    from rc64.ai.overview import Finding  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415

    try:
        ws = _ws(args.workspace)
        answer, err = _read_answer(args.answer)
        found = (
            [Finding("schema", "answer", err)]
            if err is not None
            else var_check.check(answer, Facts.load(ws), ws, args.group) + words.live(answer)
        )
    except (WorkspaceError, OSError, KeyError) as exc:
        print(f"rc64 ai variables check: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps([f.__dict__ for f in found], indent=1))
    else:
        _print(found)
        print("ok: every check passes" if not found else f"refused: {len(found)} finding(s)")
    return REFUSED if found else 0


def cmd_record(args: argparse.Namespace) -> int:
    from rc64.ai import (  # noqa: PLC0415
        answers,
        calls,
        routine_packet,
        tiers,
        transcripts,
        var_check,
        var_packet,
        words,
    )
    from rc64.ai.overview import Finding  # noqa: PLC0415

    try:
        c = _context(args)
        answer, err = _read_answer(args.answer)
        found = (
            [Finding("schema", "answer", err)]
            if err is not None
            else var_check.check(answer, c["facts"], c["ws"], c["group"].gid) + words.live(answer)
        )
        outcome = args.outcome or ("refused" if found else "accepted")
        tokens = json.loads(args.tokens) if args.tokens else None
        if tokens is None and args.agent:
            tokens = transcripts.usage(transcripts.find_agent(args.agent))["tokens"]
        task = c["task"]
        events = tiers.task_events(c["ws"].root, KIND, task["subject"], c["key"])
        lad = tiers.fold(c["cfg"], task["base_tier"], events)
        tier = c["cfg"].by_name[lad.tier]
        gid = c["group"].gid
        rec = answers.make(
            var_packet.TASK,
            gid,
            routine_packet.keyed(c["full"]),
            answer,
            prompt_version=var_packet.PROMPT_VERSION,
            actions=[["ai", "variables", "write", gid]] if outcome == "accepted" else [],
            model=tier.model_id,
            tier=tier.name,
            effort=tier.effort,
            tokens=tokens,
            outcome=outcome,
        )
        evidence = "; ".join(f.text() for f in found[:6]) or None
        ev, lad = tiers.attempt(
            c["cfg"],
            c["ws"].root,
            task,
            events,
            outcome,
            evidence=evidence,
            run=args.run,
            key=c["key"],
        )
        c["store"].put(rec, routine_packet.keyed(c["full"]))
        from rc64.ai import packet_archive  # noqa: PLC0415

        packet_archive.save(c["ws"].root, c["key"], routine_packet.keyed(c["full"]))
        calls.append(
            calls.log_path(c["ws"].root),
            calls.entry(
                var_packet.TASK,
                gid,
                run=args.run,
                key=c["key"],
                tier=ev["tier"],
                model=ev["model"],
                effort=ev["effort"],
                tokens=tokens,
                outcome=outcome,
                source="live",
                agent=args.agent,
            ),
        )
        from rc64.ai import packet_files  # noqa: PLC0415

        packet_files.clear_pending(task_dir(c["ws"], gid) / "answer.json")
    except (tiers.TierError, answers.AnswerError, transcripts.TranscriptError) as exc:
        print(f"rc64 ai variables record: refused: {exc}", file=sys.stderr)
        return REFUSED
    except (WorkspaceError, OSError, KeyError, json.JSONDecodeError) as exc:
        print(f"rc64 ai variables record: {exc}", file=sys.stderr)
        return 2
    _print(found)
    nxt = ""
    if lad.state == "open":
        t = c["cfg"].by_name[lad.tier]
        nxt = f"; next attempt {t.name} ({t.model_id}, agent model {t.agent_model}, {t.effort})"
    print(
        f"recorded {outcome} at {ev['tier']} ({ev['model']} {ev['effort']}) under {c['key']}; "
        f"task {lad.state.replace('_', ' ')}{nxt}"
    )
    return 0 if outcome == "accepted" else REFUSED


def cmd_write(args: argparse.Namespace) -> int:  # noqa: PLR0911
    from rc64.ai import answers, calls, var_packet, var_write  # noqa: PLC0415

    try:
        c = _context(args)
        ws, gid = c["ws"], c["group"].gid
        if args.answer:
            answer, err = _read_answer(args.answer)
            if err is not None:
                print(f"rc64 ai variables write: refused: {err}", file=sys.stderr)
                return REFUSED
        else:
            stored = answers.lookup(c["store"], c["key"])
            mode = answers.mode()
            if stored is None:
                print(
                    f"rc64 ai variables write: no recorded answer for the current packet of "
                    f"{gid} ({c['key']}, mode {mode}); a replay never calls a model",
                    file=sys.stderr,
                )
                return REPLAY_MISS if mode == "replay" else MISS
            if stored["outcome"] != "accepted":
                print(
                    f"rc64 ai variables write: the stored answer was {stored['outcome']}",
                    file=sys.stderr,
                )
                return REFUSED
            answer = stored["answer"]
            calls.append(
                calls.log_path(ws.root),
                calls.entry(
                    var_packet.TASK,
                    gid,
                    run=args.run,
                    key=c["key"],
                    tier=stored["tier"],
                    model=stored["model"],
                    effort=stored["effort"],
                    outcome="accepted",
                    source="replay" if mode == "replay" else "cache",
                ),
            )
        var_write.system_names(ws, c["facts"])
        came = None if args.answer else (stored or {}).get("carried")
        got = var_write.write(ws, answer, c["key"], c["facts"], gid, carried=came,
                              stored=not args.answer)  # fmt: skip
        from rc64.ai import packet_archive, routine_packet  # noqa: PLC0415

        packet_archive.save(ws.root, c["key"], routine_packet.keyed(c["full"]))
    except var_write.VariableError as exc:
        _print(exc.findings)
        print(f"rc64 ai variables write: refused: {exc}", file=sys.stderr)
        return REFUSED
    except (WorkspaceError, answers.AnswerError, OSError, KeyError) as exc:
        print(f"rc64 ai variables write: {exc}", file=sys.stderr)
        return 2
    if got["unchanged"]:
        print(f"{gid}: unchanged (this answer is already written)")
        return 0
    vers = ", ".join(f"{k} v{v}" for k, v in got["versions"].items())
    print(
        f"wrote {gid}: {vers}; game variables {got['game_variables']}, findings "
        f"{got['findings']}, questions {got['questions']}"
    )
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    from rc64.ai import var_write  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415

    try:
        ws = _ws(args.workspace)
        if args.game or not args.group:
            rows = var_write.game_variables(ws)
            if args.json:
                print(json.dumps(rows, indent=1))
            for r in [] if args.json else rows:
                print(f"{r['subject']:8} {r.get('label', ''):32} {r['role']:7} {r['text']}")
            if not rows and not args.json:
                print("no game variables yet")
            return 0
        recs = var_write.current(ws, Facts.load(ws), args.group)
    except (WorkspaceError, KeyError) as exc:
        print(f"rc64 ai variables show: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(recs, indent=1, ensure_ascii=False))
    return 0 if recs else 1


def add(s: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    vs = s.add_parser(
        "variables",
        help="the variable pass: groups, packets, checks, recorded answers, records (no calls)",
        description="The deterministic side of the /re-variables skill.",
    )
    sub = vs.add_subparsers(dest="variables_command", metavar="command")

    def common(p: argparse.ArgumentParser, group: bool = True) -> None:
        if group:
            p.add_argument("group", help="cell:$XXXX (a group) or a cell of it")
        p.add_argument("workspace", nargs="?")
        p.add_argument("--store", help="answer store (default .rc64/ai/answers.jsonl)")
        p.add_argument("--tiers", metavar="FILE", help="another tier file")

    p = sub.add_parser("queue", help="every variable group, its tier and state")
    common(p, group=False)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_queue)
    p = sub.add_parser("packet", help="write a group's packet; key, hit or ask, tier")
    common(p)
    p.add_argument("--out", metavar="FILE")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_packet)
    p = sub.add_parser("check", help="the free checks on an answer (exit 1 refused)")
    p.add_argument("group")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--answer", required=True, metavar="FILE", help="the answer JSON (- = stdin)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_check)
    p = sub.add_parser("record", help="store one attempt's answer and move the ladder")
    common(p)
    p.add_argument("--answer", required=True, metavar="FILE")
    p.add_argument("--agent", help="the subagent id (tokens from its transcript)")
    p.add_argument("--tokens", help='JSON {"input":..,"output":..,"cache_read":..}')
    p.add_argument("--outcome", choices=("error", "unknown"), help="when no usable answer came")
    p.add_argument("--run")
    p.set_defaults(func=cmd_record)
    p = sub.add_parser("write", help="write the records from an answer or the store")
    common(p)
    p.add_argument("--answer", metavar="FILE", help="default: the stored answer for the packet")
    p.add_argument("--run")
    p.set_defaults(func=cmd_write)
    p = sub.add_parser("show", help="a group's records (--group), or the game variables")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--group", help="cell:$XXXX (a group) or a cell of it")
    p.add_argument("--game", action="store_true")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_show)
    from rc64 import cli_triage  # noqa: PLC0415

    cli_triage.add_triage(sub, "variables")

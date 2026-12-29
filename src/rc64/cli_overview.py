"""`rc64 ai overview`: the program overview pass's deterministic side.

`packet` builds the whole-program packet and says whether the answer store already holds an
answer for it; `check` runs the free checks on an answer; `record` stores one model attempt
under the packet's key and moves the escalation ladder (logging the call); `write` writes the
records from an answer file or, with none, from the store (a cache hit or a replay); `reopen`
opens a new series for a done overview whose stored answer was lost; `sticky` keeps the earlier
identification over a weaker recorded answer as a new carried record; `show` prints the
current record. Nothing here calls a model or writes facts.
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


def _packet_path(ws: Workspace, given: str | None) -> Path:
    return Path(given) if given else ws.dir / "ai" / "overview" / "packet.txt"


def _context(args: argparse.Namespace) -> dict[str, Any]:
    """The workspace, facts, packet, key, store and the plan's overview task."""
    from rc64.ai import answers, overview_packet, plan  # noqa: PLC0415
    from rc64.semantics import rewritten  # noqa: PLC0415

    ws = _ws(args.workspace)
    facts = rewritten.load(ws)
    full = overview_packet.build(ws, facts)
    text = overview_packet.keyed(full)  # (the KB layer's text outside the key; architect D7)
    key = answers.key(overview_packet.TASK, text, overview_packet.PROMPT_VERSION)
    store = answers.Store(answers.store_path(ws.root, getattr(args, "store", None)))
    cfg = plan.load_tiers(Path(args.tiers) if getattr(args, "tiers", None) else None)
    keys = {(overview_packet.TASK, overview_packet.SUBJECT): key}
    task = plan.build(ws, cfg, ["overview"], facts, keys)[0]
    return {"ws": ws, "facts": facts, "packet": text, "full": full, "key": key, "store": store,
            "cfg": cfg, "task": task}  # fmt: skip


def _read_answer(path: str) -> tuple[Any, str | None]:
    text = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    try:
        return json.loads(text), None
    except json.JSONDecodeError as exc:
        return text, f"not JSON: {exc.msg} at line {exc.lineno}"


def _findings(answer: Any, err: str | None, facts: Any) -> list[Any]:
    from rc64.ai import overview  # noqa: PLC0415

    if err is not None:
        return [overview.Finding("schema", "answer", err)]
    return overview.check(answer, facts)


def cmd_packet(args: argparse.Namespace) -> int:
    from rc64.ai import answers, overview_packet  # noqa: PLC0415

    try:
        c = _context(args)
        mode = answers.mode()
        hit = answers.settled(c["store"], c["key"], c["task"]["attempts_left"]) is not None
        tri = None
        if not hit:  # a moved answer: carried, questioned or re-asked
            from rc64.cli_program_triage import moved  # noqa: PLC0415

            got, tri = moved("overview", c)
            hit = got is not None
    except (WorkspaceError, answers.AnswerError) as exc:
        print(f"rc64 ai overview packet: {exc}", file=sys.stderr)
        return 2
    out = _packet_path(c["ws"], args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(c["full"], encoding="utf-8")
    t = c["task"]
    info = {
        "packet": str(out),
        "chars": len(c["packet"]),
        "lines": c["packet"].count("\n"),
        "key": c["key"],
        "prompt_version": overview_packet.PROMPT_VERSION,
        "answer": "hit" if hit else "ask",
        "mode": mode,
        "tier": t["tier"],
        "model": t["model"],
        "agent_model": t["agent_model"],
        "effort": t["effort"],
        "agent": t["agent"],
        "attempts_left": t["attempts_left"],
        "state": t["state"],
        "reasons": t["reasons"],
        "view": overview_packet.view_list(c["ws"], c["facts"]),
        "triage": tri,
    }
    if args.json:
        print(json.dumps(info, indent=1))
    else:
        from rc64.ai.plan import reason_text  # noqa: PLC0415

        print(f"packet {out} ({info['chars']:,} chars, {info['lines']} lines)")
        print(f"key {info['key']} ({info['prompt_version']}): {info['answer']} (mode {mode})")
        print(
            f"task overview program: {t['tier']} ({t['model']}, agent model {t['agent_model']}, "
            f"effort {t['effort']}), {t['attempts_left']} attempt(s) left, {t['state']}; "
            f"agent {t['agent']}; {reason_text(t['reasons'])}"
        )
        print("view: " + (" ".join(info["view"]) or "no pictures"))
        if tri:
            print(f"triage {tri['decision']} -> {tri['do']} (from {tri['from']}): "
                  + "; ".join(tri["reasons"][:6]))  # fmt: skip
    if not hit and mode == "replay":
        print("rc64 ai overview packet: replay mode and no recorded answer", file=sys.stderr)
        return REPLAY_MISS
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    from rc64.facts import Facts  # noqa: PLC0415

    try:
        ws = _ws(args.workspace)
        answer, err = _read_answer(args.answer)
        found = _findings(answer, err, Facts.load(ws))
    except (WorkspaceError, OSError) as exc:
        print(f"rc64 ai overview check: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps([f.__dict__ for f in found], indent=1))
    else:
        for f in found:
            print(f.text())
        print("ok: every check passes" if not found else f"refused: {len(found)} finding(s)")
    return REFUSED if found else 0


def cmd_record(args: argparse.Namespace) -> int:  # noqa: PLR0911
    from rc64.ai import answers, calls, overview_packet, tiers, transcripts  # noqa: PLC0415

    try:
        c = _context(args)
        answer, err = _read_answer(args.answer)
        found = _findings(answer, err, c["facts"])
        outcome = args.outcome or ("refused" if found else "accepted")
        if outcome == "accepted":
            answer, kept = _sticky(c, answer)  # (stored so: a replay writes the same)
            if kept:
                print(kept)
        from rc64.ai import packet_archive  # noqa: PLC0415

        packet_archive.save(c["ws"].root, c["key"], c["packet"])
        tokens = json.loads(args.tokens) if args.tokens else None
        if tokens is None and args.agent:
            tokens = transcripts.usage(transcripts.find_agent(args.agent))["tokens"]
        task = c["task"]
        events = tiers.task_events(c["ws"].root, task["kind"], task["subject"], c["key"])
        why_reopen = _reopened(c)
        lad = tiers.fold(c["cfg"], task["base_tier"], [] if why_reopen else events)
        tier = c["cfg"].by_name[lad.tier]
        rec = answers.make(
            overview_packet.TASK,
            overview_packet.SUBJECT,
            c["packet"],
            answer,
            prompt_version=overview_packet.PROMPT_VERSION,
            actions=[["ai", "overview", "write"]] if outcome == "accepted" else [],
            model=tier.model_id,
            tier=tier.name,
            effort=tier.effort,
            tokens=tokens,
            outcome=outcome,
        )
        evidence = "; ".join(f.text() for f in found[:6]) or None
        if why_reopen:
            evidence = "; ".join(x for x in (f"reopened: {why_reopen}", evidence) if x)
        ev, lad = tiers.attempt(
            c["cfg"], c["ws"].root, task, events, outcome,
            evidence=evidence, run=args.run, key=c["key"], reopen=bool(why_reopen),
        )  # fmt: skip
        c["store"].put(rec, c["packet"])
        _reopen_path(c["ws"]).unlink(missing_ok=True)
        calls.append(
            calls.log_path(c["ws"].root),
            calls.entry(overview_packet.TASK, overview_packet.SUBJECT, run=args.run,
                        key=c["key"], tier=ev["tier"], model=ev["model"], effort=ev["effort"],
                        tokens=tokens, outcome=outcome, source="live", agent=args.agent),
        )  # fmt: skip
    except (tiers.TierError, answers.AnswerError, transcripts.TranscriptError) as exc:
        print(f"rc64 ai overview record: refused: {exc}", file=sys.stderr)
        return REFUSED
    except (WorkspaceError, OSError, json.JSONDecodeError) as exc:
        print(f"rc64 ai overview record: {exc}", file=sys.stderr)
        return 2
    for f in found:
        print(f.text())
    nxt = ""
    if lad.state == "open":
        t = c["cfg"].by_name[lad.tier]
        nxt = f"; next attempt {t.name} ({t.model_id}, agent model {t.agent_model}, {t.effort})"
    print(
        f"recorded {outcome} at {ev['tier']} ({ev['model']} {ev['effort']}) under {c['key']}; "
        f"task {lad.state.replace('_', ' ')}{nxt}"
    )
    return 0 if outcome == "accepted" else REFUSED


def _sticky(c: dict[str, Any], answer: Any) -> tuple[Any, str | None]:
    """The earlier identification kept when this answer's is weaker and the program's strings
    and pictures did not change."""
    from rc64.ai import carry, overview_packet, packet_archive, program_triage  # noqa: PLC0415

    prev = carry.previous(c["store"], overview_packet.TASK, overview_packet.SUBJECT, c["key"])
    if prev is None:
        return answer, None
    old = packet_archive.load(c["ws"].root, prev["key"])
    return program_triage.sticky(prev["answer"], answer, old, c["packet"])


def _reopen_path(ws: Workspace) -> Path:
    return ws.dir / "ai" / "overview" / "reopen.json"


def _reopened(c: dict[str, Any]) -> str | None:
    """The reason a reopen request gives for the current key (`reopen`), else None."""
    p = _reopen_path(c["ws"])
    try:
        got = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return str(got.get("why")) if isinstance(got, dict) and got.get("key") == c["key"] else None


def cmd_reopen(args: argparse.Namespace) -> int:
    """A done overview whose accepted answer the store no longer holds under this key (a lost
    record) opens a new series: the next `record` starts at the scored tier, logged with
    `reopen` and the reason. Refused while the store holds the accepted answer."""
    from rc64.ai import answers, tiers  # noqa: PLC0415
    from rc64.ai.answers import now  # noqa: PLC0415

    try:
        c = _context(args)
        task = c["task"]
        events = tiers.task_events(c["ws"].root, task["kind"], task["subject"], c["key"])
        state = tiers.fold(c["cfg"], task["base_tier"], events).state
        rec = c["store"].get(c["key"])
    except (WorkspaceError, answers.AnswerError) as exc:
        print(f"rc64 ai overview reopen: {exc}", file=sys.stderr)
        return 2
    if state != "done":
        print(f"rc64 ai overview reopen: refused: the task is {state}, not done", file=sys.stderr)
        return REFUSED
    if rec is not None and rec.get("outcome") == "accepted":
        print("rc64 ai overview reopen: refused: the store holds the accepted answer for this "
              "packet (write it with `rc64 ai overview write`)", file=sys.stderr)  # fmt: skip
        return REFUSED
    p = _reopen_path(c["ws"])
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"key": c["key"], "why": args.why, "run": args.run, "at": now()},
                            indent=1) + "\n", encoding="utf-8")  # fmt: skip
    print(f"reopened overview under {c['key']}: the next record starts a new series ({args.why})")
    return 0


def cmd_sticky(args: argparse.Namespace) -> int:
    """Keep the earlier identification over the accepted answer for this packet when that is
    weaker and the strings and pictures did not change (`program_triage.sticky`), as a new
    record (source `carried`, decision `sticky`, with the reason and both keys): for an answer
    recorded before the rule could see it. Nothing to do otherwise."""
    from rc64.ai import answers, calls, overview_packet  # noqa: PLC0415

    try:
        c = _context(args)
        rec = c["store"].get(c["key"])
        if rec is None or rec.get("outcome") != "accepted":
            print("rc64 ai overview sticky: no accepted answer for this packet", file=sys.stderr)
            return REFUSED
        answer, why = _sticky(c, rec["answer"])
        if why is None:
            print("nothing to keep: the answer's identification stands")
            return 0
        from rc64.ai import carry  # noqa: PLC0415

        prev = carry.previous(c["store"], overview_packet.TASK, overview_packet.SUBJECT, c["key"])
        new = answers.make(
            overview_packet.TASK, overview_packet.SUBJECT, c["packet"], answer,
            prompt_version=overview_packet.PROMPT_VERSION, actions=[["ai", "overview", "write"]],
            model=rec.get("model"), tier=rec.get("tier"), effort=rec.get("effort"),
            source="carried",
        )  # fmt: skip
        new["carried"] = {"from": (prev or {}).get("key"), "decision": "sticky",
                          "reasons": [why], "over": rec.get("recorded")}  # fmt: skip
        c["store"].put(new, c["packet"])
        calls.append(calls.log_path(c["ws"].root),
                     calls.entry(overview_packet.TASK, overview_packet.SUBJECT, run=args.run,
                                 key=c["key"], model="tool", source="carried"))  # fmt: skip
    except (WorkspaceError, answers.AnswerError) as exc:
        print(f"rc64 ai overview sticky: {exc}", file=sys.stderr)
        return 2
    print(why)
    return 0


def cmd_write(args: argparse.Namespace) -> int:  # noqa: PLR0911
    from rc64.ai import answers, calls, overview_packet, overview_write  # noqa: PLC0415

    try:
        c = _context(args)
        if args.answer:
            answer, err = _read_answer(args.answer)
            if err is not None:
                print(f"rc64 ai overview write: refused: {err}", file=sys.stderr)
                return REFUSED
        else:
            rec = answers.lookup(c["store"], c["key"])
            mode = answers.mode()
            if rec is None:
                print(
                    f"rc64 ai overview write: no recorded answer for the current packet "
                    f"({c['key']}, mode {mode}); a replay never calls a model",
                    file=sys.stderr,
                )
                return REPLAY_MISS if mode == "replay" else MISS
            if rec["outcome"] != "accepted":
                print(f"rc64 ai overview write: the stored answer was {rec['outcome']}",
                      file=sys.stderr)  # fmt: skip
                return REFUSED
            answer = rec["answer"]
            calls.append(
                calls.log_path(c["ws"].root),
                calls.entry(overview_packet.TASK, overview_packet.SUBJECT, run=args.run,
                            key=c["key"], tier=rec["tier"], model=rec["model"],
                            effort=rec["effort"], outcome="accepted",
                            source="replay" if mode == "replay" else "cache"),
            )  # fmt: skip
        new = overview_write.write(c["ws"], answer, c["key"], c["facts"])
        from rc64.ai import packet_archive  # noqa: PLC0415

        packet_archive.save(c["ws"].root, c["key"], c["packet"])
    except overview_write.OverviewError as exc:
        for f in exc.findings:
            print(f.text())
        print(f"rc64 ai overview write: refused: {exc}", file=sys.stderr)
        return REFUSED
    except (WorkspaceError, answers.AnswerError, OSError) as exc:
        print(f"rc64 ai overview write: {exc}", file=sys.stderr)
        return 2
    ws = c["ws"]
    print(
        f"wrote _program.overview version {new['version']} (draft), "
        f"{overview_write.terminology_path(ws).relative_to(ws.root)} "
        f"({len(new['terms'])} terms), {overview_write.overview_path(ws).relative_to(ws.root)}"
    )
    return 0


def summary(rec: dict[str, Any]) -> list[str]:
    i, sk = rec["identification"], rec["sketch"]
    who = ", ".join(str(x) for x in (i["author"], i["publisher"], i["year"]) if x)
    return [
        f"overview version {rec['version']} ({rec['status']}, {rec['prompt_version']}, "
        f"{len(rec['history'])} earlier)",
        f"identification: {i['status']}"
        + (f" {i['title']!r}" if i["title"] else "")
        + (f" ({who})" if who else "")
        + (f", kind {i['kind']}" if i["kind"] else "")
        + (f"; alternatives {', '.join(i['alternatives'])}" if i["alternatives"] else ""),
        f"terms {len(rec['terms'])}: " + ", ".join(t["term"] for t in rec["terms"][:20]),
        f"sketch: main loop {'yes' if sk['main_loop'] else 'no'}, {len(sk['phases'])} phases, "
        f"{len(sk['irq_map'])} interrupt entries, {len(sk['subsystems'])} subsystems, "
        f"{len(sk['open_questions'])} open questions",
    ]


def cmd_show(args: argparse.Namespace) -> int:
    from rc64.ai import overview_write  # noqa: PLC0415

    try:
        rec = overview_write.current(_ws(args.workspace))
    except WorkspaceError as exc:
        print(f"rc64 ai overview show: {exc}", file=sys.stderr)
        return 2
    if rec is None:
        print("no overview yet: run /re-overview (rc64 ai overview packet)")
        return 1
    print(json.dumps(rec, indent=1, ensure_ascii=False) if args.json else "\n".join(summary(rec)))
    return 0


def add(s: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    ov = s.add_parser(
        "overview",
        help="the program overview pass: packet, checks, recorded answers, records (no calls)",
        description="The deterministic side of the /re-overview skill.",
    )
    sub = ov.add_subparsers(dest="overview_command", metavar="command")

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("workspace", nargs="?")
        p.add_argument("--store", help="answer store (default .rc64/ai/answers.jsonl)")
        p.add_argument("--tiers", metavar="FILE", help="another tier file")

    p = sub.add_parser("packet", help="write the whole-program packet; key, hit or ask, tier")
    common(p)
    p.add_argument("--out", metavar="FILE", help="default .rc64/ai/overview/packet.txt")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_packet)
    p = sub.add_parser("check", help="the free checks on an answer (exit 1 refused)")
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
    p = sub.add_parser("write", help="write the records from an answer, or from the store")
    common(p)
    p.add_argument("--answer", metavar="FILE", help="default: the stored answer for the packet")
    p.add_argument("--run")
    p.set_defaults(func=cmd_write)
    p = sub.add_parser("reopen", help="a done overview whose stored answer was lost: new series")
    common(p)
    p.add_argument("--why", required=True, help="why the answer is asked again")
    p.add_argument("--run")
    p.set_defaults(func=cmd_reopen)
    p = sub.add_parser("sticky", help="keep the earlier identification over a weaker answer")
    common(p)
    p.add_argument("--run")
    p.set_defaults(func=cmd_sticky)
    from rc64 import cli_program_triage  # noqa: PLC0415

    cli_program_triage.add(sub, "overview")
    p = sub.add_parser("show", help="the current overview record")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_show)

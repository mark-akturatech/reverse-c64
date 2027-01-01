"""`rc64 ai research`: the research pass's deterministic side.

`packet` writes the search brief from the overview record and says `hit`, `ask` or `skip`;
`check` runs the free checks on an answer; `record` stores one attempt under the brief's key and
moves the ladder of kind `research` (logging the call); `write` writes the records from an
answer file, from the store (cache or replay), or the skipped record when the program is
unidentified; `show` prints the current record. Nothing here searches the web, calls a model or
writes facts.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from rc64.cli_overview import MISS, REFUSED, REPLAY_MISS, _read_answer, _ws
from rc64.store.workspace import WorkspaceError


def _brief_path(ws: Any, given: str | None) -> Path:
    return Path(given) if given else ws.dir / "ai" / "research" / "brief.txt"


def _context(args: argparse.Namespace) -> dict[str, Any]:
    """The workspace, overview, brief (or the skip reason), key, store and research task."""
    from rc64.ai import answers, plan, research_packet  # noqa: PLC0415
    from rc64.semantics import rewritten  # noqa: PLC0415

    ws = _ws(args.workspace)
    ov = research_packet.overview(ws)
    c: dict[str, Any] = {"ws": ws, "overview": ov, "skip": research_packet.gate(ov)}
    c["store"] = answers.Store(answers.store_path(ws.root, getattr(args, "store", None)))
    if c["skip"] is not None:
        return c
    facts = rewritten.load(ws)
    c["brief"] = research_packet.build(ws, facts)
    c["key"] = answers.key(research_packet.TASK, c["brief"], research_packet.PROMPT_VERSION)
    c["cfg"] = plan.load_tiers(Path(args.tiers) if getattr(args, "tiers", None) else None)
    keys = {(research_packet.TASK, research_packet.SUBJECT): c["key"]}
    c["task"] = plan.build(ws, c["cfg"], ["research"], facts, keys)[0]
    return c


def _age(rec: dict[str, Any]) -> tuple[str | None, int | None]:
    searched = (
        (rec.get("answer") or {}).get("searched") if isinstance(rec.get("answer"), dict) else None
    )
    try:
        day = date.fromisoformat(str(searched))
    except ValueError:
        return None, None
    return str(day), (datetime.now(UTC).date() - day).days


def cmd_packet(args: argparse.Namespace) -> int:
    from rc64.ai import answers, research_packet  # noqa: PLC0415

    try:
        c = _context(args)
        mode = answers.mode()
    except (WorkspaceError, answers.AnswerError) as exc:
        print(f"rc64 ai research packet: {exc}", file=sys.stderr)
        return 2
    if c["skip"] is not None:
        print(json.dumps({"answer": "skip", "reason": c["skip"]}, indent=1) if args.json
              else f"skip: {c['skip']}")  # fmt: skip
        return research_packet.SKIP
    rec = answers.settled(c["store"], c["key"], c["task"]["attempts_left"])
    used_up = rec is not None and rec.get("outcome") == "refused"  # (nothing of it can be written)
    if rec is None and mode != "refresh":
        # a moved brief keeps its research while the identification stands
        from rc64.ai import research_carry  # noqa: PLC0415

        rec = research_carry.carry(c["ws"].root, c["store"], c["key"], c["brief"])
    out = _brief_path(c["ws"], args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(c["brief"], encoding="utf-8")
    t = c["task"]
    searched, age = _age(rec) if rec else (None, None)
    info = {
        "brief": str(out), "chars": len(c["brief"]), "key": c["key"],
        "prompt_version": research_packet.PROMPT_VERSION,
        "answer": "given_up" if used_up else "hit" if rec else "ask",
        "mode": mode, "basis": c["overview"]["identification"]["status"],
        "searched": searched, "age_days": age, "tier": t["tier"], "model": t["model"],
        "agent_model": t["agent_model"], "effort": t["effort"], "agent": t["agent"],
        "attempts_left": t["attempts_left"], "state": t["state"], "reasons": t["reasons"],
        "carried": (rec or {}).get("carried"),
    }  # fmt: skip
    if args.json:
        print(json.dumps(info, indent=1))
    else:
        from rc64.ai.plan import reason_text  # noqa: PLC0415

        print(f"brief {out} ({info['chars']:,} chars); basis {info['basis']}")
        when = f", searched {searched} ({age} days ago)" if searched else ""
        print(f"key {info['key']} ({info['prompt_version']}): {info['answer']}{when} (mode {mode})")
        if info["carried"]:
            print(f"carried from {info['carried']['from']}: {info['carried']['reasons'][0]}")
        print(
            f"task research program: {t['tier']} ({t['model']}, agent model {t['agent_model']}, "
            f"effort {t['effort']}), {t['attempts_left']} attempt(s) left, {t['state']}; "
            f"agent {t['agent']}; {reason_text(t['reasons'])}"
        )
    if rec is None and mode == "replay":
        print("rc64 ai research packet: replay mode and no recorded answer", file=sys.stderr)
        return REPLAY_MISS
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    from rc64.ai import deny, research, research_packet  # noqa: PLC0415
    from rc64.ai.overview import Finding  # noqa: PLC0415

    try:
        ws = _ws(args.workspace)
        answer, err = _read_answer(args.answer)
    except (WorkspaceError, OSError) as exc:
        print(f"rc64 ai research check: {exc}", file=sys.stderr)
        return 2
    found = (
        [Finding("schema", "answer", err)] if err is not None
        else research.check(answer, research_packet.overview(ws), deny.load(ws.root))
    )  # fmt: skip
    if args.json:
        print(json.dumps([f.__dict__ for f in found], indent=1))
    else:
        for f in found:
            print(f.text())
        print("ok: every check passes" if not found else f"refused: {len(found)} finding(s)")
    return REFUSED if found else 0


def cmd_record(args: argparse.Namespace) -> int:  # noqa: PLR0911
    from rc64.ai import (  # noqa: PLC0415
        answers,
        calls,
        deny,
        packet_archive,
        research,
        research_packet,
        tiers,
        transcripts,
    )
    from rc64.ai.overview import Finding  # noqa: PLC0415

    try:
        c = _context(args)
        if c["skip"] is not None:
            print(f"rc64 ai research record: skipped: {c['skip']}", file=sys.stderr)
            return research_packet.SKIP
        answer, err = _read_answer(args.answer)
        found = (
            [Finding("schema", "answer", err)] if err is not None
            else research.check(answer, c["overview"], deny.load(c["ws"].root))
        )  # fmt: skip
        pats = deny.load(c["ws"].root)
        if pats and args.agent:
            for u in deny.fetched(transcripts.find_agent(args.agent)):
                if deny.denied(u, pats):
                    found.append(Finding("denied_fetch", "transcript", f"fetched {u}"))
        outcome = args.outcome or ("refused" if found else "accepted")
        tokens = json.loads(args.tokens) if args.tokens else None
        if tokens is None and args.agent:
            tokens = transcripts.usage(transcripts.find_agent(args.agent))["tokens"]
        task = c["task"]
        events = tiers.task_events(c["ws"].root, task["kind"], task["subject"], c["key"])
        lad = tiers.fold(c["cfg"], task["base_tier"], events)
        tier = c["cfg"].by_name[lad.tier]
        rec = answers.make(
            research_packet.TASK, research_packet.SUBJECT, c["brief"], answer,
            prompt_version=research_packet.PROMPT_VERSION,
            actions=[["ai", "research", "write"]] if outcome == "accepted" else [],
            model=tier.model_id, tier=tier.name, effort=tier.effort, tokens=tokens,
            outcome=outcome,
        )  # fmt: skip
        evidence = "; ".join(f.text() for f in found[:6]) or None
        ev, lad = tiers.attempt(
            c["cfg"], c["ws"].root, task, events, outcome, evidence=evidence, run=args.run,
            key=c["key"],
        )  # fmt: skip
        c["store"].put(rec, c["brief"])
        packet_archive.save(c["ws"].root, c["key"], c["brief"])
        calls.append(
            calls.log_path(c["ws"].root),
            calls.entry(research_packet.TASK, research_packet.SUBJECT, run=args.run,
                        key=c["key"], tier=ev["tier"], model=ev["model"], effort=ev["effort"],
                        tokens=tokens, outcome=outcome, source="live", agent=args.agent),
        )  # fmt: skip
    except (tiers.TierError, answers.AnswerError, transcripts.TranscriptError) as exc:
        print(f"rc64 ai research record: refused: {exc}", file=sys.stderr)
        return REFUSED
    except (WorkspaceError, OSError, json.JSONDecodeError) as exc:
        print(f"rc64 ai research record: {exc}", file=sys.stderr)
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


def cmd_write(args: argparse.Namespace) -> int:  # noqa: PLR0911
    from rc64.ai import (  # noqa: PLC0415
        answers,
        calls,
        packet_archive,
        research_packet,
        research_write,
    )

    try:
        c = _context(args)
        ws = c["ws"]
        if c["skip"] is not None:
            rec = research_write.skip(ws, c["skip"])
            print(f"wrote _program.research version {rec['version']} (skipped: {c['skip']}), "
                  f"{research_write.research_path(ws).relative_to(ws.root)}")  # fmt: skip
            return 0
        if args.answer:
            answer, err = _read_answer(args.answer)
            if err is not None:
                print(f"rc64 ai research write: refused: {err}", file=sys.stderr)
                return REFUSED
        else:
            stored = answers.lookup(c["store"], c["key"])
            mode = answers.mode()
            if stored is None:
                print(
                    f"rc64 ai research write: no recorded answer for the current brief "
                    f"({c['key']}, mode {mode}); a replay never calls a model or the web",
                    file=sys.stderr,
                )
                return REPLAY_MISS if mode == "replay" else MISS
            if stored["outcome"] != "accepted":
                print(f"rc64 ai research write: the stored answer was {stored['outcome']}",
                      file=sys.stderr)  # fmt: skip
                return REFUSED
            answer = stored["answer"]
            calls.append(
                calls.log_path(ws.root),
                calls.entry(research_packet.TASK, research_packet.SUBJECT, run=args.run,
                            key=c["key"], tier=stored["tier"], model=stored["model"],
                            effort=stored["effort"], outcome="accepted",
                            source="replay" if mode == "replay" else "cache"),
            )  # fmt: skip
        new = research_write.write(ws, answer, c["key"])
        packet_archive.save(ws.root, c["key"], c["brief"])
    except research_write.ResearchError as exc:
        for f in exc.findings:
            print(f.text())
        print(f"rc64 ai research write: refused: {exc}", file=sys.stderr)
        return REFUSED
    except (WorkspaceError, answers.AnswerError, OSError) as exc:
        print(f"rc64 ai research write: {exc}", file=sys.stderr)
        return 2
    print(
        f"wrote _program.research version {new['version']} (draft, match "
        f"{new['match']['status']}, {len(new['items'])} items, {len(new['sources'])} sources), "
        f"{research_write.research_path(ws).relative_to(ws.root)}"
    )
    return 0


def cmd_add(args: argparse.Namespace) -> int:
    """Scores, the music's credits and the archive's page for a program whose research is done:
    checked, logged and written by themselves."""
    from rc64.ai import (  # noqa: PLC0415
        archive,
        calls,
        music,
        research,
        research_packet,
        research_write,
        scores,
        transcripts,
    )

    try:
        ws = _ws(args.workspace)
        answer, err = _read_answer(args.answer)
        got = answer if isinstance(answer, dict) else {}
        if err is not None or not got or set(got) - set(research.MORE):
            why = err or "an object with one or more of `scores`, `music` and `archive`"
            print(f"rc64 ai research add: refused: {why}", file=sys.stderr)
            return REFUSED
        ov = research_packet.overview(ws)
        match = ((research_write.current(ws) or {}).get("match") or {}).get("status")
        found = scores.check(got["scores"], ov, match) if "scores" in got else []
        found += music.check(got["music"], ov, match) if "music" in got else []
        found += archive.check(got["archive"], ov, match) if "archive" in got else []
        if args.agent:
            use = transcripts.usage(transcripts.find_agent(args.agent))
            calls.append(calls.log_path(ws.root), calls.entry(
                "research-add", research_packet.SUBJECT, run=args.run,
                model=next(iter(use["models"]), None), tokens=use["tokens"],
                outcome="refused" if found else "accepted", source="live",
                agent=args.agent))  # fmt: skip
    except (WorkspaceError, OSError, transcripts.TranscriptError) as exc:
        print(f"rc64 ai research add: {exc}", file=sys.stderr)
        return 2
    for f in found:
        print(f.text())
    if found:
        return REFUSED
    if "scores" in got:
        scores.write(ws, got["scores"])
    if "music" in got:
        music.write(ws, got["music"])
    if "archive" in got:
        archive.write(ws, got["archive"])
    program = ws.semantics().get("_program", {})
    print("the README says:")
    print("\n".join([x for x in said(program) if x]) or "nothing")
    return 0


def said(program: dict[str, Any]) -> list[str]:
    """The README's lines on what was recorded beside the research."""
    from rc64.ai import archive, music, scores  # noqa: PLC0415

    return [*scores.lines(program), *music.lines(program), *archive.lines(program)]


def summary(rec: dict[str, Any]) -> list[str]:
    head = f"research version {rec['version']} ({rec['status']}, {len(rec['history'])} earlier)"
    if rec["status"] == "skipped":
        return [head, f"skipped: {rec['reason']}"]
    per: dict[str, int] = {}
    for it in rec["items"]:
        per[it["section"]] = per.get(it["section"], 0) + 1
    return [
        head,
        f"basis {rec['basis']}, subject {rec['subject']['title']!r}, searched {rec['searched']}",
        f"match {rec['match']['status']}: {rec['match']['note']}",
        f"items {len(rec['items'])}: " + (", ".join(f"{k} {v}" for k, v in per.items()) or "none"),
        f"sources {len(rec['sources'])}, queries {len(rec['queries'])}",
    ]


def cmd_show(args: argparse.Namespace) -> int:
    from rc64.ai import research_write  # noqa: PLC0415

    try:
        rec = research_write.current(_ws(args.workspace))
    except WorkspaceError as exc:
        print(f"rc64 ai research show: {exc}", file=sys.stderr)
        return 2
    if rec is None:
        print("no research yet: run /re-research (rc64 ai research packet)")
        return 1
    print(json.dumps(rec, indent=1, ensure_ascii=False) if args.json else "\n".join(summary(rec)))
    if not args.json:
        program = _ws(args.workspace).semantics().get("_program", {})
        for x in said(program):
            print(x) if x else None
    return 0


def add(s: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    rs = s.add_parser(
        "research",
        help="the web research pass: brief, checks, recorded answers, records (no calls)",
        description="The deterministic side of the /re-research skill.",
    )
    sub = rs.add_subparsers(dest="research_command", metavar="command")

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("workspace", nargs="?")
        p.add_argument("--store", help="answer store (default .rc64/ai/answers.jsonl)")
        p.add_argument("--tiers", metavar="FILE", help="another tier file")

    p = sub.add_parser("packet", help="write the search brief; key, hit, ask or skip, tier")
    common(p)
    p.add_argument("--out", metavar="FILE", help="default .rc64/ai/research/brief.txt")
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
    p = sub.add_parser("write", help="write the records from an answer, the store, or a skip")
    common(p)
    p.add_argument("--answer", metavar="FILE", help="default: the stored answer for the brief")
    p.add_argument("--run")
    p.set_defaults(func=cmd_write)
    p = sub.add_parser("add", help="add review scores, the music's credits or the archive's page "
                       "to research that is done, from a file with "
                       '{"scores": [...], "music": {...}, "archive": {...}}')  # fmt: skip
    p.add_argument("workspace", nargs="?")
    p.add_argument("--answer", required=True, metavar="FILE")
    p.add_argument("--agent", help="the subagent id (tokens from its transcript)")
    p.add_argument("--run")
    p.set_defaults(func=cmd_add)
    p = sub.add_parser("show", help="the current research record")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_show)

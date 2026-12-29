"""`rc64 ai publish`: the deterministic side of the editor's call.

`packet` writes the packet and its pictures and says whether the store holds an answer for it (also
one given on an earlier packet that still passes every check: it is kept, no call); `check` runs
the free checks; `record` stores one attempt and moves the ladder; `write` writes
`_program.publish` from an answer file or the store; `show` prints the record. No model calls;
`rc64 publish` makes the release.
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
WHY_CARRIED = "the packet moved; the answer passes every check on it"


def _ws(arg: str | None) -> Workspace:
    return Workspace.find(Path(arg) if arg else Path.cwd())


def _context(args: argparse.Namespace) -> dict[str, Any]:
    from rc64.ai import answers, plan  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415
    from rc64.publish import editor  # noqa: PLC0415

    ws = _ws(args.workspace)
    facts = Facts.load(ws)
    desk = editor.Desk(ws, facts)
    text = desk.packet()
    key = answers.key(editor.TASK, text, editor.PROMPT_VERSION)
    store = answers.Store(answers.store_path(ws.root, getattr(args, "store", None)))
    cfg = plan.load_tiers(Path(args.tiers) if getattr(args, "tiers", None) else None)
    rows = plan.build(ws, cfg, ["publish"], facts, {(editor.TASK, editor.SUBJECT): key})
    if not rows:
        raise WorkspaceError("no publish task: write the docs first (/re-docs)")
    return {"ws": ws, "facts": facts, "desk": desk, "packet": text, "key": key, "store": store,
            "cfg": cfg, "task": rows[0]}  # fmt: skip


def _stored(c: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
    """The answer for this packet and whether it was given on an earlier one. A picture's id holds
    its hash, so an answer that passes is about the pictures the packet offers now."""
    from rc64.ai import answers  # noqa: PLC0415
    from rc64.publish import editor  # noqa: PLC0415

    rec = answers.lookup(c["store"], c["key"])
    if answers.mode() == "refresh":
        return None, False
    if rec is not None and rec["source"] == "carried" \
            and not editor.chose(rec["answer"], c["desk"]):  # fmt: skip
        rec = None
    if rec is not None and (rec["outcome"] != "accepted"
                            or not editor.check(rec["answer"], c["desk"])):  # fmt: skip
        return rec, False
    for old in reversed(c["store"].records()):
        if old["task"] == editor.TASK and old["outcome"] == "accepted" \
                and old["prompt_version"] == editor.PROMPT_VERSION:  # fmt: skip
            fits = not editor.check(old["answer"], c["desk"]) and editor.chose(
                old["answer"], c["desk"]
            )
            return (old, True) if fits else (None, False)
    return None, False


def _read(path: str) -> tuple[Any, str | None]:
    text = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    try:
        return json.loads(text), None
    except json.JSONDecodeError as exc:
        return text, f"not JSON: {exc.msg} at line {exc.lineno}"


def _findings(desk: Any, answer: Any, err: str | None) -> list[Any]:
    from rc64.ai.overview import Finding  # noqa: PLC0415
    from rc64.publish import editor  # noqa: PLC0415

    return [Finding("schema", "answer", err)] if err else editor.check(answer, desk)


def _keep(c: dict[str, Any], old: dict[str, Any]) -> None:
    """Store an earlier packet's answer under today's key, marked as carried."""
    from rc64.ai import answers, packet_archive  # noqa: PLC0415
    from rc64.publish import editor  # noqa: PLC0415

    rec = answers.make(
        editor.TASK, editor.SUBJECT, c["packet"], old["answer"],
        prompt_version=editor.PROMPT_VERSION, actions=[["ai", "publish", "write"]],
        model=old["model"], tier=old["tier"], effort=old["effort"], outcome="accepted",
        source="carried",
    )  # fmt: skip
    rec["carried"] = {"from": old["key"], "decision": "carry", "reasons": [WHY_CARRIED]}
    c["store"].put(rec, c["packet"])
    packet_archive.save(c["ws"].root, c["key"], c["packet"])


def cmd_packet(args: argparse.Namespace) -> int:
    from rc64.ai import answers  # noqa: PLC0415
    from rc64.publish import editor  # noqa: PLC0415

    try:
        c = _context(args)
        mode = answers.mode()
        got, carried = _stored(c)
        hit = got is not None
    except (WorkspaceError, answers.AnswerError) as exc:
        print(f"rc64 ai publish packet: {exc}", file=sys.stderr)
        return 2
    out = Path(args.out) if args.out else c["ws"].dir / "ai" / "publish" / "packet.txt"
    editor.put_files(out, c["desk"], c["packet"])
    t = c["task"]
    info = {
        "packet": str(out), "answer_file": str(out.with_name("answer.json")),
        "pictures": len(c["desk"].pictures()), "chars": len(c["packet"]), 
        "key": c["key"], "prompt_version": editor.PROMPT_VERSION,
        "answer": "hit" if hit else "ask", "mode": mode, "carried": carried,
        **{k: t[k] for k in ("tier", "model", "agent_model", "effort", "agent", "attempts_left",
                             "state")},
    }  # fmt: skip
    if args.json:
        print(json.dumps(info, indent=1))
    else:
        print(f"packet {out} ({info['chars']:,} chars)")
        print(f"key {info['key']} ({editor.PROMPT_VERSION}): {info['answer']} (mode {mode})")
        print(f"task publish program: {t['tier']} ({t['model']}, agent model {t['agent_model']}, "
              f"effort {t['effort']}), {t['attempts_left']} attempt(s) left, "
              f"{t['state']}")  # fmt: skip
    if not hit and mode == "replay":
        print("rc64 ai publish packet: replay mode and no recorded answer", file=sys.stderr)
        return REPLAY_MISS
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    from rc64.facts import Facts  # noqa: PLC0415
    from rc64.publish import editor  # noqa: PLC0415

    try:
        ws = _ws(args.workspace)
        answer, err = _read(args.answer)
        found = _findings(editor.Desk(ws, Facts.load(ws)), answer, err)
    except (WorkspaceError, OSError) as exc:
        print(f"rc64 ai publish check: {exc}", file=sys.stderr)
        return 2
    for f in found:
        print(f.text())
    print("ok: every check passes" if not found else f"refused: {len(found)} finding(s)")
    return REFUSED if found else 0


def cmd_record(args: argparse.Namespace) -> int:
    from rc64.ai import answers, calls, tiers, transcripts  # noqa: PLC0415
    from rc64.publish import editor  # noqa: PLC0415

    try:
        c = _context(args)
        answer, err = _read(args.answer)
        found = _findings(c["desk"], answer, err)
        outcome = args.outcome or ("refused" if found else "accepted")
        tokens = json.loads(args.tokens) if args.tokens else None
        if tokens is None and args.agent:
            tokens = transcripts.usage(transcripts.find_agent(args.agent))["tokens"]
        task = c["task"]
        events = tiers.task_events(c["ws"].root, task["kind"], task["subject"], c["key"])
        lad = tiers.fold(c["cfg"], task["base_tier"], events)
        tier = c["cfg"].by_name[lad.tier]
        rec = answers.make(
            editor.TASK, editor.SUBJECT, c["packet"], answer, prompt_version=editor.PROMPT_VERSION,
            actions=[["ai", "publish", "write"]] if outcome == "accepted" else [],
            model=tier.model_id, tier=tier.name, effort=tier.effort, tokens=tokens,
            outcome=outcome,
        )  # fmt: skip
        evidence = "; ".join(f.text() for f in found[:6]) or None
        ev, lad = tiers.attempt(c["cfg"], c["ws"].root, task, events, outcome,
                                evidence=evidence, run=args.run, key=c["key"])  # fmt: skip
        c["store"].put(rec, c["packet"])
        from rc64.ai import packet_archive  # noqa: PLC0415

        packet_archive.save(c["ws"].root, c["key"], c["packet"])
        calls.append(calls.log_path(c["ws"].root),
                     calls.entry(editor.TASK, editor.SUBJECT, run=args.run, key=c["key"],
                                 tier=ev["tier"], model=ev["model"], effort=ev["effort"],
                                 tokens=tokens, outcome=outcome, source="live",
                                 agent=args.agent))  # fmt: skip
    except (tiers.TierError, answers.AnswerError, transcripts.TranscriptError) as exc:
        print(f"rc64 ai publish record: refused: {exc}", file=sys.stderr)
        return REFUSED
    except (WorkspaceError, OSError, json.JSONDecodeError) as exc:
        print(f"rc64 ai publish record: {exc}", file=sys.stderr)
        return 2
    for f in found:
        print(f.text())
    print(f"recorded {outcome} at {ev['tier']} ({ev['model']} {ev['effort']}) under {c['key']}; "
          f"task {lad.state.replace('_', ' ')}")  # fmt: skip
    return 0 if outcome == "accepted" else REFUSED


def cmd_write(args: argparse.Namespace) -> int:  # noqa: PLR0911
    from rc64.ai import answers, calls  # noqa: PLC0415
    from rc64.publish import editor  # noqa: PLC0415

    try:
        c = _context(args)
        if args.answer:
            answer, err = _read(args.answer)
            if err is not None:
                print(f"rc64 ai publish write: refused: {err}", file=sys.stderr)
                return REFUSED
        else:
            rec, carried = _stored(c)
            mode = answers.mode()
            if rec is None:
                print(f"rc64 ai publish write: no recorded answer for the current packet "
                      f"({c['key']}, mode {mode}); a replay never calls a model",
                      file=sys.stderr)  # fmt: skip
                return REPLAY_MISS if mode == "replay" else MISS
            if rec["outcome"] != "accepted":
                print(f"rc64 ai publish write: the stored answer was {rec['outcome']}",
                      file=sys.stderr)  # fmt: skip
                return REFUSED
            answer = rec["answer"]
            if carried and mode != "replay":
                _keep(c, rec)
            calls.append(calls.log_path(c["ws"].root),
                         calls.entry(editor.TASK, editor.SUBJECT, run=args.run, key=c["key"],
                                     tier=rec["tier"], model=rec["model"], effort=rec["effort"],
                                     outcome="accepted",
                                     source="replay" if mode == "replay" else "carried" if carried
                                     else "cache"))  # fmt: skip
        new = editor.write(c["ws"], answer, c["key"], c["facts"], c["desk"])
    except editor.EditorError as exc:
        for f in exc.findings:
            print(f.text())
        print(f"rc64 ai publish write: refused: {exc}", file=sys.stderr)
        return REFUSED
    except (WorkspaceError, answers.AnswerError, OSError) as exc:
        print(f"rc64 ai publish write: {exc}", file=sys.stderr)
        return 2
    left = sum(r["use"] == "leave" for r in new["resources"])
    print(f"wrote _program.publish version {new['version']}: {len(new['opening'])} paragraph(s), "
          f"{len(new['controls'])} control(s), {len(new['screens'])} screenshot(s), "
          f"{len(new['resources']) - left} sheet(s), {left} left out; `rc64 publish` makes the "
          "release")  # fmt: skip
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    from rc64.publish import editor  # noqa: PLC0415

    try:
        rec = editor.current(_ws(args.workspace))
    except WorkspaceError as exc:
        print(f"rc64 ai publish show: {exc}", file=sys.stderr)
        return 2
    if rec is None:
        print("no record yet: run /re-publish (rc64 ai publish packet)")
        return 1
    print(
        json.dumps({k: v for k, v in rec.items() if k != "history"}, indent=1, ensure_ascii=False)
    )
    return 0


def add(s: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    pu = s.add_parser(
        "publish",
        help="a release's opening, controls and captions: packet, checks, records",
        description="The deterministic side of the release editor's call.",
    )
    sub = pu.add_subparsers(dest="publish_command", metavar="command")

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("workspace", nargs="?")
        p.add_argument("--store", help="answer store (default .rc64/ai/answers.jsonl)")
        p.add_argument("--tiers", metavar="FILE", help="another tier file")

    p = sub.add_parser("packet", help="write the packet and its pictures; key, hit or ask, tier")
    common(p)
    p.add_argument("--out", metavar="FILE", help="default .rc64/ai/publish/packet.txt")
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
    p = sub.add_parser("write", help="write the record from an answer, or from the store")
    common(p)
    p.add_argument("--answer", metavar="FILE")
    p.add_argument("--run")
    p.set_defaults(func=cmd_write)
    p = sub.add_parser("show", help="the current record (JSON)")
    p.add_argument("workspace", nargs="?")
    p.set_defaults(func=cmd_show)

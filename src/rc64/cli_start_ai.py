"""`rc64 ai start`: the deterministic side of the `/re-start` skill.

`packet` writes the question for the screen the path stands at and says `ask`, or `done` when
nothing is left to ask (the free rule, a stored answer or the fallback settles it); answers the
store already holds are played on the way. `check` runs the free checks, `record` stores one
attempt, moves the ladder and plays an accepted answer, `write` proves the start and makes the
workspace. Nothing here calls a model.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from rc64.cli_overview import MISS, REFUSED, REPLAY_MISS, _read_answer, _ws
from rc64.store.workspace import WorkspaceError


def _open(args: argparse.Namespace) -> Any:
    from rc64.start import search  # noqa: PLC0415

    s = search.Search(_ws(args.workspace))
    s.decide()
    s.save()
    return s


def _question(s: Any, args: argparse.Namespace | None = None) -> dict[str, Any]:
    from rc64.ai import answers, plan, start_idle, start_packet  # noqa: PLC0415

    text = start_idle.build(s) if start_idle.open_for(s) else start_packet.build(s)
    key = answers.key(start_packet.TASK, text, start_packet.PROMPT_VERSION)
    tiers, given = getattr(args, "tiers", None), getattr(args, "store", None)
    cfg = plan.load_tiers(Path(tiers) if tiers else None)
    return {"packet": text, "key": key, "cfg": cfg, "task": start_packet.task(cfg, s, key),
            "store": answers.Store(answers.store_path(s.ws.root, given))}  # fmt: skip


def _settled(s: Any) -> bool:
    """Nothing is left to ask a model."""
    from rc64.ai import start_idle  # noqa: PLC0415

    if start_idle.open_for(s):
        return False
    return bool(
        s.decide()["rule"] != "ask" or s.state["final"] is not None or s.given() is not None
        or len(s.state["failed"]) >= 2
    )  # fmt: skip


def advance(s: Any, run: str | None, args: argparse.Namespace | None = None) -> bool:
    """Play every accepted answer the store holds for the questions met; True when any was."""
    from rc64.ai import answers, calls, start_packet  # noqa: PLC0415

    moved = False
    while not _settled(s):
        q = _question(s, args)
        rec = start_packet.stored(s, q["store"], q["key"])
        if rec is None or rec["outcome"] != "accepted" or _findings(s, rec["answer"], None):
            break
        source = "replay" if answers.mode() == "replay" else "cache"
        calls.append(
            calls.log_path(s.ws.root),
            calls.entry(start_packet.TASK, start_packet.SUBJECT, run=run, key=q["key"],
                        tier=rec["tier"], model=rec["model"], effort=rec["effort"],
                        source=source),
        )  # fmt: skip
        _take(s, rec["answer"])
        moved = True
    return moved


def _take(s: Any, answer: dict[str, Any]) -> None:
    if answer["do"] == "idle":
        s.tell(answer)
    else:
        s.add(answer)


def cmd_packet(args: argparse.Namespace) -> int:
    from rc64.ai import answers, packet_files, start_idle, start_packet  # noqa: PLC0415
    from rc64.start import search  # noqa: PLC0415

    try:
        s = _open(args)
        advance(s, args.run, args)
        mode = answers.mode()
        if _settled(s):
            info: dict[str, Any] = {"answer": "done", "rule": s.decide()["rule"],
                                    "next": "rc64 ai start write"}  # fmt: skip
        else:
            q = _question(s, args)
            out = Path(args.out) if args.out else s.dir / "packet.txt"
            parts = packet_files.write_parts(out, q["packet"])
            t = q["task"]
            info = {
                "answer": "ask", "packet": str(out), "packet_parts": [str(p) for p in parts],
                "answer_file": str(s.dir / "answer.json"), "chars": len(q["packet"]),
                "key": q["key"], "prompt_version": start_packet.PROMPT_VERSION, "mode": mode,
                **{k: t[k] for k in ("tier", "model", "agent_model", "effort", "agent",
                                     "attempts_left", "state", "reasons")},
                "view": (start_idle if start_idle.open_for(s) else start_packet).view_list(s),
            }  # fmt: skip
    except (WorkspaceError, answers.AnswerError, search.SearchError, search.PathError) as exc:
        print(f"rc64 ai start packet: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(info, indent=1))
    elif info["answer"] == "done":
        print(f"done: nothing to ask (rule {info['rule']}); run `{info['next']}`")
    else:
        print(f"packet {info['packet']} ({info['chars']:,} chars), key {info['key']}: ask")
        print(f"task start program: {info['tier']} (agent model {info['agent_model']}, effort "
              f"{info['effort']}), {info['attempts_left']} attempt(s) left, "
              f"{info['state']}")  # fmt: skip
        print("view: " + " ".join(info["view"]))
    if info["answer"] == "ask" and mode == "replay":
        print("rc64 ai start packet: replay mode and no recorded answer", file=sys.stderr)
        return REPLAY_MISS
    return 0


def _findings(s: Any, answer: Any, err: str | None) -> list[Any]:
    from rc64.ai import start_check, start_idle  # noqa: PLC0415
    from rc64.ai.overview import Finding  # noqa: PLC0415

    if err:
        return [Finding("schema", "answer", err)]
    return list((start_idle if start_idle.open_for(s) else start_check).check(answer, s))


def cmd_check(args: argparse.Namespace) -> int:
    from rc64.start import search  # noqa: PLC0415

    try:
        found = _findings(_open(args), *_read_answer(args.answer))
    except (WorkspaceError, OSError, search.SearchError, search.PathError) as exc:
        print(f"rc64 ai start check: {exc}", file=sys.stderr)
        return 2
    for f in found:
        print(f.text())
    print("ok: every check passes" if not found else f"refused: {len(found)} finding(s)")
    return REFUSED if found else 0


def cmd_record(args: argparse.Namespace) -> int:
    from rc64.ai import answers, calls, packet_archive, start_idle, start_packet, tiers, transcripts  # noqa: PLC0415, I001, E501

    try:
        s = _open(args)
        if _settled(s):
            print("rc64 ai start record: nothing is asked (run `rc64 ai start write`)",
                  file=sys.stderr)  # fmt: skip
            return REFUSED
        q = _question(s, args)
        answer, err = _read_answer(args.answer)
        found = _findings(s, answer, err)
        outcome = args.outcome or ("refused" if found else "accepted")
        tokens = json.loads(args.tokens) if args.tokens else None
        if tokens is None and args.agent:
            tokens = transcripts.usage(transcripts.find_agent(args.agent))["tokens"]
        t, cfg = q["task"], q["cfg"]
        tier = cfg.by_name[t["tier"]]
        rec = answers.make(
            start_packet.TASK, start_packet.SUBJECT, q["packet"], answer,
            prompt_version=start_packet.PROMPT_VERSION, model=tier.model_id, tier=tier.name,
            effort=tier.effort, tokens=tokens, outcome=outcome,
        )  # fmt: skip
        ev, lad = tiers.attempt(
            cfg, s.ws.root, {k: v for k, v in t.items() if k != "events"}, t["events"], outcome,
            evidence="; ".join(f.text() for f in found[:6]) or None, run=args.run, key=q["key"],
            # (still asked though done: today's checks refuse the answer accepted before)
            reopen=t["state"] == "done",
        )  # fmt: skip
        rec["path_key"] = start_packet.path_key(s)
        q["store"].put(rec, q["packet"])
        packet_archive.save(s.ws.root, q["key"], q["packet"])
        calls.append(
            calls.log_path(s.ws.root),
            calls.entry(start_packet.TASK, start_packet.SUBJECT, run=args.run, key=q["key"],
                        tier=ev["tier"], model=ev["model"], effort=ev["effort"], tokens=tokens,
                        outcome=outcome, agent=args.agent),
        )  # fmt: skip
        closing = start_idle.open_for(s)
        if outcome == "accepted":
            _take(s, answer)
        elif closing and lad.state == "given_up":
            s.tell({"do": "idle", "what": "other", "cites": [],
                    "says": "No answer passed the checks: only the facts are told."})  # fmt: skip
    except (tiers.TierError, answers.AnswerError, transcripts.TranscriptError) as exc:
        print(f"rc64 ai start record: refused: {exc}", file=sys.stderr)
        return REFUSED
    except (WorkspaceError, OSError, ValueError) as exc:
        print(f"rc64 ai start record: {exc}", file=sys.stderr)
        return 2
    for f in found:
        print(f.text())
    print(f"recorded {outcome} at {ev['tier']} ({ev['model']} {ev['effort']}); task "
          f"{lad.state.replace('_', ' ')}")  # fmt: skip
    if outcome == "accepted":
        done = _settled(s)
        at = f"rc64 ai start packet (the path stands at {s.route.rests[-1]['id']} now)"
        print("next: " + ("rc64 ai start write" if done else at))
    return 0 if outcome == "accepted" else REFUSED


def cmd_write(args: argparse.Namespace) -> int:
    from rc64.ai import answers  # noqa: PLC0415
    from rc64.start import finish, search, write  # noqa: PLC0415

    try:
        s = _open(args)
        if write.named(s.ws):
            print("rc64 ai start write: this workspace holds names already", file=sys.stderr)
            return REFUSED
        advance(s, args.run, args)
        rc = finish.finish(s, print)
        while rc in (finish.ASK_AGAIN, finish.NEEDS_IDLE) and advance(s, args.run, args):
            rc = finish.finish(s, print)
    except (WorkspaceError, answers.AnswerError, search.SearchError, search.PathError) as exc:
        print(f"rc64 ai start write: {exc}", file=sys.stderr)
        return 2
    if rc == finish.NEEDS_MODEL:
        print("rc64 ai start write: a question is open (rc64 ai start packet)", file=sys.stderr)
        return REPLAY_MISS if answers.mode() == "replay" else MISS
    if rc == finish.NEEDS_IDLE:
        print("the start is proven; one question is left, what the program does on its own: "
              "rc64 ai start packet")  # fmt: skip
        return REPLAY_MISS if answers.mode() == "replay" else rc
    if rc == finish.ASK_AGAIN:
        print("the question goes back once, with what the proof saw: rc64 ai start packet")
    return rc


def cmd_show(args: argparse.Namespace) -> int:
    from rc64 import cli_start  # noqa: PLC0415

    ws = _ws(args.workspace)
    return cli_start._show(ws, ws.semantics().get("_program", {}).get("start"), args.json)


def add(s: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    st = s.add_parser(
        "start",
        help="where the real program starts: packet, checks, recorded answers, the proven "
        "workspace (no model calls)",
        description="The deterministic side of the /re-start skill.",
    )
    sub = st.add_subparsers(dest="start_command", metavar="command")
    p = sub.add_parser("packet", help="the question for the screen the path stands at; `ask` or "
                       "`done`")  # fmt: skip
    p.add_argument("--out", metavar="FILE", help="default .rc64/start/packet.txt")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_packet)
    p = sub.add_parser("check", help="the free checks on an answer (exit 1 refused)")
    p.add_argument("--answer", required=True, metavar="FILE", help="the answer JSON (- = stdin)")
    p.set_defaults(func=cmd_check)
    p = sub.add_parser("record", help="store one attempt's answer and play it on the path")
    p.add_argument("--answer", required=True, metavar="FILE")
    p.add_argument("--agent", help="the subagent id (tokens from its transcript)")
    p.add_argument("--tokens", help='JSON {"input":..,"output":..,"cache_read":..}')
    p.add_argument("--outcome", choices=("error", "unknown"), help="when no usable answer came")
    p.set_defaults(func=cmd_record)
    p = sub.add_parser("write", help="prove the start and make the workspace from it (exit 12: "
                       "the proof failed, ask again)")  # fmt: skip
    p.set_defaults(func=cmd_write)
    p = sub.add_parser("show", help="the result")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_show)
    for q in sub.choices.values():
        q.add_argument("workspace", nargs="?")
        q.add_argument("--store", help="answer store (default .rc64/ai/answers.jsonl)")
        q.add_argument("--tiers", metavar="FILE", help="another tier file")
        q.add_argument("--run", help="run id for the call log")

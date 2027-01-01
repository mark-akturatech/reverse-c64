"""`rc64 ai values`: the deterministic side of the call that names a program's numbers.

`packet` writes the packet and says whether the store holds an answer for it; `check` runs the free
checks; `record` stores one attempt and moves the ladder; `write` writes `_program.values` from an
answer file or the store, and the next build shows it; `show` prints the groups. No model calls.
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
ACTIONS = [["ai", "values", "write"]]


def _ws(arg: str | None) -> Workspace:
    return Workspace.find(Path(arg) if arg else Path.cwd())


def _desk(ws: Workspace) -> Any:
    from rc64.semantics import tables  # noqa: PLC0415
    from rc64.values.packet import Desk  # noqa: PLC0415

    return Desk.of(ws, tables.load(ws, moves=True))


def _context(args: argparse.Namespace) -> dict[str, Any]:
    from rc64.ai import answers, plan  # noqa: PLC0415
    from rc64.values import packet  # noqa: PLC0415

    ws = _ws(args.workspace)
    desk = _desk(ws)
    store = answers.Store(answers.store_path(ws.root, None))
    old = _carried(store, desk)
    text = desk.rest(old[1]) if old is not None else desk.packet()
    key = answers.key(packet.TASK, text, packet.PROMPT_VERSION)
    cfg = plan.load_tiers(None)
    rows = plan.build(ws, cfg, [packet.TASK], desk.facts, {(packet.TASK, packet.SUBJECT): key})
    if not rows:
        raise WorkspaceError("no values task: write the docs first (/re-docs)")
    return {"ws": ws, "desk": desk, "packet": text, "key": key, "cfg": cfg, "task": rows[0],
            "store": store, "carried": old and old[0]}  # fmt: skip


def _carried(store: Any, desk: Any) -> tuple[dict[str, Any], list[str]] | None:
    """The last accepted answer when nothing in it is wrong now and something is only missing,
    and what that is."""
    from rc64.ai import answers  # noqa: PLC0415
    from rc64.analyze.util import hx  # noqa: PLC0415
    from rc64.values import answer, drawn, packet, tunes  # noqa: PLC0415

    if answers.mode() == "refresh":
        return None
    for old in reversed(store.records()):
        if old["task"] == packet.TASK and old["outcome"] == "accepted":
            if not isinstance(old["answer"].get("kept"), list):
                return None
            got = answer.whole(old["answer"])
            found = answer.check(got, desk)
            if any(x.code != "not_answered" for x in found):
                return None
            music = tunes.missing(old["answer"], desk)
            shown = drawn.missing(old["answer"], desk.drawn)
            got = tunes.reopened(got, desk, music)
            got["kept"] = drawn.reopened(got["kept"], shown)
            return got, [*(x.text() for x in found),
                         *(f"{hx(a)} {desk.tunes[a][1]}: music in plain numbers" for a in music),
                         *(f"{hx(a)} {desk.drawn[a][1]}: a picture in plain bytes" for a in shown)
                         ]  # fmt: skip
    return None


def _stored(c: dict[str, Any]) -> dict[str, Any] | None:
    """The answer for this packet, or the last accepted one that still passes every check: its
    places are addresses, and each is compared with the byte there."""
    from rc64.ai import answers  # noqa: PLC0415
    from rc64.values import answer, drawn, packet, tunes  # noqa: PLC0415

    if answers.mode() == "refresh":
        return None
    rec: dict[str, Any] | None = answers.lookup(c["store"], c["key"])
    if rec is not None and rec["outcome"] == "accepted":
        return rec
    for old in reversed(c["store"].records()):
        if old["task"] == packet.TASK and old["outcome"] == "accepted" \
                and isinstance(old["answer"].get("kept"), list):  # fmt: skip
            if tunes.missing(old["answer"], c["desk"]) \
                    or drawn.missing(old["answer"], c["desk"].drawn):  # fmt: skip
                return None
            old = {**old, "answer": answer.whole(old["answer"])}
            return old if not answer.check(old["answer"], c["desk"]) else None
    return None


def _read(path: str) -> tuple[Any, list[Any]]:
    from rc64.ai.overview import Finding  # noqa: PLC0415

    try:
        return json.loads(Path(path).read_text(encoding="utf-8")), []
    except json.JSONDecodeError as exc:
        return None, [Finding("schema", "answer", f"not JSON: {exc.msg} at line {exc.lineno}")]


def cmd_packet(args: argparse.Namespace) -> int:
    from rc64.ai import answers  # noqa: PLC0415
    from rc64.values import packet  # noqa: PLC0415

    try:
        c = _context(args)
        hit = _stored(c) is not None
    except (WorkspaceError, answers.AnswerError) as exc:
        print(f"rc64 ai values packet: {exc}", file=sys.stderr)
        return 2
    out = c["ws"].dir / "ai" / "values" / "packet.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(c["packet"], encoding="utf-8")
    if c["carried"] is not None and not hit:
        text = json.dumps(c["carried"], indent=1, ensure_ascii=False) + "\n"
        out.with_name("answer.json").write_text(text, encoding="utf-8")
    t, d = c["task"], c["desk"]
    info = {
        "packet": str(out), "answer_file": str(out.with_name("answer.json")),
        "numbers": len(d.immediates), "asked": len(d.asked), "chars": len(c["packet"]),
        "only_rest": c["carried"] is not None and not hit,
        "key": c["key"], "prompt_version": packet.PROMPT_VERSION,
        "answer": "hit" if hit else "ask", "mode": answers.mode(),
        **{k: t[k] for k in ("tier", "model", "agent_model", "effort", "agent", "attempts_left",
                             "state")},
    }  # fmt: skip
    if args.json:
        print(json.dumps(info, indent=1))
    else:
        print(f"packet {out} ({info['chars']:,} chars, {info['numbers']} numbers in the code, "
              f"{info['asked']} cells asked about): {info['answer']}, {t['agent_model']} at "
              f"{t['effort']}")  # fmt: skip
    if not hit and answers.mode() == "replay":
        print("rc64 ai values packet: replay mode and no recorded answer", file=sys.stderr)
        return REPLAY_MISS
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    from rc64.values import answer as values  # noqa: PLC0415

    try:
        answer, found = _read(args.answer)
        desk = _desk(_ws(args.workspace))
        found = found or values.check(answer, desk)
    except (WorkspaceError, OSError) as exc:
        print(f"rc64 ai values check: {exc}", file=sys.stderr)
        return 2
    for f in found:
        print(f.text())
    if not found:
        _draw(desk, answer)
    print("ok: every check passes" if not found else f"refused: {len(found)} finding(s)")
    return REFUSED if found else 0


def _draw(desk: Any, answer: dict[str, Any]) -> None:
    from rc64.analyze.util import parse_hex  # noqa: PLC0415
    from rc64.render import shapes  # noqa: PLC0415
    from rc64.values import drawn, pictures, strips  # noqa: PLC0415

    ids = {parse_hex(o.data["start"]): o.id for o in desk.facts.of("object")}
    for p in answer["pictures"]:
        multi = shapes.mode(desk.facts, ids[parse_hex(p["at"])]) == shapes.MULTI
        print(f"{p['at']} {p['what']}:")
        for text in pictures.draw(desk.facts.image.read, p, multi):
            print(f"  |{text}")
    for p in answer["strips"]:
        s = parse_hex(p["at"])
        e, _name, wide, multi = desk.strips[s]
        print(f"{p['at']} {p['what']}:")
        for text in strips.draw(desk.facts.image.read, s, e, wide, multi, p):
            print(f"  |{text}")
    for p in answer["drawn"]:
        print(f"{p['at']} {p['what']}:")
        for text in drawn.draw(desk.facts.image.read, p):
            print(f"  |{text}")


def cmd_record(args: argparse.Namespace) -> int:
    from rc64.ai import answers, calls, packet_archive, tiers, transcripts  # noqa: PLC0415
    from rc64.values import answer as values  # noqa: PLC0415
    from rc64.values import packet  # noqa: PLC0415

    try:
        c = _context(args)
        answer, found = _read(args.answer)
        found = found or values.check(answer, c["desk"])
        outcome = "refused" if found else "accepted"
        tokens = transcripts.usage(transcripts.find_agent(args.agent))["tokens"] \
            if args.agent else None  # fmt: skip
        task, root = c["task"], c["ws"].root
        events = tiers.task_events(root, task["kind"], task["subject"], c["key"])
        tier = c["cfg"].by_name[tiers.fold(c["cfg"], task["base_tier"], events).tier]
        rec = answers.make(
            packet.TASK, packet.SUBJECT, c["packet"], answer, prompt_version=packet.PROMPT_VERSION,
            actions=[] if found else ACTIONS, model=tier.model_id, tier=tier.name,
            effort=tier.effort, tokens=tokens, outcome=outcome,
        )  # fmt: skip
        why = "; ".join(f.text() for f in found[:6]) or None
        ev, lad = tiers.attempt(c["cfg"], root, task, events, outcome, evidence=why, run=args.run,
                                key=c["key"])  # fmt: skip
        c["store"].put(rec, c["packet"])
        packet_archive.save(root, c["key"], c["packet"])
        calls.append(calls.log_path(root), calls.entry(
            packet.TASK, packet.SUBJECT, run=args.run, key=c["key"], tier=ev["tier"],
            model=ev["model"], effort=ev["effort"], tokens=tokens, outcome=outcome, source="live",
            agent=args.agent))  # fmt: skip
    except (tiers.TierError, answers.AnswerError, transcripts.TranscriptError) as exc:
        print(f"rc64 ai values record: refused: {exc}", file=sys.stderr)
        return REFUSED
    except (WorkspaceError, OSError) as exc:
        print(f"rc64 ai values record: {exc}", file=sys.stderr)
        return 2
    for f in found:
        print(f.text())
    print(f"recorded {outcome} at {ev['tier']} under {c['key']}; "
          f"task {lad.state.replace('_', ' ')}")  # fmt: skip
    return REFUSED if found else 0


def cmd_write(args: argparse.Namespace) -> int:
    from rc64.ai import answers, calls  # noqa: PLC0415
    from rc64.values import answer as values  # noqa: PLC0415
    from rc64.values import packet  # noqa: PLC0415

    try:
        c = _context(args)
        if args.answer:
            answer, found = _read(args.answer)
            found = found or values.check(answer, c["desk"])
            for f in found:
                print(f.text())
            if found:
                return REFUSED
        else:
            rec = _stored(c)
            if rec is None:
                print("rc64 ai values write: no recorded answer for this packet", file=sys.stderr)
                return REPLAY_MISS if answers.mode() == "replay" else MISS
            answer = rec["answer"]
            calls.append(calls.log_path(c["ws"].root), calls.entry(
                packet.TASK, packet.SUBJECT, run=args.run, key=c["key"], tier=rec["tier"],
                model=rec["model"], effort=rec["effort"], outcome="accepted",
                source="cache"))  # fmt: skip
        new = values.write(c["ws"], answer, c["key"])
    except (WorkspaceError, answers.AnswerError, OSError) as exc:
        print(f"rc64 ai values write: {exc}", file=sys.stderr)
        return 2
    gs = new["groups"]
    print(f"wrote _program.values version {new['version']}: {len(gs)} group(s), "
          f"{sum(len(g['names']) for g in gs)} name(s), {sum(len(g['uses']) for g in gs)} "
          "use(s) in the code; `rc64 build` shows them")  # fmt: skip
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    from rc64.values import answer as values  # noqa: PLC0415

    try:
        rec = values.current(_ws(args.workspace))
    except WorkspaceError as exc:
        print(f"rc64 ai values show: {exc}", file=sys.stderr)
        return 2
    if rec is None:
        print("no record yet: run /re-values (rc64 ai values packet)")
        return 1
    for g in rec["groups"]:
        print(f"{g['what']}: " + ", ".join(f"{n['name']} {n['value']}" for n in g["names"])
              + f" ({len(g['uses'])} uses, {len(g['bytes'])} tables)")  # fmt: skip
    return 0


def add(s: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    v = s.add_parser(
        "values",
        help="what a program's numbers stand for: packet, checks, records",
        description="The deterministic side of the call that names the numbers of a program.",
    )
    sub = v.add_subparsers(dest="values_command", metavar="command")

    def command(name: str, what: str, func: Any, *options: str) -> argparse.ArgumentParser:
        p: argparse.ArgumentParser = sub.add_parser(name, help=what)
        p.add_argument("workspace", nargs="?")
        for o in options:
            p.add_argument(f"--{o}")
        p.set_defaults(func=func)
        return p

    p = command("packet", "write the packet; key, hit or ask, tier", cmd_packet)
    p.add_argument("--json", action="store_true")
    for name, what, func, options in (
        ("check", "the free checks on an answer (exit 1 refused)", cmd_check, ()),
        ("record", "store one attempt's answer and move the ladder", cmd_record, ("agent", "run")),
    ):
        p = command(name, what, func, *options)
        p.add_argument("--answer", required=True, metavar="FILE")
    command("write", "write the record from an answer, or from the store", cmd_write, "answer",
            "run")  # fmt: skip
    command("show", "the groups and how often each is used", cmd_show)

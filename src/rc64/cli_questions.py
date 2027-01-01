"""`rc64 ai questions`: the open questions of a finished program and their answers' deterministic
side
(answer-questions; only in a run with `--deep`, before the deep rewrite).

`collect` lists every question with its places and what is closed already; `packet` builds the one
packet and says what is left: `ask`, `hit` (every answer left is in the store, or none is needed),
`written`, `moved` (all were answered; a later pass left new ones: they wait for `--again`),
`too_large` or `not_ready`. `check` runs the free checks on an answer file, `record` runs them
with the byte gate, stores the answers and writes them; `write` writes what the store holds;
`session` logs the session's tokens; `status` and `show` say how each question ended. No model
calls here.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from rc64.cli_deep import MISS, REFUSED, REPLAY_MISS, _answer, _say, _tier
from rc64.store.workspace import Workspace, WorkspaceError

AGENT = "question-answerer"
CALL = "answer-questions"


def _load(args: argparse.Namespace, packet: bool = True) -> dict[str, Any]:
    from rc64.ai import answers, question_packet, question_write, questions  # noqa: PLC0415

    ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
    s = question_write.scene(ws)
    items = questions.collect(s)
    closed = questions.closed(s, items)
    text = question_packet.build(s, items, closed) if packet else ""
    todo = [i for i in items if i.id not in closed]
    return {
        "ws": ws, "scene": s, "items": items, "closed": closed, "todo": todo, "packet": text,
        "keys": {i.id: answers.key(_task(i.id), text, question_packet.PROMPT_VERSION)
                 for i in todo} if packet else {},
        "key": answers.key(CALL, text, question_packet.PROMPT_VERSION),
        "store": answers.Store(answers.store_path(ws.root, args.store)),
    }  # fmt: skip


def _task(qid: str) -> str:
    return "question-" + qid.replace(":", "-")


def _stored(c: dict[str, Any], qid: str) -> dict[str, Any] | None:
    from rc64.ai import answers  # noqa: PLC0415

    rec = answers.lookup(c["store"], c["keys"][qid])
    return rec if rec is not None and rec["outcome"] == "accepted" else None


def _left(c: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
    """The questions with no written answer, and those of them the store answers."""
    from rc64.ai import question_write  # noqa: PLC0415

    ended = {q for a in question_write.given(c["ws"].semantics()) for q in a["questions"]}
    left = [i.id for i in c["todo"] if i.id not in ended]
    return left, {q: r for q in left if (r := _stored(c, q)) is not None}


def state(c: dict[str, Any], again: bool = False) -> tuple[str, list[str]]:
    """What is to do, and the questions to ask."""
    from rc64.semantics import layers  # noqa: PLC0415

    mine = (c["ws"].semantics().get("_program") or {}).get(layers.ANSWERS)
    left, stored = _left(c)
    if isinstance(mine, dict) and not left:
        return "written", []
    if isinstance(mine, dict) and mine.get("complete") and not again:
        return "moved", left
    if len(stored) == len(left):
        return "hit", []
    return "ask", [q for q in left if q not in stored]


def _error(what: str, exc: Exception) -> int:
    print(f"rc64 ai questions {what}: {exc}", file=sys.stderr)
    return 2


def cmd_collect(args: argparse.Namespace) -> int:
    from rc64.ai import deep, question_packet  # noqa: PLC0415

    try:
        c = _load(args, packet=False)
    except (WorkspaceError, deep.NotReady, OSError) as exc:
        return _error("collect", exc)
    items, closed = c["items"], c["closed"]
    if args.json:
        rows = [{"id": i.id, "question": i.text, "asked": i.asked, "closed": closed.get(i.id),
                 "places": [vars(p) for p in i.places]} for i in items]  # fmt: skip
        print(json.dumps({"questions": rows}, indent=1))
        return 0
    n = sum(len(i.places) for i in items)
    print(f"{len(items)} question(s) at {n} places: {sum(i.asked for i in items)} asked by a pass, "
          f"{sum(not i.asked for i in items)} texts that leave something open; {len(closed)} "
          "answered by a later record")  # fmt: skip
    print("\n".join(question_packet.question_lines(c["scene"], items, closed)))
    return 0


def cmd_packet(args: argparse.Namespace) -> int:
    from rc64.ai import answers, deep, deep_packet, packet_files, question_packet, tiers  # noqa: PLC0415

    try:
        cfg, tier = _tier(args)
        c = _load(args)
        mode = answers.mode()
    except deep.NotReady as exc:
        print(json.dumps({"answer": "not_ready", "why": str(exc)}) if args.json else str(exc))
        return 2
    except (WorkspaceError, tiers.TierError, answers.AnswerError, OSError) as exc:
        return _error("packet", exc)
    answer, ask = state(c, args.again)
    window, why = cfg.window(tier), None
    if window is None:
        return _error("packet", ValueError(f"tiers.json gives no `window` for {tier.model}"))
    now = ask[: question_packet.share(c["packet"], len(ask), window)]
    need = question_packet.needs(c["packet"], len(now))
    if answer == "ask" and not now:
        answer = "too_large"
        why = (f"the program needs about {need:,} tokens in one session and {tier.model_id} holds "
               f"{window:,}: it is not cut, so its questions are not answered")  # fmt: skip
    root = c["ws"].dir / "ai" / "questions"
    root.mkdir(parents=True, exist_ok=True)
    parts = [] if why else packet_files.write_parts(
        root / "packet.txt", c["packet"], deep_packet.READ_CHARS)  # fmt: skip
    if now and not why:
        (root / "left.txt").write_text("\n".join(now) + "\n", encoding="utf-8")
    info = {
        "answer": answer,
        "why": why,
        "mode": mode,
        "questions": len(c["items"]),
        "places": sum(len(i.places) for i in c["items"]),
        "closed": len(c["closed"]),
        "left": len(ask),
        "now": len(now),
        "left_file": str(root / "left.txt"),
        "packet_parts": [str(p) for p in parts],
        "answer_dir": str(root),
        "tokens_in": deep_packet.tokens(c["packet"]),
        "tokens_out": question_packet.output(len(now)),
        "needs": need,
        "window": window,
        "agent": AGENT,
        "tier": tier.name,
        "model": tier.model_id,
        "agent_model": tier.agent_model,
        "effort": tier.effort,
        "prompt_version": question_packet.PROMPT_VERSION,
    }
    if args.json:
        print(json.dumps(info, indent=1))
    else:
        print(f"{answer}" + (f": {why}" if why else ""))
        some = f", {len(now)} of them in this session" if len(now) < len(ask) else ""
        print(f"{info['questions']} question(s) at {info['places']} places, {info['closed']} "
              f"answered by a later record, {info['left']} to ask{some}")  # fmt: skip
        print(f"one session of {tier.model_id} at {tier.effort}: about {info['tokens_in']:,} "
              f"tokens to read, {info['tokens_out']:,} of answers; {need:,} of {window:,} with "
              "its work")  # fmt: skip
        for p in parts:
            print(f"packet {p}")
    return REPLAY_MISS if answer == "ask" and mode == "replay" else 0


def _checked(args: argparse.Namespace) -> tuple[dict[str, Any], list[dict[str, Any]], list[Any]]:
    """The file's answers and every free finding on them."""
    from rc64.ai import question_check, question_write  # noqa: PLC0415
    from rc64.ai.overview import Finding  # noqa: PLC0415

    c = _load(args)
    try:
        rows, found = question_check.answers_of(_answer(args.answer))
    except json.JSONDecodeError as exc:
        return c, [], [Finding("schema", "answer", f"not JSON: {exc.msg} at line {exc.lineno}")]
    if found:
        return c, rows, found
    s = c["scene"]
    every = question_write.with_new(question_write.given(c["ws"].semantics()), rows)
    old = [a for a in every if not any(a is x for x in rows)]
    found = question_check.check(s, c["todo"], rows, old, c["store"],
                                 lambda at: question_write.known_at(s, at))  # fmt: skip
    return c, rows, found


def cmd_check(args: argparse.Namespace) -> int:
    from rc64.ai import deep, question_write, rewrite  # noqa: PLC0415

    try:
        c, rows, found = _checked(args)
        if not found:
            every = question_write.with_new(question_write.given(c["ws"].semantics()), rows)
            sem, found = question_write.build(c["scene"], c["items"], c["closed"], every, c["key"])
            found = found or deep.gate(c["scene"], rewrite.Candidate(sem))
    except (WorkspaceError, deep.NotReady, OSError) as exc:
        return _error("check", exc)
    return _say(found)


def _wrote(rec: dict[str, Any]) -> str:
    ends = Counter(q["how"] for q in rec["questions"].values())
    return (
        f"{len(rec['questions'])} question(s) have an end ("
        + ", ".join(f"{k} {n}" for k, n in sorted(ends.items()))
        + f"); {len(rec['changed'])} subject(s) and {len(rec['before'])} page(s) changed"
    )


def cmd_record(args: argparse.Namespace) -> int:
    from rc64.ai import (  # noqa: PLC0415  # noqa: PLC0415
        answers,
        deep,
        packet_archive,
        question_packet,
        question_write,
        rewrite_write,
        tiers,
    )

    try:
        _cfg, tier = _tier(args)
        c, rows, found = _checked(args)
        if found:
            return _say(found)
        every = question_write.with_new(question_write.given(c["ws"].semantics()), rows)
        new = question_write.write(c["scene"], c["items"], c["closed"], every, c["key"])
        for a in rows:
            for q in a["questions"]:
                c["store"].put(
                    answers.make(
                        _task(q),
                        "program",
                        c["packet"],
                        a,
                        prompt_version=question_packet.PROMPT_VERSION,
                        actions=[["ai", "questions", "write"]],
                        model=tier.model_id,
                        tier=tier.name,
                        effort=tier.effort,
                    ),
                    c["packet"],
                )
        packet_archive.save(c["ws"].root, c["key"], c["packet"])
    except rewrite_write.RewriteError as exc:
        return _say(exc.findings)
    except (WorkspaceError, deep.NotReady, tiers.TierError, answers.AnswerError, OSError) as exc:
        return _error("record", exc)
    left, _stored_ = _left(c)
    print(
        f"written: {_wrote(new)}; {len(left)} left" + (f": {', '.join(left[:12])}" if left else "")
    )
    return 0


def cmd_write(args: argparse.Namespace) -> int:
    """Everything the store answers, written at once (and the record that nothing is open)."""
    from rc64.ai import answers, calls, deep, question_write, rewrite_write  # noqa: PLC0415

    try:
        c = _load(args)
        mode = answers.mode()
        left, stored = _left(c)
        new = {tuple(r["answer"]["questions"]): r for r in stored.values()}
        old = question_write.given(c["ws"].semantics())
        every = question_write.with_new(old, [r["answer"] for r in new.values()])
        rec = question_write.write(c["scene"], c["items"], c["closed"], every, c["key"])
        for r in new.values():
            calls.append(calls.log_path(c["ws"].root),
                         calls.entry(r["task"], "program", run=args.run, key=r["key"],
                                     tier=r["tier"], model=r["model"], effort=r["effort"],
                                     source="replay" if mode == "replay" else "cache"))  # fmt: skip
    except rewrite_write.RewriteError as exc:
        return _say(exc.findings)
    except (WorkspaceError, deep.NotReady, answers.AnswerError, OSError) as exc:
        return _error("write", exc)
    print(f"written: {_wrote(rec)}")
    miss = [q for q in left if q not in stored]
    if miss:
        print(f"rc64 ai questions write: {len(miss)} question(s) with no recorded answer for the "
              f"program as it stands: {', '.join(miss[:12])}", file=sys.stderr)  # fmt: skip
        return REPLAY_MISS if mode == "replay" else MISS
    print("next: rc64 analyze, rc64 build, rc64 docs, rc64 verify")
    return 0


def cmd_session(args: argparse.Namespace) -> int:
    """The session's tokens, once, and whether what it searched and fetched was allowed."""
    from rc64.ai import (  # noqa: PLC0415
        answers,
        calls,
        deny,
        question_check,
        research_packet,
        tiers,
        transcripts,  # noqa: PLC0415
    )
    from rc64.ai.overview import Finding  # noqa: PLC0415

    bad: list[Any] = []
    try:
        _cfg, tier = _tier(args)
        ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
        if args.tokens:
            tokens = json.loads(args.tokens)
        else:
            path = transcripts.find_agent(args.agent)
            tokens = transcripts.usage(path)["tokens"]
            ident = (research_packet.overview(ws) or {}).get("identification") or {}
            bad = question_check.bad_queries(ident, transcripts.searches(path), "WebSearch")
            pats = deny.load(ws.root)
            bad += [Finding("denied_source", u, f"under the denied {hit}")
                    for u in deny.fetched(path) if (hit := deny.denied(u, pats))]  # fmt: skip
        calls.append(calls.log_path(ws.root),
                     calls.entry(CALL, "program", run=args.run, tier=tier.name,
                                 model=tier.model_id, effort=tier.effort, tokens=tokens,
                                 outcome=args.outcome, agent=args.agent))  # fmt: skip
    except (WorkspaceError, tiers.TierError, answers.AnswerError, transcripts.TranscriptError,
            OSError, json.JSONDecodeError) as exc:  # fmt: skip
        return _error("session", exc)
    print(f"logged one call at {tier.name} ({tier.model_id} {tier.effort}): {json.dumps(tokens)}")
    for f in bad:
        print(f.text())
    return REFUSED if bad else 0


def cmd_status(args: argparse.Namespace) -> int:
    from rc64.ai import answers, deep, questions  # noqa: PLC0415

    try:
        c = _load(args)
    except (WorkspaceError, deep.NotReady, answers.AnswerError, OSError) as exc:
        return _error("status", exc)
    st, _ask = state(c)
    left, _s = _left(c)
    sem = c["ws"].semantics()
    ends = Counter(q["how"] for q in questions.answered(sem).values())
    info = {"state": st, "questions": len(c["items"]), "ended": dict(sorted(ends.items())),
            "left": left}  # fmt: skip
    if args.json:
        print(json.dumps(info, indent=1))
        return 0
    print(f"{st}: {len(c['items'])} question(s); ended: "
          + (", ".join(f"{k} {n}" for k, n in sorted(ends.items())) or "none")
          + f"; left: {len(left)}")  # fmt: skip
    for q in left:
        print(f"  {q}: {next(i.text for i in c['todo'] if i.id == q)[:150]}")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    """Every question with its answer and what proves it, for the owner."""
    from rc64.ai import questions  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415
    from rc64.semantics.shown import names_of  # noqa: PLC0415

    try:
        ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
        facts = Facts.load(ws)
    except (WorkspaceError, OSError) as exc:
        return _error("show", exc)
    got = questions.answered(facts.semantics)
    names = names_of(facts)
    out = ["# The program's questions and their answers", ""]
    for qid, q in got.items():
        out += [f"- {names.text(q['question'])}", f"  {q['how']}: {names.text(q['answer'])}"]
        out += [f"  why: {names.text(q['why'])}"] if q.get("why") else []
        out.append(f"  [{qid}; {', '.join(q['cites'])}]")
    if not got:
        print("no answers yet (rc64 pipeline run --deep, or /re-answer)")
        return 1
    if args.out:
        Path(args.out).write_text("\n".join(out) + "\n", encoding="utf-8")
        print(f"wrote {args.out}")
    else:
        print("\n".join(out))
    return 0


def add(s: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    q = s.add_parser("questions", help="every open question of the program and its answer: "
                     "collect, packet, check, record, write, session, status, show "
                     "(answer-questions)")  # fmt: skip
    qs = q.add_subparsers(dest="questions_cmd", required=True)

    def one(name: str, fn: Any, hlp: str, answer: bool = False) -> argparse.ArgumentParser:
        p: argparse.ArgumentParser = qs.add_parser(name, help=hlp)
        if answer:
            p.add_argument("answer", help="the answer file (- for stdin)")
        p.add_argument("workspace", nargs="?")
        p.add_argument("--store")
        p.add_argument("--tiers", metavar="FILE")
        p.add_argument("--tier", metavar="TIER", help="a tier, or MODEL:EFFORT, in place of the "
                       "`deep` setting of tiers.json")  # fmt: skip
        p.add_argument("--run")
        p.set_defaults(func=fn)
        return p

    p = one("collect", cmd_collect, "every question with its places, and what is closed already")
    p.add_argument("--json", action="store_true")
    p = one("packet", cmd_packet, "the one packet, its estimate and what is left")
    p.add_argument("--json", action="store_true")
    p.add_argument("--again", action="store_true", help="ask questions left since the others were "
                   "answered")  # fmt: skip
    one("check", cmd_check, "the free checks and the byte gate on an answer file", True)
    one("record", cmd_record, "check, store and write an answer file", True)
    one("write", cmd_write, "write what the store holds")
    p = one("session", cmd_session, "log the session's tokens, once")
    p.add_argument("--agent")
    p.add_argument("--tokens")
    p.add_argument("--outcome", choices=("accepted", "refused"), default="accepted")
    p = one("status", cmd_status, "how many questions have an end, and those left")
    p.add_argument("--json", action="store_true")
    p = one("show", cmd_show, "every question with its answer and proof")
    p.add_argument("--out", metavar="FILE")

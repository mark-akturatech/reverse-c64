"""`rc64 ai routines`: the routine pass's deterministic side.

`queue` lists the routines callee-first with their state; `packet` builds one routine's packet
and says whether the answer store already holds an answer for it; `check` runs the free checks;
`record` stores one model attempt (and the claim-verifier's verdict) under the packet's key and
moves the escalation ladder; `write` writes the records from an answer file or from the store (a
cache hit or a replay); `show` prints a routine's record. Nothing here calls a model or writes
facts.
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
VERIFY_TASK = "routine-verify"


def _ws(arg: str | None) -> Workspace:
    return Workspace.find(Path(arg) if arg else Path.cwd())


def task_dir(ws: Workspace, rid: str) -> Path:
    return ws.dir / "ai" / "routines" / rid.split("$")[-1]


def _context(args: argparse.Namespace) -> dict[str, Any]:
    """The workspace, facts, routine id, packet, key, store and the plan's task."""
    from rc64.ai import answers, plan, routine_packet  # noqa: PLC0415
    from rc64.analyze.util import hx, parse_hex  # noqa: PLC0415
    from rc64.semantics import rewritten  # noqa: PLC0415

    ws = _ws(args.workspace)
    facts = rewritten.load(ws)
    t = args.routine
    rid = t if t.startswith("r:") else f"r:{hx(parse_hex(t))}"
    full = routine_packet.build(ws, facts, rid)
    text = routine_packet.key_text(facts, rid, full)  # no brief, KB hashes
    key = answers.key(routine_packet.TASK, text, routine_packet.PROMPT_VERSION)
    store = answers.Store(answers.store_path(ws.root, getattr(args, "store", None)))
    cfg = plan.load_tiers(Path(args.tiers) if getattr(args, "tiers", None) else None)
    from rc64.ai import carry  # noqa: PLC0415

    won = carry.earned(store, routine_packet.TASK, rid, text)  # (a moved answer re-asked)
    rows = plan.build(ws, cfg, ["routine"], facts, {(routine_packet.TASK, rid): key}, won)
    task = next(r for r in rows if r["subject"] == rid)
    c = {"ws": ws, "facts": facts, "rid": rid, "packet": text, "full": full, "key": key,
         "brief": routine_packet.brief_version(facts.semantics),
         "overview": routine_packet.overview_version(facts.semantics), "store": store,
         "cfg": cfg, "task": task}  # fmt: skip
    if task["state"] == "done":
        from rc64.ai import tiers  # noqa: PLC0415

        events = tiers.task_events(ws.root, task["kind"], rid, key)
        if _stale_done(c, events):
            # a reopened series starts at the scored tier (what `record` will log), not at the
            # tier the done series ended on
            now = cfg.by_name[task["base_tier"]]
            c["task"] = {**task, **now.brief(), "state": "open", "attempts_left": now.attempts,
                         "attempts_made": 0, "reopened": True}  # fmt: skip
    return c


def _read(path: str) -> tuple[Any, str | None]:
    from rc64.ai import routines  # noqa: PLC0415

    text = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    return routines.read(text)


def _findings(c: dict[str, Any], answer: Any, err: str | None) -> list[Any]:
    from rc64.ai import code_labels, words  # noqa: PLC0415
    from rc64.ai.overview import Finding  # noqa: PLC0415

    if err is not None:
        return [Finding("schema", "answer", err)]
    return [*code_labels.live(answer, c["facts"], c["ws"], c["rid"]), *words.live(answer)]


def _verify_key(packet: str, answer: Any) -> tuple[str, str]:
    from rc64.ai import answers, routine_packet  # noqa: PLC0415

    body = packet + "\n## answer\n" + json.dumps(answer, sort_keys=True, ensure_ascii=False)
    return answers.key(VERIFY_TASK, body, routine_packet.PROMPT_VERSION), body


def cmd_queue(args: argparse.Namespace) -> int:
    from rc64.ai import plan, routine_queue  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415

    try:
        ws = _ws(args.workspace)
        facts = Facts.load(ws)
        only = None
        if args.only:
            from rc64.analyze.util import hx, parse_hex  # noqa: PLC0415

            only = {
                x if x.startswith("r:") else f"r:{hx(parse_hex(x))}"
                for x in args.only.replace(",", " ").split()
            }
        rows = routine_queue.state(facts, ws.semantics(), ws.root, only)
        cfg = plan.load_tiers(Path(args.tiers) if args.tiers else None)
        tasks = {t["subject"]: t for t in plan.build(ws, cfg, ["routine"], facts)}
    except WorkspaceError as exc:
        print(f"rc64 ai routines queue: {exc}", file=sys.stderr)
        return 2
    for r in rows:
        t = tasks.get(r["subject"], {})
        r.update({k: t.get(k) for k in ("tier", "agent_model", "effort", "score")})
    if args.json:
        print(json.dumps(rows, indent=1))
        return 0
    for r in rows:
        st = ("requeued" if r["requeued"] else "done") if r["done"] or r["requeued"] else (
            "ready" if r["ready"] else "waiting")  # fmt: skip
        if r["requeued"]:
            st = f"requeued by {','.join(r['requeued'])}"
        print(f"{r['subject']}  wave {r['wave']:>2}  {r['scc']}  {st:10}  {r['tier']} "
              f"({r['agent_model']} {r['effort']})  v{r['version']}  "
              f"callees {','.join(r['callees']) or '-'}")  # fmt: skip
    done = sum(r["done"] for r in rows)
    ready = [r["subject"] for r in rows if r["ready"]]
    print(f"routines {len(rows)}: done {done}, ready {len(ready)}: {' '.join(ready)}")
    return 0


def _disputed(c: dict[str, Any]) -> bool:
    """The routine's last ladder event reopened this key after the names disagreed:
    the stored answer stands disputed until it is asked again."""
    from rc64.ai.tiers import read_jsonl, state_path  # noqa: PLC0415

    evs = [e for e in read_jsonl(state_path(c["ws"].root)) if e.get("subject") == c["rid"]]
    last = evs[-1] if evs else {}
    return bool(last.get("reopen") and last.get("outcome") == "disagree"
                and last.get("key") == c["key"])  # fmt: skip


def cmd_packet(args: argparse.Namespace) -> int:
    from rc64.ai import answers, routine_packet  # noqa: PLC0415

    try:
        c = _context(args)
        mode = answers.mode()
        rec = answers.lookup(c["store"], c["key"])
        stored = None if rec is None else str(rec["outcome"])
        if stored == "accepted" and _stale_done(c, [{"outcome": "accepted", "tier": "trivial"}]):
            stored = "refused by today's checks"  # (a rule added since it was recorded)
        if stored == "accepted" and _disputed(c):
            stored = "disputed by the second naming"  # its task was reopened one tier up
        hit = stored == "accepted"
        tri = None
        if rec is None:  # a moved answer: carried, questioned or re-asked (ai-token-economy)
            from rc64.cli_triage import moved  # noqa: PLC0415

            got, tri = moved(c)
            hit, stored = (True, "accepted (carried)") if got else (hit, stored)
            if tri and tri.get("start_tier"):
                c = _context(args)  # asked again from the tier the earlier answer earned
    except (WorkspaceError, answers.AnswerError, KeyError) as exc:
        print(f"rc64 ai routines packet: {exc}", file=sys.stderr)
        return 2
    from rc64.ai import packet_files  # noqa: PLC0415
    from rc64.semantics.shown import packet_text  # noqa: PLC0415

    d = task_dir(c["ws"], c["rid"])
    out = Path(args.out) if args.out else d / "packet.txt"
    parts = packet_files.write_parts(
        out, packet_text(lambda: routine_packet.build(c["ws"], c["facts"], c["rid"]))
    )
    t = c["task"]
    afile = d / "answer.json"
    pending = None if hit else packet_files.pending_answer(
        afile, c["key"], packet_files.names_routine(c["rid"]))  # fmt: skip
    if not hit and pending is None and mode != "replay":
        packet_files.mark_pending(afile, c["key"], answers.now())
    info = {
        "brief_version": c["brief"],
        "overview_version": c["overview"],
        "routine": c["rid"], "packet": str(out), "packet_parts": [str(x) for x in parts],
        "pending_answer": str(pending) if pending else None, "answer_file": str(afile),
        "verdict_file": str(d / "verdict.json"), "chars": len(c["full"]), "key": c["key"],
        "prompt_version": routine_packet.PROMPT_VERSION, "answer": "hit" if hit else "ask",
        "stored": stored,
        "mode": mode, "verify": t["tier"] not in ("trivial", "low"),
        **{k: t[k] for k in ("tier", "model", "agent_model", "effort", "agent", "attempts_left",
                             "state", "reasons")},
        "view": routine_packet.pictures(c["ws"], c["facts"], c["rid"]),
        "triage": tri,
    }  # fmt: skip
    if args.json:
        print(json.dumps(info, indent=1))
    else:
        from rc64.ai.plan import reason_text  # noqa: PLC0415

        print(
            f"packet {out} ({info['chars']:,} chars"
            + (f", {len(parts)} part files" if len(parts) > 1 else "")
            + ")"
        )
        if pending:
            print(f"pending answer {pending}: record it, do not ask again")
        print(f"key {info['key']} ({info['prompt_version']}): {info['answer']} (mode {mode})")
        print(f"task routine {c['rid']}: {t['tier']} ({t['model']}, agent model "
              f"{t['agent_model']}, effort {t['effort']}), {t['attempts_left']} attempt(s) left, "
              f"{t['state']}; verify {'yes' if info['verify'] else 'no'}; "
              f"{reason_text(t['reasons'])}")  # fmt: skip
        print("view: " + (" ".join(info["view"]) or "no pictures"))
        if tri:
            from rc64.cli_triage import _text  # noqa: PLC0415

            print(_text(c["rid"], tri))
    if not hit and mode == "replay":
        print("rc64 ai routines packet: replay mode and no recorded answer", file=sys.stderr)
        return REPLAY_MISS
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    from rc64.ai import code_labels, routines, words  # noqa: PLC0415
    from rc64.ai.overview import Finding  # noqa: PLC0415
    from rc64.analyze.util import hx, parse_hex  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415

    try:
        ws = _ws(args.workspace)
        facts = Facts.load(ws)
        answer, err = _read(args.answer)
        found: list[Finding]
        if args.verdict:
            found = (
                [Finding("schema", "verdict", err)]
                if err
                else routines.check_verdict(answer, facts)
            )
        elif err is not None:
            found = [Finding("schema", "answer", err)]
        else:
            rid = args.routine or (answer.get("routine") if isinstance(answer, dict) else None)
            rid = str(rid) if str(rid).startswith("r:") else f"r:{hx(parse_hex(str(rid)))}"
            found = [*code_labels.live(answer, facts, ws, rid), *words.live(answer)]
    except (WorkspaceError, OSError, ValueError) as exc:
        print(f"rc64 ai routines check: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps([f.__dict__ for f in found], indent=1))
    else:
        for f in found:
            print(f.text())
        print("ok: every check passes" if not found else f"refused: {len(found)} finding(s)")
    return REFUSED if found else 0


def _tokens(args_tokens: str | None, agent: str | None) -> dict[str, int] | None:
    from rc64.ai import transcripts  # noqa: PLC0415

    if args_tokens:
        return dict(json.loads(args_tokens))
    if agent:
        return dict(transcripts.usage(transcripts.find_agent(agent))["tokens"])
    return None


def cmd_record(args: argparse.Namespace) -> int:  # noqa: PLR0911, PLR0912, PLR0915
    from rc64.ai import answers, calls, deny, routine_packet, routines, tiers, transcripts  # noqa: PLC0415
    from rc64.ai.overview import Finding  # noqa: PLC0415

    try:
        c = _context(args)
        answer, err = _read(args.answer)
        found = _findings(c, answer, err)
        verdict = None
        if args.verdict and not found:
            verdict, verr = _read(args.verdict)
            vfound = [Finding("schema", "verdict", verr)] if verr else routines.check_verdict(
                verdict, c["facts"])  # fmt: skip
            if vfound:
                for f in vfound:
                    print(f"verdict: {f.text()}")
                verdict = None  # an unusable verdict is no verdict (the answer stands)
        pats = deny.load(c["ws"].root)
        if pats and args.agent:
            for u in deny.fetched(transcripts.find_agent(args.agent)):
                if deny.denied(u, pats):
                    found.append(Finding("denied_fetch", "transcript", f"fetched {u}"))
        disagree = isinstance(verdict, dict) and verdict.get("verdict") == "disagree"
        outcome = args.outcome or ("refused" if found else "disagree" if disagree else "accepted")
        if disagree and not found and isinstance(verdict, dict):
            found = [
                Finding(
                    "verifier",
                    f"conflicts[{i}]",
                    f"{x['field']}: {x['claim']}: {x['why']} ({', '.join(x['cites'])})",
                )
                for i, x in enumerate(verdict["conflicts"])
            ]
        tokens = _tokens(args.tokens, args.agent)
        lookups = transcripts.kb_lookups(transcripts.find_agent(args.agent)) if args.agent else None
        task = c["task"]
        events = tiers.task_events(c["ws"].root, task["kind"], task["subject"], c["key"])
        reopen = _stale_done(c, events)
        lad = tiers.fold(c["cfg"], task["base_tier"], [] if reopen else events)
        tier = c["cfg"].by_name[lad.tier]
        rec = answers.make(
            routine_packet.TASK, c["rid"], c["packet"], answer,
            prompt_version=routine_packet.PROMPT_VERSION,
            actions=[["ai", "routines", "write", c["rid"]]] if outcome == "accepted" else [],
            model=tier.model_id, tier=tier.name, effort=tier.effort, tokens=tokens,
            outcome=outcome,
        )  # fmt: skip
        evidence = "; ".join(f.text() for f in found) or None
        ev, lad = tiers.attempt(c["cfg"], c["ws"].root, task, events, outcome, evidence=evidence,
                                run=args.run, key=c["key"], reopen=reopen)  # fmt: skip
        c["store"].put(rec, c["packet"])
        from rc64.ai import packet_archive, packet_files  # noqa: PLC0415

        packet_archive.save(c["ws"].root, c["key"], c["packet"])

        packet_files.clear_pending(task_dir(c["ws"], c["rid"]) / "answer.json")
        log = calls.log_path(c["ws"].root)
        calls.append(log, calls.entry(routine_packet.TASK, c["rid"], run=args.run, key=c["key"],
                                      tier=ev["tier"], model=ev["model"], effort=ev["effort"],
                                      tokens=tokens, outcome=outcome, source="live",
                                      agent=args.agent, kb_lookups=lookups))  # fmt: skip
        if verdict is not None:
            vkey, body = _verify_key(c["packet"], answer)
            vtok = _tokens(args.verifier_tokens, args.verifier_agent)
            vrec = answers.make(VERIFY_TASK, c["rid"], body, verdict,
                                prompt_version=routine_packet.PROMPT_VERSION,
                                model=tier.model_id, tier=tier.name, effort=tier.effort,
                                tokens=vtok, outcome="accepted")  # fmt: skip
            c["store"].put(vrec, body)
            calls.append(log, calls.entry(VERIFY_TASK, c["rid"], run=args.run, key=vkey,
                                          tier=tier.name, model=tier.model_id,
                                          effort=tier.effort, tokens=vtok, outcome="accepted",
                                          source="live", agent=args.verifier_agent))  # fmt: skip
    except (tiers.TierError, answers.AnswerError, transcripts.TranscriptError) as exc:
        print(f"rc64 ai routines record: refused: {exc}", file=sys.stderr)
        return REFUSED
    except (WorkspaceError, OSError, json.JSONDecodeError, KeyError) as exc:
        print(f"rc64 ai routines record: {exc}", file=sys.stderr)
        return 2
    for f in found:
        print(f.text())
    if lookups is not None:
        print(f"kb lookups: {len(lookups)}" + (f" ({'; '.join(lookups)})" if lookups else ""))
    nxt = ""
    if lad.state == "open":
        t = c["cfg"].by_name[lad.tier]
        nxt = f"; next attempt {t.name} ({t.model_id}, agent model {t.agent_model}, {t.effort})"
    print(f"recorded {outcome} at {ev['tier']} ({ev['model']} {ev['effort']}) under {c['key']}; "
          f"task {lad.state.replace('_', ' ')}{nxt}")  # fmt: skip
    return 0 if outcome == "accepted" else REFUSED


def _stale_done(c: dict[str, Any], events: list[dict[str, Any]]) -> bool:
    """The task is done, but the accepted answer stored for this packet fails today's checks
    (a house-style rule added since): a new answer may be recorded as a new series."""
    from rc64.ai import answers, routines, tiers  # noqa: PLC0415

    if tiers.fold(c["cfg"], c["task"]["base_tier"], events).state != "done":
        return False
    rec = answers.lookup(c["store"], c["key"])
    if rec is None or rec["outcome"] != "accepted":
        return False
    return bool(routines.check(rec["answer"], c["facts"], c["ws"], c["rid"]))


def cmd_write(args: argparse.Namespace) -> int:  # noqa: PLR0911
    from rc64.ai import answers, calls, routine_packet, routine_write  # noqa: PLC0415

    try:
        c = _context(args)
        verdict = None
        rec: dict[str, Any] | None = None
        if getattr(args, "as_recorded", False):
            answer, rec_key = _as_recorded(c)
            c["key"] = rec_key
        elif args.answer:
            answer, err = _read(args.answer)
            if err is not None:
                print(f"rc64 ai routines write: refused: {err}", file=sys.stderr)
                return REFUSED
            if args.verdict:
                verdict, _ = _read(args.verdict)
        else:
            rec = answers.lookup(c["store"], c["key"])
            mode = answers.mode()
            if rec is None:
                print(f"rc64 ai routines write: no recorded answer for {c['rid']}'s packet "
                      f"({c['key']}, mode {mode}); a replay never calls a model",
                      file=sys.stderr)  # fmt: skip
                return REPLAY_MISS if mode == "replay" else MISS
            if rec["outcome"] != "accepted":
                print(f"rc64 ai routines write: the stored answer was {rec['outcome']}",
                      file=sys.stderr)  # fmt: skip
                return REFUSED
            answer = rec["answer"]
            vrec = answers.lookup(c["store"], _verify_key(c["packet"], answer)[0])
            verdict = vrec["answer"] if vrec else None
            calls.append(calls.log_path(c["ws"].root),
                         calls.entry(routine_packet.TASK, c["rid"], run=args.run, key=c["key"],
                                     tier=rec["tier"], model=rec["model"], effort=rec["effort"],
                                     outcome="accepted",
                                     source="replay" if mode == "replay" else "cache"))  # fmt: skip
        got = routine_write.write(c["ws"], answer, c["key"], c["facts"], c["rid"], verdict,
                                  brief=c["brief"], overview=c["overview"],
                                  carried=(rec or {}).get("carried"),
                                  packet=c["packet"])  # fmt: skip
        if not getattr(args, "as_recorded", False):
            from rc64.ai import packet_archive  # noqa: PLC0415

            packet_archive.save(c["ws"].root, c["key"], c["packet"])
    except routine_write.RoutineError as exc:
        for f in exc.findings:
            print(f.text())
        print(f"rc64 ai routines write: refused: {exc}", file=sys.stderr)
        return REFUSED
    except (WorkspaceError, answers.AnswerError, OSError, KeyError) as exc:
        print(f"rc64 ai routines write: {exc}", file=sys.stderr)
        return 2
    from rc64.ai import routine_checks  # noqa: PLC0415

    # (also when unchanged: a replay writes the later of two answers to one packet at once)
    again = routine_checks.regrade_same_tier(c["ws"].root, c["store"], c["facts"], c["rid"],
                                             c["key"], answer)  # fmt: skip
    if again is not None:
        print(f"{c['rid']}: the names disagree again ({again['evidence']}): queued for the "
              "architect; the draft stands")  # fmt: skip
    if got["unchanged"]:
        print(f"{c['rid']}: version {got['version']} already holds this answer (unchanged)")
        return 0
    print(
        f"wrote {c['rid']} version {got['version']} (draft); questions {got['questions']}, "
        f"findings {got['findings']}, proposals {len(got['proposals'])}"
        + (f"; re-queued {', '.join(got['requeued'])}" if got["requeued"] else "")
        + (f"; cells kept: {'; '.join(got['skipped_cells'])}" if got["skipped_cells"] else "")
        + (f"; the settled name {got['kept_name']} stays (not {answer['label']}: the re-ask "
           "brought nothing new)" if got.get("kept_name") else "")
    )  # fmt: skip
    for p in got["proposals"]:
        print(f"  proposal {p}")
    return 0


def _as_recorded(c: dict[str, Any]) -> tuple[Any, str]:
    """The exact stored record a bench replay names (`RC64_AI_RECORD`), written under its own
    key although the packet has moved since (a tool change): the live run wrote it and it stood
    until the routine was asked again, so the callers recorded in between saw it. Replay only."""
    import os  # noqa: PLC0415

    from rc64.ai import answers  # noqa: PLC0415

    at = os.environ.get("RC64_AI_RECORD", "")
    if answers.mode() != "replay" or not at.isdigit():
        raise KeyError("--as-recorded is for a bench replay (RC64_AI_MODE=replay, RC64_AI_RECORD)")
    recs = c["store"].records()
    rec = recs[int(at)] if int(at) < len(recs) else {}
    if rec.get("task") != "routine" or rec.get("subject") != c["rid"]:
        raise KeyError(f"record {at} is not a routine answer for {c['rid']}")
    if rec.get("outcome") != "accepted":
        raise KeyError(f"record {at} was {rec.get('outcome')}")
    from rc64.ai import calls, routine_packet  # noqa: PLC0415

    calls.append(calls.log_path(c["ws"].root),
                 calls.entry(routine_packet.TASK, c["rid"], key=rec["key"], tier=rec["tier"],
                             model=rec["model"], effort=rec["effort"], outcome="accepted",
                             source="replay"))  # fmt: skip
    return rec["answer"], str(rec["key"])


def summary(rid: str, rec: dict[str, Any]) -> list[str]:
    ai = rec.get("ai", {})
    return [
        f"{rid} {rec.get('label', '-')} ({rec.get('status')}, version {ai.get('version')}, "
        f"verdict {ai.get('verdict') or '-'}, {len(ai.get('history', []))} earlier)",
        *[f"  {ln}" for ln in str(rec.get("header") or rec.get("purpose") or "").splitlines()],
        f"  comments {len(rec.get('comments', {}))}, blocks {len(rec.get('blocks', {}))}, "
        f"evidence {len(rec.get('evidence', []))}, open questions "
        f"{len(rec.get('open_questions', []))}",
    ]


def cmd_show(args: argparse.Namespace) -> int:
    from rc64.ai import routine_write  # noqa: PLC0415
    from rc64.analyze.util import hx, parse_hex  # noqa: PLC0415

    try:
        ws = _ws(args.workspace)
        sem = ws.semantics()
    except WorkspaceError as exc:
        print(f"rc64 ai routines show: {exc}", file=sys.stderr)
        return 2
    if args.routine:
        t = args.routine
        rid = t if t.startswith("r:") else f"r:{hx(parse_hex(t))}"
        rec = routine_write.current(ws, rid)
        if rec is None:
            print(f"no routine answer for {rid} yet: run /re-routines")
            return 1
        print(json.dumps(rec, indent=1, ensure_ascii=False) if args.json
              else "\n".join(summary(rid, rec)))  # fmt: skip
        return 0
    rids = sorted(k for k, v in sem.items()
                  if k.startswith("r:") and isinstance(v, dict) and "ai" in v)  # fmt: skip
    for rid in rids:
        print("\n".join(summary(rid, sem[rid])))
    print(f"{len(rids)} routines with an answer")
    return 0


def add(s: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    ro = s.add_parser(
        "routines",
        help="the routine pass: queue, packets, checks, recorded answers, records (no calls)",
        description="The deterministic side of the /re-routines skill.",
    )
    sub = ro.add_subparsers(dest="routines_command", metavar="command")

    def common(p: argparse.ArgumentParser, routine: bool = True) -> None:
        if routine:
            p.add_argument("routine", help="r:$XXXX or an address")
        p.add_argument("workspace", nargs="?")
        p.add_argument("--store", help="answer store (default .rc64/ai/answers.jsonl)")
        p.add_argument("--tiers", metavar="FILE", help="another tier file")

    p = sub.add_parser("queue", help="the routines callee-first: wave, state, tier")
    common(p, routine=False)
    p.add_argument("--only", metavar="IDS", help="a subset (comma or space separated ids)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_queue)
    p = sub.add_parser("packet", help="write one routine's packet; key, hit or ask, tier")
    common(p)
    p.add_argument("--out", metavar="FILE", help="default .rc64/ai/routines/<XXXX>/packet.txt")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_packet)
    p = sub.add_parser("check", help="the free checks on an answer or a verdict (exit 1 refused)")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--answer", required=True, metavar="FILE", help="the answer JSON (- = stdin)")
    p.add_argument("--routine", help="default: the answer's `routine`")
    p.add_argument("--verdict", action="store_true", help="the file is a claim-verifier verdict")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_check)
    p = sub.add_parser("record", help="store one attempt's answer (and verdict); move the ladder")
    common(p)
    p.add_argument("--answer", required=True, metavar="FILE")
    p.add_argument("--verdict", metavar="FILE", help="the claim-verifier's verdict")
    p.add_argument("--agent", help="the analyst subagent id (tokens from its transcript)")
    p.add_argument("--verifier-agent", help="the verifier subagent id")
    p.add_argument("--tokens", help='JSON {"input":..,"output":..,"cache_read":..}')
    p.add_argument("--verifier-tokens", help="the verifier's tokens as JSON")
    p.add_argument("--outcome", choices=("error", "unknown"), help="when no usable answer came")
    p.add_argument("--run")
    p.set_defaults(func=cmd_record)
    p = sub.add_parser("write", help="write the records from an answer, or from the store")
    common(p)
    p.add_argument("--answer", metavar="FILE", help="default: the stored answer for the packet")
    p.add_argument("--verdict", metavar="FILE")
    p.add_argument(
        "--as-recorded",
        action="store_true",
        help="bench replay: the record RC64_AI_RECORD names, under its own key",
    )
    p.add_argument("--run")
    p.set_defaults(func=cmd_write)
    p = sub.add_parser("show", help="a routine's record (or every routine with an answer)")
    p.add_argument("routine", nargs="?")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_show)
    from rc64 import cli_checks, cli_labels, cli_settle  # noqa: PLC0415

    cli_checks.add(sub)
    cli_labels.add(sub)
    cli_settle.add(sub)
    from rc64 import cli_triage  # noqa: PLC0415

    cli_triage.add_triage(sub, "routines")

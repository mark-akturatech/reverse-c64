"""`rc64 ai routines second | blind | predict | checks`: the routine checks after an answer.
Nothing here calls a model.

Without `--answer` (or `--record`) a check writes its packet and prints its key, `hit` or `ask`,
and the tier, model and effort to run the agent at. With `--answer FILE` it checks the agent's
answer, stores it under the key, grades it (`agreement` for a naming, the facts for a
prediction), logs the call and the result (`.rc64/ai/checks.jsonl`) and acts: a name-twice
`differ` reopens the routine's task one step up the ladder (exit 1), or goes to the architect
queue when the routine's names already disagreed once; a blind `differ` goes to the architect
queue. `--record` takes the stored answer for the key instead (a cache hit or a replay).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from rc64.store.workspace import WorkspaceError

REFUSED = 1
REPLAY_MISS = 11


def _packet(c: dict[str, Any], kind: str) -> tuple[str, str]:
    """(the text the agent reads, the text the key covers)."""
    from rc64.ai import routine_checks as rc  # noqa: PLC0415
    from rc64.ai import routine_packet  # noqa: PLC0415

    if kind == "second":
        # the analyst's own packet; the key adds the tier, so each rung of the ladder is its own
        text = rc.second_packet(c["ws"], c["facts"], c["rid"])
        at = c.get("at_tier") or c["task"]["tier"]
        return text, f"{routine_packet.keyed(text)}\n## second naming at {at}"
    text = (
        rc.blind_packet(c["ws"], c["facts"], c["rid"])
        if kind == "blind"
        else rc.predict_packet(final_words(c) or c["facts"], c["rid"])
    )
    return text, text


def final_words(c: dict[str, Any]) -> Any:
    """The facts with the final rewrite's texts, when it made this routine's header say something
    else: a prediction from then on tests the final words. Else None."""
    from rc64.ai import rewrite_write  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415

    f = Facts.load(c["ws"])
    return f if rewrite_write.reworded(f.semantics, c["rid"]) else None


def cmd_check(args: argparse.Namespace) -> int:  # noqa: PLR0911, PLR0912, PLR0915
    from rc64.ai import answers, calls, routine_checks  # noqa: PLC0415
    from rc64.cli_routines import _context, _read, _tokens  # noqa: PLC0415

    kind = args.check
    task_name = routine_checks.KINDS[kind]
    try:
        c = _context(args)
        c["at_tier"] = getattr(args, "at_tier", None)  # a partial answer's naming (review D9)
        text, keytext = _packet(c, kind)
        key = answers.key(task_name, keytext, routine_checks.CHECKS_VERSION)
        t = c["task"]
        tier = c["cfg"].check_tier(kind, c["at_tier"] or t["tier"])
        mode = answers.mode()
        rec = answers.lookup(c["store"], key)
        if rec is None and mode != "replay" and not args.answer:
            # the check of an unchanged answer is carried, not asked
            from rc64.ai import checks_carry  # noqa: PLC0415

            act = ["ai", "routines", kind, c["rid"], "--record",
                   *(["--at-tier", c["at_tier"]] if c["at_tier"] else [])]  # fmt: skip
            rec = checks_carry.carry(
                c["store"], c["ws"].root, c["facts"].semantics, kind, task_name, c["rid"], key,
                keytext, tier.name, [act])  # fmt: skip
        if args.answer:
            from rc64.ai import packet_files  # noqa: PLC0415

            packet_files.same_question(args.answer, key)
    except (WorkspaceError, answers.AnswerError, KeyError) as exc:
        print(f"rc64 ai routines {kind}: {exc}", file=sys.stderr)
        return 2
    if not args.answer and not args.record:
        from rc64.ai import packet_files  # noqa: PLC0415

        # sealed: the packet and answer outside the workspace, so the agent has
        # nothing of it nearby (no source with drafts in it, no semantics)
        d = packet_files.sealed_dir(key, {"workspace": str(c["ws"].root), "routine": c["rid"],
                                          "check": kind, "key": key})  # fmt: skip
        out = d / f"{kind}-packet.txt"
        parts = packet_files.write_parts(out, text)
        afile = d / f"{kind}.json"
        pending = None if rec else packet_files.pending_answer(
            afile, key, packet_files.names_routine(c["rid"]))  # fmt: skip
        if rec is None and pending is None and mode != "replay":
            packet_files.mark_pending(afile, key, answers.now())
        info = {
            "routine": c["rid"],
            "check": kind,
            "packet": str(out),
            "packet_parts": [str(x) for x in parts],
            "pending_answer": str(pending) if pending else None,
            "answer_file": str(afile),
            "key": key,
            "answer": "hit" if rec is not None else "ask",
            "mode": mode,
            "tier": tier.name,
            "model": tier.model_id,
            "agent_model": tier.agent_model,
            "effort": tier.effort,
            "agent": "behaviour-predictor" if kind == "predict" else "routine-namer",
            "carried": (rec or {}).get("carried"),
        }
        print(
            json.dumps(info, indent=1)
            if args.json
            else f"{kind} packet {out}\nkey {key}: {info['answer']} (mode {mode}); "
            f"{tier.name} ({tier.model_id}, agent model {tier.agent_model}, effort "
            f"{tier.effort}), agent {info['agent']}"
        )
        if rec is None and mode == "replay":
            print(f"rc64 ai routines {kind}: replay mode and no recorded answer", file=sys.stderr)
            return REPLAY_MISS
        return 0
    source = "live"
    if args.answer:
        answer, err = _read(args.answer)
    elif rec is None:
        print(
            f"rc64 ai routines {kind}: no recorded answer for {key} (mode {mode})", file=sys.stderr
        )
        return REPLAY_MISS if mode == "replay" else 10
    else:
        answer, err = rec["answer"], None
        source = "replay" if mode == "replay" else "cache"
    from rc64.ai.overview import Finding  # noqa: PLC0415

    found = (
        [Finding("schema", "answer", err)] if err else routine_checks.check(kind, answer, c["rid"])
    )
    first = None
    partial = False
    if not found and kind != "predict":
        first = routine_checks.draft(c["facts"], c["rid"])
        live = kind == "second" and mode != "replay"
        now = c["store"].get(c["key"]) if live else None
        if now is not None and now.get("outcome") == "accepted":
            # the analyst's answer for this packet, recorded but maybe not yet written: the
            # draft in semantics is then the answer it replaces (a replay writes it first)
            first = dict(now["answer"])
        if first is None and kind == "second":
            from rc64.ai import review  # noqa: PLC0415

            # no draft: the naming of a failed attempt (partial acceptance, rule 2)
            atts = review.attempts(c["store"].records(), c["rid"])
            fails = [r for _i, r, _v in atts if r["outcome"] in review.FAILED]
            first = dict(fails[-1]["answer"]) if fails else None
            partial = first is not None
        if first is None:
            found.append(Finding("no_answer", "routine", "the routine has no draft to compare "
                                 "with: write the analyst's answer first"))  # fmt: skip
    tokens = _tokens(args.tokens, args.agent) if source == "live" else None
    outcome = "refused" if found else "accepted"
    log = calls.log_path(c["ws"].root)
    if source == "live":
        stored = answers.make(
            task_name,
            c["rid"],
            keytext,
            answer,
            prompt_version=routine_checks.CHECKS_VERSION,
            actions=[
                [
                    "ai",
                    "routines",
                    kind,
                    c["rid"],
                    "--record",
                    *(["--at-tier", c["at_tier"]] if c["at_tier"] else []),
                ]
            ]
            if outcome == "accepted"
            else [],
            model=tier.model_id,
            tier=tier.name,
            effort=tier.effort,
            tokens=tokens,
            outcome=outcome,
        )
        c["store"].put(stored, keytext)
        from rc64.ai import packet_archive  # noqa: PLC0415

        packet_archive.save(c["ws"].root, key, keytext)
    calls.append(
        log,
        calls.entry(
            task_name,
            c["rid"],
            run=args.run,
            key=key,
            tier=tier.name,
            model=tier.model_id,
            effort=tier.effort,
            tokens=tokens,
            outcome=outcome,
            source=source,
            agent=args.agent if source == "live" else None,
        ),
    )
    if found:
        for f in found:
            print(f.text())
        print(f"rc64 ai routines {kind}: refused", file=sys.stderr)
        return REFUSED
    try:
        result = routine_checks.grade(kind, answer, c["facts"], c["rid"], first)
    except KeyError as exc:
        print(f"rc64 ai routines {kind}: {exc}", file=sys.stderr)
        return 2
    row = {
        "kind": kind,
        "subject": c["rid"],
        "key": key,
        "answer_key": c["key"],
        "tier": tier.name,
        **result,
    }
    routine_checks.log(c["ws"].root, row)
    print(
        f"{c['rid']} {kind}: {result['level']} "
        + json.dumps({k: v for k, v in result.items() if k != "level"}, ensure_ascii=False)
    )
    if result["level"] != "differ" or (kind == "second" and partial):
        return 0  # (a partial answer's naming decides only the partial write: `review`)
    if kind == "predict" and final_words(c):
        print(f"{c['rid']}: the final header does not say what the code touches: correct it in its "
              "context (rc64 ai rewrite record --reopen)")  # fmt: skip
        return 0
    if kind != "second":
        routine_checks.to_architect(c["ws"].root, {**row, "reason": f"{kind}_differs"})
        print(f"{c['rid']}: queued for the architect (the {kind} check differs)")
        return 0
    evidence = (
        f"{routine_checks.NAMING} {result['first']} vs {result['second']} "
        f"(label overlap {result['label_overlap']}, purpose {result['purpose_dice']})"
    )
    if source == "cache":
        print(f"{c['rid']}: the names disagree (a recorded result: the ladder is not moved; "
              "`write` grades a same-tier re-ask against it)")  # fmt: skip
        return 0
    if routine_checks.naming_failures(c["ws"].root, c["rid"]):
        routine_checks.to_architect(
            c["ws"].root, {**row, "reason": "names_disagree_twice", "evidence": evidence}
        )
        print(f"{c['rid']}: the names disagree again: queued for the architect; the draft stands")
        return 0
    lad = routine_checks.reopen_up(
        c["cfg"], c["ws"].root, t, t["tier"], c["key"], evidence, args.run
    )
    nt = c["cfg"].by_name[lad.tier]
    print(
        f"{c['rid']}: the names disagree: task reopened; next attempt {nt.name} "
        f"({nt.model_id}, agent model {nt.agent_model}, {nt.effort}): ask the analyst and the "
        "second namer again"
    )
    return REFUSED if source == "live" else 0  # (a replay goes on to the recorded re-ask)


FEEDBACK = "routine-feedback"


def cmd_feedback(args: argparse.Namespace) -> int:
    """File a caller's finding that a callee's draft is wrong: the path the
    architect or the skill takes when the finding came outside an answer's `callee_draft`. A
    live filing is also stored as a record whose action re-files it, so a replay rebuilds it."""
    from rc64.ai import answers, routine_queue, routines  # noqa: PLC0415
    from rc64.ai import routine_checks as rc  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415
    from rc64.store.workspace import Workspace  # noqa: PLC0415

    try:
        ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
        facts = Facts.load(ws)
        callee, caller = rc.rid_of(args.routine), rc.rid_of(args.caller)
        cites = args.cites.replace(",", " ").split()
        ids = set(facts.by_id())
        bad = [c for c in cites if c not in ids]
        f = {"kind": "callee_draft", "text": args.text, "cites": [callee, *cites]}
        if not any(r.id == caller for r in facts.of("routine")):
            raise KeyError(f"no routine {caller}")
        if bad or routines.callee_of_finding(f, facts, caller) != callee:
            raise KeyError(f"{caller} does not call {callee}, or cites unknown ids {bad}")
        sem = ws.semantics()
        if routine_queue.version_of(sem, callee) == 0:
            raise KeyError(f"{callee} has no draft yet")
        row = routine_queue.file_feedback(ws.root, sem, callee, caller, args.text, cites)
        if answers.mode() != "replay":
            body = json.dumps({k: row[k] for k in ("subject", "because", "finding", "cites")},
                              sort_keys=True)  # fmt: skip
            act = ["ai", "routines", "feedback", callee, "--from", caller, "--text", args.text,
                   "--cites", " ".join(cites)]  # fmt: skip
            store = answers.Store(answers.store_path(ws.root, args.store))
            store.put(answers.make(FEEDBACK, callee, body, row, prompt_version=rc.CHECKS_VERSION,
                                   actions=[act]), body)  # fmt: skip
    except (WorkspaceError, KeyError, answers.AnswerError) as exc:
        print(f"rc64 ai routines feedback: {exc}", file=sys.stderr)
        return 2
    print(f"{callee} re-queued by {caller}: {args.text}")
    return 0


def cmd_attempt(args: argparse.Namespace) -> int:
    """Replay a failed analyst attempt onto the ladder (a refused or disagreed record has no
    action to replay, but the live run stepped the ladder for it): the packet must still have
    the record's key. Never asks for or stores anything."""
    from rc64.ai import answers, tiers  # noqa: PLC0415
    from rc64.cli_routines import _context, _stale_done  # noqa: PLC0415

    try:
        c = _context(args)
    except (WorkspaceError, answers.AnswerError, KeyError) as exc:
        print(f"rc64 ai routines attempt: {exc}", file=sys.stderr)
        return 2
    if c["key"] != args.key:
        print(f"rc64 ai routines attempt: the packet no longer has key {args.key}", file=sys.stderr)
        return REFUSED
    task = c["task"]
    events = tiers.task_events(c["ws"].root, task["kind"], task["subject"], c["key"])
    ev, lad = tiers.attempt(c["cfg"], c["ws"].root, task, events, args.outcome,
                            evidence="replayed attempt", run=args.run, key=c["key"],
                            reopen=_stale_done(c, events))  # fmt: skip
    print(f"{c['rid']}: {args.outcome} at {ev['tier']}; next {lad.tier} ({lad.state})")
    return 0


def cmd_checks(args: argparse.Namespace) -> int:
    from rc64.ai import routine_checks  # noqa: PLC0415
    from rc64.ai.tiers import read_jsonl  # noqa: PLC0415
    from rc64.store.workspace import Workspace  # noqa: PLC0415

    try:
        ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
    except WorkspaceError as exc:
        print(f"rc64 ai routines checks: {exc}", file=sys.stderr)
        return 2
    rows = read_jsonl(routine_checks.checks_path(ws.root))
    last = {(r["kind"], r["subject"]): r for r in rows}
    if args.json:
        print(json.dumps(list(last.values()), indent=1, ensure_ascii=False))
        return 0
    for (kind, rid), r in sorted(last.items()):
        what = (
            f"{r.get('first')} / {r.get('second')}"
            if kind != "predict"
            else f"extra {r.get('extra')} missing {r.get('missing')} wrong {r.get('wrong')}"
        )
        print(f"{rid} {kind:8} {r['level']:7} {what}")
    for kind, per in sorted(routine_checks.summary(ws.root).items()):
        print(f"{kind}: " + ", ".join(f"{k} {v}" for k, v in sorted(per.items())))
    arch = read_jsonl(routine_checks.architect_path(ws.root))
    print(f"architect queue: {len(arch)} item(s)")
    return 0


def add(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    helps = {
        "second": "name twice: a second namer's answer on the same packet, against the analyst's",
        "blind": "blind naming: the routine's code with every name taken out, named again",
        "predict": "behaviour prediction: from names and comments only, against the facts",
    }
    for kind, h in helps.items():
        p = sub.add_parser(kind, help=h)
        p.add_argument("routine", help="r:$XXXX or an address")
        p.add_argument("workspace", nargs="?")
        p.add_argument("--store", help="answer store (default .rc64/ai/answers.jsonl)")
        p.add_argument("--tiers", metavar="FILE", help="another tier file")
        p.add_argument("--answer", metavar="FILE", help="the agent's answer: check, store, grade")
        p.add_argument("--record", action="store_true", help="grade the stored answer instead")
        p.add_argument("--agent", help="the subagent id (tokens from its transcript)")
        p.add_argument("--tokens", help='JSON {"input":..,"output":..,"cache_read":..}')
        p.add_argument("--run")
        p.add_argument("--json", action="store_true")
        if kind == "second":
            p.add_argument(
                "--at-tier",
                metavar="TIER",
                help="the tier of a failed attempt (partial acceptance's naming)",
            )
        p.set_defaults(func=cmd_check, check=kind)
    p = sub.add_parser("feedback", help="file a caller's finding that a callee's draft is wrong")
    p.add_argument("routine", help="the callee, r:$XXXX")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--from", dest="caller", required=True, help="the caller, r:$XXXX")
    p.add_argument("--text", required=True, help="what the caller's evidence shows")
    p.add_argument("--cites", required=True, help="fact ids (space or comma separated)")
    p.add_argument("--store", help="answer store (default .rc64/ai/answers.jsonl)")
    p.set_defaults(func=cmd_feedback)
    p = sub.add_parser("attempt", help="replay a failed attempt onto the ladder (bench replay)")
    p.add_argument("routine", help="r:$XXXX or an address")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--outcome", required=True, choices=("refused", "disagree"))
    p.add_argument("--key", required=True, help="the recorded answer's key")
    p.add_argument("--store", help="answer store (default .rc64/ai/answers.jsonl)")
    p.add_argument("--tiers", metavar="FILE", help="another tier file")
    p.add_argument("--run")
    p.set_defaults(func=cmd_attempt)
    p = sub.add_parser("checks", help="the latest check results per routine, and the queue")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_checks)

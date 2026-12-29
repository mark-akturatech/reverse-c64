"""The triage of a moved program-level answer from the CLI: `rc64 ai
overview|brief|pokes|architect packet` on a key miss, and `rc64 ai ... triage` to record the
change-judge's answer (`ai/program_triage.py`). Nothing
here calls a model or writes facts.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from rc64.store.workspace import WorkspaceError

AGENT = "change-judge"
SUBJECT = "program"


def spec(task: str, c: dict[str, Any]) -> dict[str, Any]:
    """The keyed text, prompt version, write actions and free check of a program-level task."""
    if task == "overview":
        from rc64.ai import overview, overview_packet  # noqa: PLC0415

        return {"text": c["packet"], "pv": overview_packet.PROMPT_VERSION,
                "actions": [["ai", "overview", "write"]],
                "check": lambda a: overview.check(a, c["facts"])}  # fmt: skip
    if task == "brief":
        from rc64.ai import brief  # noqa: PLC0415

        return {"text": c["packet"], "pv": brief.PROMPT_VERSION,
                "actions": [["ai", "brief", "write"]],
                "check": lambda a: brief.check(a, c["ws"], c["facts"])}  # fmt: skip
    if task == "architect":
        from rc64.ai import architect  # noqa: PLC0415

        return {"text": c["packet"], "pv": architect.PROMPT_VERSION,
                "actions": [["ai", "architect", "write"]],
                "check": lambda a: architect.check(a, c["ws"], c["facts"])}  # fmt: skip
    if task.startswith("doc-"):
        from rc64.ai import docs, docs_packet  # noqa: PLC0415

        doc = task.removeprefix("doc-")
        return {"text": c["packet"], "pv": docs_packet.PROMPT_VERSION,
                "actions": [["ai", "docs", "write", doc], ["ai", "claims", "test", "--doc", doc]],
                "check": lambda a: docs.check(a, c["ws"], c["facts"], doc)}  # fmt: skip
    if task == "bugs":
        from rc64.ai import bug_packet, bugs  # noqa: PLC0415

        rid = c["subject"]
        return {"text": c["packet"], "pv": bug_packet.PROMPT_VERSION,
                "actions": [["ai", "bugs", "write", rid], ["ai", "bugs", "test", rid]],
                "check": lambda a: bugs.check(a, c["ws"], c["facts"], rid)}  # fmt: skip
    if task.startswith("rewrite-"):
        from rc64.cli_rewrite import _findings  # noqa: PLC0415

        ctx = task.removeprefix("rewrite-")
        return {"text": c["packet"], "pv": rewrite_pv(),
                "actions": [["ai", "rewrite", "write", ctx]],
                "check": lambda a: _findings(c, a, None)}  # fmt: skip
    from rc64.ai import pokes, routine_packet  # noqa: PLC0415

    return {"text": routine_packet.keyed(c["full"]), "pv": pokes.PROMPT_VERSION,
            "actions": [["ai", "pokes", "write"], ["ai", "pokes", "test"]],
            "check": lambda a: pokes.check(a, c["facts"], c["ws"])}  # fmt: skip


def rewrite_pv() -> str:
    from rc64.ai import rewrite_packet  # noqa: PLC0415

    return rewrite_packet.PROMPT_VERSION


def assess(task: str, c: dict[str, Any], from_key: str | None = None) -> dict[str, Any] | None:
    """The triage of the earlier answer (None for a first ask), its answer repaired. `from_key`:
    the earlier answer named by its key instead of the last one."""
    from rc64.ai import carry, merged, packet_archive, program_triage, triage  # noqa: PLC0415
    from rc64.semantics import shown  # noqa: PLC0415

    sp, subject = spec(task, c), c.get("subject", SUBJECT)
    prev = carry.previous(c["store"], task, subject, c["key"])
    if from_key is not None:
        recs = [r for r in c["store"].records() if r.get("key") == from_key]
        prev = next((r for r in recs if r.get("task") == task
                     and r.get("outcome") == "accepted"), None)  # fmt: skip
    if prev is None:
        return None
    got: dict[str, Any] = {"from": prev["key"], "prev": prev}
    if prev.get("prompt_version") not in (None, sp["pv"]):  # (new instructions: a new series)
        why = f"the prompt changed ({prev['prompt_version']} -> {sp['pv']})"
        return {**got, "decision": triage.REASK, "diff": "", "reasons": [why]}
    old = packet_archive.load(c["ws"].root, prev["key"])
    if old is None:
        why = "no archived packet for the earlier answer: nothing to compare"
        return {**got, "decision": triage.REASK, "diff": "", "reasons": [why]}
    names = shown.today_in(c["ws"].root)  # (names given or changed are no change)
    was, now = (shown.named_cells(x, names) for x in (old, sp["text"]))
    t = program_triage.decide(task, was, now, prev["answer"])
    got.update(decision=t.decision, reasons=t.reasons, diff=t.diff(),
               classes=t.summary()["classes"])  # fmt: skip
    if t.decision != triage.REASK:
        prior = merged.cites(prev["answer"], c["facts"])
        fixed, notes, found = program_triage.repair(prior, sp["check"])
        if found:
            why = f"the earlier answer fails today's checks: {found[0].text()}"
            got.update(decision=triage.REASK, reasons=[why])
        elif notes:
            got["prev"] = {**prev, "answer": fixed}
            got["reasons"] = [*got["reasons"], *notes]
            got["diff"] += "\n" + "\n".join(f"[repaired] {n}" for n in notes)
    return got


def moved(
    task: str, c: dict[str, Any], from_key: str | None = None
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """On a key miss: (the carried record now stored for the key, or None; the triage info)."""
    from rc64.ai import answers, calls, carry, packet_archive, packet_files  # noqa: PLC0415

    if answers.mode() == "replay":
        return None, None
    got = assess(task, c, from_key)
    if got is None:
        return None, None
    subject = c.get("subject", SUBJECT)
    o = carry.outcome(c["store"], task, subject, got)
    info: dict[str, Any] = {"decision": got["decision"], "do": o["do"], "from": got["from"],
                            "reasons": got["reasons"],
                            **{k: o[k] for k in ("parts", "why") if k in o}}  # fmt: skip
    sp = spec(task, c)
    if o["do"] == "reask" and o.get("parts"):
        from rc64.ai import program_triage  # noqa: PLC0415

        got2 = program_triage.settle(got["prev"]["answer"], o["parts"])
        if got2 is not None and not sp["check"](got2[0]):
            got = {**got, "prev": {**got["prev"], "answer": got2[0]},
                   "reasons": [*got["reasons"], *got2[1]]}  # fmt: skip
            got["diff"] += "\n" + "\n".join(f"[settled] {n}" for n in got2[1])
            o = {**o, "do": "carry"}
            info.update(do="carry", reasons=got["reasons"])
    if o["do"] == "carry":
        rec = carry.carried(task, subject, sp["text"], sp["pv"], got, sp["actions"],
                            o.get("question_key"))  # fmt: skip
        c["store"].put(rec, sp["text"])
        packet_archive.save(c["ws"].root, c["key"], sp["text"])
        calls.append(calls.log_path(c["ws"].root),
                     calls.entry(task, subject, key=rec["key"], model="tool",
                                 outcome="accepted", source="carried"))  # fmt: skip
        return rec, {**info, "carried": True}
    if o["do"] == "ask":
        tier = c["cfg"].check_tier("triage", c["task"]["tier"])
        d = packet_files.sealed_dir(o["question_key"], {
            "workspace": str(c["ws"].root), "routine": subject, "check": "triage",
            "key": o["question_key"]})  # fmt: skip
        parts = packet_files.write_parts(d / "triage-packet.txt", o["question"])
        info.update(question_packet=[str(x) for x in parts], question_key=o["question_key"],
                    answer_file=str(d / "triage.json"), agent=AGENT, tier=tier.name,
                    model=tier.model_id, agent_model=tier.agent_model,
                    effort=tier.effort)  # fmt: skip
    return None, info


def cmd_triage(args: argparse.Namespace) -> int:
    """Record the change-judge's answer to an open question (then run `packet` again)."""
    from rc64.ai import answers, calls, carry, packet_files  # noqa: PLC0415
    from rc64.ai.overview import Finding  # noqa: PLC0415
    from rc64.cli_routines import _read, _tokens  # noqa: PLC0415

    task = args.program_task
    try:
        c = context(task, args)
        subject = c.get("subject", SUBJECT)
        if args.from_key and not args.answer:
            # the answer recorded under FROM triaged against today's packet; a carry is stored
            # after the store's answer for it and replaces it (a re-ask recorded before the
            # identification rule giving way to the earlier answer it would have carried)
            rec, info = moved(task, c, args.from_key)
            print(json.dumps(info, indent=1))
            return 0
        if answers.lookup(c["store"], c["key"]) is not None and not args.from_key:
            print(f"{task}: the store already answers this packet (hit)")
            return 0
        got = assess(task, c, args.from_key)
        o = carry.outcome(c["store"], task, subject, got) if got else {"do": "ask?"}
        if not args.answer or o["do"] != "ask":
            print(json.dumps({"do": o["do"], **({"reasons": got["reasons"]} if got else {})},
                             indent=1))  # fmt: skip
            return 0
        packet_files.same_question(args.answer, o["question_key"])
        answer, err = _read(args.answer)
        found = [Finding("schema", "answer", err)] if err else carry.check_question(answer, subject)
        tier = c["cfg"].check_tier("triage", c["task"]["tier"])
        tokens = _tokens(args.tokens, args.agent)
        outcome = "refused" if found else "accepted"
        rec = answers.make(carry.TASKS[task], subject, o["question"], answer,
                           prompt_version=carry.VERSION, model=tier.model_id, tier=tier.name,
                           effort=tier.effort, tokens=tokens, outcome=outcome)  # fmt: skip
        c["store"].put(rec, o["question"])
        calls.append(calls.log_path(c["ws"].root),
                     calls.entry(carry.TASKS[task], subject, run=args.run, key=rec["key"],
                                 tier=tier.name, model=tier.model_id, effort=tier.effort,
                                 tokens=tokens, outcome=outcome, source="live",
                                 agent=args.agent))  # fmt: skip
    except (WorkspaceError, answers.AnswerError, KeyError, OSError) as exc:
        print(f"rc64 ai {task} triage: {exc}", file=sys.stderr)
        return 2
    for f in found:
        print(f.text())
    print(f"rc64 ai {task} triage: {outcome}")
    return 1 if found else 0


def context(task: str, args: argparse.Namespace) -> dict[str, Any]:
    if task == "overview":
        from rc64.cli_overview import _context  # noqa: PLC0415
    elif task == "brief":
        from rc64.cli_brief import _context  # noqa: PLC0415
    elif task == "architect":
        from rc64.cli_architect import _context  # noqa: PLC0415
    elif task.startswith("doc-"):
        from rc64.cli_docs_ai import _context  # noqa: PLC0415

        args.doc = task.removeprefix("doc-")
    elif task == "bugs":
        from rc64.cli_bugs_ai import _context  # noqa: PLC0415
    elif task.startswith("rewrite-"):
        from rc64.cli_rewrite import _context  # noqa: PLC0415

        args.context = task.removeprefix("rewrite-")
    else:
        from rc64.cli_pokes import _context  # noqa: PLC0415
    return _context(args)


def add(sub: argparse._SubParsersAction, task: str) -> None:  # type: ignore[type-arg]
    p = sub.add_parser("triage", help="a moved answer: the change-judge's answer recorded")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--store")
    p.add_argument("--tiers", metavar="FILE")
    p.add_argument("--answer", metavar="FILE", help="the change-judge's answer: record it")
    p.add_argument("--agent")
    p.add_argument("--tokens")
    p.add_argument("--run")
    p.add_argument("--from", dest="from_key", metavar="KEY",
                   help="triage the answer recorded under KEY (its carry replaces the "
                   "store's answer)")  # fmt: skip
    p.set_defaults(func=cmd_triage, program_task=task)

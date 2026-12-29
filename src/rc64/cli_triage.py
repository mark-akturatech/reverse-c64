"""`rc64 ai routines triage`, `rc64 ai variables triage` and `rc64 ai reask`: moved answers
carried, questioned or re-asked. Nothing here calls a model.

`packet` (routines and variables) calls `moved` on a key miss outside a replay: a carry is
stored at once and the packet answers `hit`; a question is written to a sealed directory and
the packet says so (`triage.do: ask`); `triage --answer FILE` records the `change-judge`'s
answer and carries on `no`. `reask` states a round's estimated calls and tokens before it runs.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from rc64.store.workspace import Workspace, WorkspaceError

AGENT = "change-judge"
FIRST_DATA_OUT = 6000  # output tokens of a first data answer (estimate; A5 measures it)
QUESTION_OUT = 700  # output tokens of one triage question (A4b live: 640 to 881)
UNIT = ("routine", "routine-verify", "routine-second", "routine-blind", "routine-predict")


def _spec(c: dict[str, Any]) -> dict[str, Any]:
    """The task's spec, its check reading the cites of merged objects as a write does."""
    from rc64.ai import merged  # noqa: PLC0415

    sp = _task_spec(c)
    plain = sp["check"]
    sp["check"] = lambda a: plain(merged.cites(a, c["facts"]))
    return sp


def _task_spec(c: dict[str, Any]) -> dict[str, Any]:
    """The task, subject, keyed text, prompt version, write action and free check of a context
    from `cli_routines._context` or `cli_variables._context`."""
    from rc64.ai import routine_packet, routines, var_check, var_packet  # noqa: PLC0415

    if "dgroup" in c:
        from rc64.ai import data_check, data_packet  # noqa: PLC0415

        gid = c["dgroup"].gid
        return {"task": "data", "subject": gid, "text": routine_packet.keyed(c["full"]),
                "pv": data_packet.version(c["full"]), "action": ["ai", "data", "write", gid],
                "check": lambda a: data_check.check(a, c["facts"], c["ws"], gid)}  # fmt: skip
    if "group" in c:
        gid = c["group"].gid
        return {"task": "variables", "subject": gid, "text": routine_packet.keyed(c["full"]),
                "pv": var_packet.PROMPT_VERSION, "action": ["ai", "variables", "write", gid],
                "check": lambda a: var_check.check(a, c["facts"], c["ws"], gid)}  # fmt: skip
    rid = c["rid"]
    return {"task": "routine", "subject": rid, "text": c["packet"],
            "pv": routine_packet.PROMPT_VERSION, "action": ["ai", "routines", "write", rid],
            "check": lambda a: routines.check(a, c["facts"], c["ws"], rid)}  # fmt: skip


def _carry(c: dict[str, Any], sp: dict[str, Any], got: dict[str, Any], qkey: str | None) -> Any:
    from rc64.ai import calls, carry, packet_archive  # noqa: PLC0415

    rec = carry.carried(sp["task"], sp["subject"], sp["text"], sp["pv"], got, [sp["action"]],
                        qkey)  # fmt: skip
    c["store"].put(rec, sp["text"])
    packet_archive.save(c["ws"].root, c["key"], sp["text"])
    if sp["task"] == "routine":  # the verdict on the same answer comes with it
        from rc64.cli_routines import _verify_key  # noqa: PLC0415

        old = packet_archive.load(c["ws"].root, got["from"]) or ""
        from rc64.ai import answers  # noqa: PLC0415

        v = answers.lookup(c["store"], _verify_key(old, got["prev"]["answer"])[0])
        if v is not None:
            vkey, body = _verify_key(sp["text"], got["prev"]["answer"])
            vrec = carry.carried("routine-verify", sp["subject"], body, sp["pv"],
                                 {**got, "prev": v, "from": v["key"]}, [], qkey)  # fmt: skip
            c["store"].put(vrec, body)
    calls.append(calls.log_path(c["ws"].root),
                 calls.entry(sp["task"], sp["subject"], key=c["key"], tier=rec["tier"],
                             model=rec["model"], effort=rec["effort"],
                             source="carried"))  # fmt: skip
    return rec


def moved(c: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """On a key miss: (the carried record now stored for the key, or None; the triage info for
    the packet's output, or None for a first ask)."""
    from rc64.ai import answers, carry, packet_files  # noqa: PLC0415

    if answers.mode() == "replay":
        return None, None
    sp = _spec(c)
    got = carry.assess(c["ws"].root, c["store"], sp["task"], sp["subject"], sp["text"],
                       c["key"], sp["check"], sp["pv"])  # fmt: skip
    if got is None:
        return None, None
    o = carry.outcome(c["store"], sp["task"], sp["subject"], got)
    info: dict[str, Any] = {"decision": got["decision"], "do": o["do"], "from": got["from"],
            "reasons": got["reasons"],
            **({k: o[k] for k in ("parts", "why") if k in o})}  # fmt: skip
    if o["do"] == "carry":
        rec = _carry(c, sp, got, o.get("question_key"))
        return rec, {**info, "carried": True}
    if o["do"] == "reask":
        was = carry.top_tier(c["store"], sp["task"], sp["subject"]) or ""
        rk = carry.reask_record(sp["task"], sp["subject"], sp["text"], got, was or None)
        if answers.lookup(c["store"], rk["key"]) is None:
            c["store"].put(rk, sp["text"])
        from rc64.ai import tiers  # noqa: PLC0415

        if was in tiers.TIER_NAMES and tiers.TIER_NAMES.index(was) > tiers.TIER_NAMES.index(
                c["task"]["base_tier"]):  # fmt: skip
            info["start_tier"] = was  # (the packet's context is made again at that tier)
    if o["do"] == "ask":
        tier = c["cfg"].check_tier("triage", c["task"]["tier"])
        d = packet_files.sealed_dir(o["question_key"], {
            "workspace": str(c["ws"].root), "routine": sp["subject"], "check": "triage",
            "key": o["question_key"]})  # fmt: skip
        out = d / "triage-packet.txt"
        parts = packet_files.write_parts(out, o["question"])
        info.update(question_packet=[str(x) for x in parts], question_key=o["question_key"],
                    answer_file=str(d / "triage.json"), agent=AGENT, tier=tier.name,
                    model=tier.model_id, agent_model=tier.agent_model,
                    effort=tier.effort)  # fmt: skip
    return None, info


def cmd_triage(args: argparse.Namespace) -> int:  # noqa: PLR0911
    from rc64.ai import answers, calls, carry, packet_files  # noqa: PLC0415
    from rc64.cli_routines import _read, _tokens  # noqa: PLC0415

    try:
        if args.what == "variables":
            from rc64.cli_variables import _context as vctx  # noqa: PLC0415

            c = vctx(args)
        elif args.what == "data":
            from rc64.cli_data import _context as dctx  # noqa: PLC0415

            c = dctx(args)
        else:
            from rc64.cli_routines import _context  # noqa: PLC0415

            c = _context(args)
        if answers.lookup(c["store"], c["key"]) is not None:
            print(f"{args.subject}: the store already answers this packet (hit)")
            return 0
        sp = _spec(c)
        if not args.answer:
            _rec, info = moved(c)
            print(json.dumps(info, indent=1) if args.json else _text(sp["subject"], info))
            return 0
        got = carry.assess(c["ws"].root, c["store"], sp["task"], sp["subject"], sp["text"],
                           c["key"], sp["check"], sp["pv"])  # fmt: skip
        o = carry.outcome(c["store"], sp["task"], sp["subject"], got) if got else {"do": "ask?"}
        if o["do"] != "ask":
            print(f"rc64 ai {args.what} triage: no question is open ({o['do']})", file=sys.stderr)
            return 2
        packet_files.same_question(args.answer, o["question_key"])
        answer, err = _read(args.answer)
        from rc64.ai.overview import Finding  # noqa: PLC0415

        found = [Finding("schema", "answer", err)] if err else carry.check_question(
            answer, sp["subject"])  # fmt: skip
        tier = c["cfg"].check_tier("triage", c["task"]["tier"])
        tokens = _tokens(args.tokens, args.agent)
        outcome = "refused" if found else "accepted"
        rec = answers.make(carry.TASKS[sp["task"]], sp["subject"], o["question"], answer,
                           prompt_version=carry.VERSION, model=tier.model_id, tier=tier.name,
                           effort=tier.effort, tokens=tokens, outcome=outcome)  # fmt: skip
        c["store"].put(rec, o["question"])
        calls.append(calls.log_path(c["ws"].root),
                     calls.entry(carry.TASKS[sp["task"]], sp["subject"], run=args.run,
                                 key=rec["key"], tier=tier.name, model=tier.model_id,
                                 effort=tier.effort, tokens=tokens, outcome=outcome,
                                 source="live", agent=args.agent))  # fmt: skip
    except (WorkspaceError, answers.AnswerError, KeyError, OSError) as exc:
        print(f"rc64 ai {args.what} triage: {exc}", file=sys.stderr)
        return 2
    if found:
        for f in found:
            print(f.text())
        print(f"rc64 ai {args.what} triage: refused", file=sys.stderr)
        return 1
    _rec, info = moved(c)
    print(_text(sp["subject"], info or {}))
    return 0


def _text(subject: str, info: dict[str, Any] | None) -> str:
    if not info:
        return f"{subject}: no earlier answer (a first ask)"
    out = [f"{subject}: triage {info['decision']} -> {info['do']} (from {info['from']})"]
    out += [f"  {r}" for r in info["reasons"][:12]]
    if info["do"] == "ask":
        out.append(f"  question {' '.join(info['question_packet'])} -> {info['answer_file']}; "
                   f"agent {info['agent']} at {info['tier']} ({info['agent_model']} "
                   f"{info['effort']})")  # fmt: skip
    if info["do"] == "reask" and info.get("parts"):
        out.append(f"  the question said yes: {', '.join(info['parts'])}: {info.get('why')}")
    return "\n".join(out)


# ---- the round's estimate ----------------------------------------------------------------------


def last_pass(
    recs: list[dict[str, Any]], task: str, subject: str, key: str
) -> list[dict[str, Any]]:
    """The records an earlier answer's ask cost: from the first attempt under its key on, the
    attempts, verdicts and checks of the subject."""
    tasks = UNIT if task == "routine" else (task,)
    by = {r.get("key"): r for r in recs if r.get("task") == task}
    seen = set()
    while key in by and by[key].get("source") == "carried" and key not in seen:
        seen.add(key)  # (a carried answer cost what the answer it came from cost)
        key = str(by[key]["carried"]["from"])
    mine = [(i, r) for i, r in enumerate(recs) if r.get("subject") == subject
            and r.get("task") in tasks and r.get("source") != "carried"]  # fmt: skip
    start = next((i for i, r in mine if r["task"] == task and r["key"] == key), None)
    if start is None:
        return []
    return [r for i, r in mine if i >= start]


def estimate(ws: Workspace, what: str, subjects: list[str] | None = None) -> dict[str, Any]:
    """Per subject left to ask: `hit`, `first`, `carry`, `question` or `reask`, and the calls
    and output tokens with and without the triage (a full re-ask: the earlier answer's whole
    last pass)."""
    from rc64.ai import answers, carry, plan, routine_queue  # noqa: PLC0415
    from rc64.semantics import rewritten  # noqa: PLC0415

    facts = rewritten.load(ws)
    store = answers.Store(answers.store_path(ws.root, None))
    recs = store.records()
    if subjects is None:
        if what == "variables":
            from rc64.cli_variables import queue_rows  # noqa: PLC0415

            subjects = [r["group"] for r in queue_rows(ws, facts) if not r["written"]]
        elif what == "data":
            from rc64.cli_data import queue_rows as dq  # noqa: PLC0415

            subjects = [r["group"] for r in dq(ws, facts) if not r["written"]]
        else:
            subjects = [r["subject"] for r in routine_queue.state(facts, ws.semantics(), ws.root)
                        if not r["done"]]  # fmt: skip
    cfg = plan.load_tiers(None)
    rows = []
    unchanged: set[str] = set()  # (subjects carried or questioned so far, in queue order)
    for s in subjects:
        ns = argparse.Namespace(workspace=str(ws.root), routine=s, group=s, store=None,
                                tiers=None)  # fmt: skip
        if what == "variables":
            from rc64.cli_variables import _context as vctx  # noqa: PLC0415

            c = vctx(ns, facts)
        elif what == "data":
            from rc64.cli_data import _context as dctx  # noqa: PLC0415

            c = dctx(ns, facts)
        else:
            from rc64.cli_routines import _context  # noqa: PLC0415

            c = _context(ns)
        c["cfg"] = cfg
        row: dict[str, Any] = {"subject": s}
        if answers.lookup(store, c["key"]) is not None:
            rows.append({**row, "do": "hit", "full": (0, 0), "triage": (0, 0)})
            continue
        sp = _spec(c)
        got = carry.assess(ws.root, store, sp["task"], s, sp["text"], c["key"], sp["check"],
                           sp["pv"])  # fmt: skip
        if got is None:
            # a first ask: not counted, but for the data pass (all first asks on its first
            # round): one call at the measured mean output of a data answer
            one = (1, FIRST_DATA_OUT) if what == "data" else (0, 0)
            rows.append({**row, "do": "first", "full": one, "triage": one})
            continue
        lp = last_pass(recs, sp["task"], s, got["from"])
        full = (len(lp), sum(r["tokens"]["output"] for r in lp))
        if "triage" in got and got["triage"].decision == got["decision"]:
            # callees this round carries (or questions) keep their drafts: their changes go
            got = {**got, "decision": got["triage"].settled(unchanged).decision}
        do = carry.outcome(store, sp["task"], s, got)["do"]
        if do in ("carry", "ask"):
            unchanged.add(s)
        tri = {"carry": (0, 0), "reask": full, "ask": (1, QUESTION_OUT)}.get(do, full)
        rows.append({**row, "do": "question" if do == "ask" else do, "full": full,
                     "triage": tri, "reasons": got["reasons"][:3]})  # fmt: skip
    return {"what": what, "rows": rows,
            "full": [sum(r["full"][i] for r in rows) for i in (0, 1)],
            "triage": [sum(r["triage"][i] for r in rows) for i in (0, 1)]}  # fmt: skip


def estimate_lines(e: dict[str, Any]) -> list[str]:
    from collections import Counter  # noqa: PLC0415

    n = Counter(r["do"] for r in e["rows"])
    fc, fo = e["full"]
    tc, to = e["triage"]
    share = f"{(fc - tc) / fc:.0%}" if fc else "-"
    return [
        f"re-ask round ({e['what']}): {len(e['rows'])} left; " + ", ".join(
            f"{k} {n[k]}" for k in ("hit", "carry", "question", "reask", "first") if n[k]),
        f"estimate: {tc} calls, {to:,} output tokens with the triage; a full re-ask {fc} calls, "
        f"{fo:,} output tokens; the triage saves {fc - tc} calls ({share}), "
        f"{fo - to:,} output tokens (a question that says yes adds its re-ask; "
        + (f"a first ask is one call at about {FIRST_DATA_OUT:,} output tokens)"
           if e["what"] == "data" else "first asks are not counted)"),
    ]  # fmt: skip


def cmd_reask(args: argparse.Namespace) -> int:
    try:
        ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
        es = [estimate(ws, w) for w in (("routines", "variables") if args.what == "both"
                                         else (args.what,))]  # fmt: skip
    except (WorkspaceError, KeyError) as exc:
        print(f"rc64 ai reask: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(es, indent=1))
        return 0
    for e in es:
        print("\n".join(estimate_lines(e)))
        for r in e["rows"]:
            if r["do"] not in ("hit",):
                print(f"  {r['subject']:14} {r['do']:8} full {r['full'][0]} calls "
                      f"{r['full'][1]:,} out; {'; '.join(r.get('reasons', []))[:140]}")  # fmt: skip
    return 0


def add_triage(sub: argparse._SubParsersAction, what: str) -> None:  # type: ignore[type-arg]
    p = sub.add_parser("triage", help="a moved answer: carry, the cheap question, or re-ask")
    p.add_argument(
        "subject", help={"routines": "r:$XXXX", "variables": "cell:$XXXX"}.get(what, "data:$XXXX")
    )
    p.add_argument("workspace", nargs="?")
    p.add_argument("--store", help="answer store (default .rc64/ai/answers.jsonl)")
    p.add_argument("--tiers", metavar="FILE", help="another tier file")
    p.add_argument("--answer", metavar="FILE", help="the change-judge's answer: record it")
    p.add_argument("--agent", help="the subagent id (tokens from its transcript)")
    p.add_argument("--tokens", help='JSON {"input":..,"output":..,"cache_read":..}')
    p.add_argument("--run")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=_bind, what=what)


def _bind(args: argparse.Namespace) -> int:
    if args.what in ("variables", "data"):
        args.group = args.subject
    else:
        args.routine = args.subject
    return cmd_triage(args)


def add_reask(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    p = sub.add_parser("reask", help="a re-ask round's estimated calls and tokens, with triage")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--pass", dest="what", choices=("routines", "variables", "data", "both"),
                   default="both")  # fmt: skip
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_reask)

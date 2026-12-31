"""`rc64 ai bugs`: the bug hunt's side of the AI layer: the static signals,
the plan with its cost, one packet per routine, the free checks, the store, the records, the
reproductions on VICE. No model is called here; agents never start VICE, `test` does."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from rc64.cli_docs_ai import MISS, REFUSED, REPLAY_MISS, _read
from rc64.store.workspace import Workspace, WorkspaceError

ANSWER_TOKENS = 5000
RUN_SECONDS = 25  # a VICE run of a few hundred frames on a quiet machine


def _ws(path: str | None) -> Workspace:
    from rc64.cli_docs_ai import _ws as find  # noqa: PLC0415

    return find(path)


def _context(args: argparse.Namespace) -> dict[str, Any]:
    from rc64.ai import answers, bug_packet, bugs, plan  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415
    from rc64.semantics import rewritten  # noqa: PLC0415

    ws = _ws(args.workspace)
    facts = Facts.load(ws)
    try:
        rid = bug_packet.rid_of(args.routine, facts)
    except ValueError as exc:
        raise WorkspaceError(str(exc)) from exc
    facts = rewritten.load_after(ws, bugs.current(facts.semantics, rid))
    base = bug_packet.base(ws, facts, rid)
    base_key = answers.key(bug_packet.TASK, base, bug_packet.PROMPT_VERSION)
    text = bug_packet.build(ws, facts, rid, base_key)
    key = answers.key(bug_packet.TASK, text, bug_packet.PROMPT_VERSION)
    cfg = plan.load_tiers(Path(args.tiers) if getattr(args, "tiers", None) else None)
    rows = plan.build(ws, cfg, ["bugs"], facts, {("bugs", rid): key})
    row = next((r for r in rows if r["subject"] == rid), None)
    if row is None:
        raise WorkspaceError("no bugs task: write the overview first (/re-overview)")
    store = answers.Store(answers.store_path(ws.root, getattr(args, "store", None)))
    return {"ws": ws, "facts": facts, "subject": rid, "packet": text, "key": key,
            "base_key": base_key, "store": store, "cfg": cfg, "task": row}  # fmt: skip


def answer_dir(ws: Workspace, rid: str) -> Path:
    return ws.dir / "ai" / "bugs" / rid.removeprefix("r:$")


def state(c: dict[str, Any]) -> str:
    from rc64.ai import answers, bugs  # noqa: PLC0415

    rec = bugs.current(c["facts"].semantics, c["subject"])
    if rec is not None and rec["key"] == c["key"]:
        return "written"
    got = answers.lookup(c["store"], c["key"])
    return "hit" if got is not None and got["outcome"] == "accepted" else "ask"


def cmd_signals(args: argparse.Namespace) -> int:
    from rc64.ai import bug_signals  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415

    try:
        facts = Facts.load(_ws(args.workspace))
    except WorkspaceError as exc:
        print(f"rc64 ai bugs signals: {exc}", file=sys.stderr)
        return 2
    fac = bug_signals.factors()
    rows, miss = bug_signals.compute(facts, fac)
    if args.json:
        print(json.dumps({"signals": [s.row() for s in rows], "unknown": miss,
                          "threshold": fac["threshold"]}, indent=1))  # fmt: skip
        return 0
    for s in rows:
        print(f"{s.strength:3} {s.id} {s.routine}: {s.why}")
    for line in count_lines(rows, miss, int(fac["threshold"])):
        print(line)
    return 0


def count_lines(rows: list[Any], miss: dict[str, int], threshold: int) -> list[str]:
    from rc64.ai import bug_signals  # noqa: PLC0415

    out = []
    for kind in bug_signals.KINDS:
        mine = [s.strength for s in rows if s.kind == kind]
        strong, mid = sum(x >= 60 for x in mine), sum(30 <= x < 60 for x in mine)
        out.append(f"{kind}: {len(mine)} (strong {strong}, medium {mid}, weak "
                   f"{len(mine) - strong - mid}); {miss[kind]} site(s) with an unknown "
                   "fact")  # fmt: skip
    below = sum(s.strength < threshold for s in rows)
    return [*out, f"threshold {threshold}: {len(rows) - below} at or above, {below} below"]


def _wanted(text: str | None, facts: Any) -> set[str] | None:
    from rc64.ai import bug_packet  # noqa: PLC0415

    if not text:
        return None
    return {bug_packet.rid_of(r.strip(), facts) for r in text.split(",") if r.strip()}


def plan_rows(ws: Workspace, args: argparse.Namespace) -> list[dict[str, Any]]:
    from rc64.ai import bug_packet, bugs  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415

    facts = Facts.load(ws)
    only = _wanted(getattr(args, "routines", None), facts)
    rows = []
    for rid, sigs in bug_packet.routines(ws, facts, also=only or ()).items():
        if only is not None and rid not in only:
            continue
        c = _context(argparse.Namespace(workspace=str(ws.root), routine=rid,
                                        store=getattr(args, "store", None),
                                        tiers=getattr(args, "tiers", None)))  # fmt: skip
        st, t = state(c), c["task"]
        rec = bugs.current(facts.semantics, rid) or {}
        left = [x for v in rec.get("verdicts", []) if v["verdict"] == "bug"
                for x in ("test", "forced") if v.get(x) and not v.get(f"{x}_result")]  # fmt: skip
        rows.append({
            "routine": rid, "signals": len(sigs), "strongest": max((s.strength for s in sigs),
                                                                   default=0),
            "state": st, "tier": t["tier"], "model": t["model"], "effort": t["effort"],
            "packet_chars": len(c["packet"]), "tests_left": len(left),
            "tokens": len(c["packet"]) // 4 + ANSWER_TOKENS if st == "ask" else 0,
        })  # fmt: skip
    return rows


def cmd_plan(args: argparse.Namespace) -> int:
    from rc64.ai import bug_signals  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415

    try:
        ws = _ws(args.workspace)
        rows = plan_rows(ws, args)
        fac = bug_signals.factors()
        sigs, miss = bug_signals.compute(Facts.load(ws), fac)
    except (WorkspaceError, ValueError, KeyError) as exc:
        print(f"rc64 ai bugs plan: {exc}", file=sys.stderr)
        return 2
    asks = [r for r in rows if r["state"] == "ask"]
    runs = sum(r["tests_left"] for r in rows)
    total = {"calls": len(asks), "tokens": sum(r["tokens"] for r in asks), "vice_runs": runs}
    if args.json:
        print(json.dumps({"routines": rows, **total}, indent=1))
        return 0
    for line in count_lines(sigs, miss, int(fac["threshold"])):
        print(line)
    if args.routines:
        print(f"only the routines given: {args.routines}")
    for r in rows:
        print(f"{r['routine']} {r['state']:8} {r['signals']} signal(s), strongest "
              f"{r['strongest']}, "
              f"{r['tier']} ({r['model']} {r['effort']}), packet {r['packet_chars']:,} chars"
              + (f", about {r['tokens']:,} tokens" if r["tokens"] else ""))  # fmt: skip
    print(f"{total['calls']} call(s), about {total['tokens']:,} tokens (a moved answer may be "
          f"carried by the triage; one fix round per routine with a refuted forced test); {runs} "
          f"VICE run(s) of written tests left, about {runs * RUN_SECONDS // 60 + bool(runs)} min; "
          "expect up to two runs per new bug")  # fmt: skip
    return 0


def bugs_status(ws: Workspace, only: set[str] | None = None) -> dict[str, Any]:
    """The bugs pass for a batch: the routines left, strongest first."""
    args = argparse.Namespace(routines=",".join(sorted(only)) if only else None)
    rows = plan_rows(ws, args)
    left = [{"subject": r["routine"], **({"write_only": True} if r["state"] == "hit" else {})}
            for r in rows if r["state"] != "written"]  # fmt: skip
    return {"left": left, "order": [r["subject"] for r in left], "waiting": [], "given_up": [],
            "done": len(rows) - len(left), "variables": True, "fixpoint": not left}  # fmt: skip


def cmd_packet(args: argparse.Namespace) -> int:
    from rc64.ai import answers, bug_packet, packet_files  # noqa: PLC0415
    from rc64.cli_program_triage import moved  # noqa: PLC0415
    from rc64.semantics.shown import packet_text  # noqa: PLC0415

    try:
        c = _context(args)
        hit, tri = answers.lookup(c["store"], c["key"]) is not None, None
        if not hit:
            got, tri = moved(bug_packet.TASK, c)
            hit = got is not None
    except (WorkspaceError, answers.AnswerError) as exc:
        print(f"rc64 ai bugs packet: {exc}", file=sys.stderr)
        return 2
    out = answer_dir(c["ws"], c["subject"]) / "packet.txt"
    shown = packet_text(lambda: bug_packet.build(c["ws"], c["facts"], c["subject"], c["base_key"]))
    parts = packet_files.write_parts(out, shown)
    mine = out.with_name("answer.json")
    first = answers.lookup(c["store"], c["base_key"]) if c["key"] != c["base_key"] else None
    if not hit and first is not None and not mine.is_file():  # (a fix round edits it)
        mine.write_text(json.dumps(first["answer"], indent=1, ensure_ascii=False) + "\n",
                        encoding="utf-8")  # fmt: skip
    t, mode = c["task"], answers.mode()
    info = {"routine": c["subject"], "packet_parts": [str(p) for p in parts],
            "answer_file": str(mine), "chars": len(shown), "key": c["key"],
            "answer": "hit" if hit else "ask", "mode": mode, "triage": tri,
            **{k: t[k] for k in ("tier", "model", "agent_model", "effort", "agent",
                                 "attempts_left", "state")}}  # fmt: skip
    if args.json:
        print(json.dumps(info, indent=1))
    else:
        print(f"packet {out} ({info['chars']:,} chars, {len(parts)} part(s)): {info['answer']}, "
              f"{t['tier']} ({t['agent_model']} {t['effort']})")  # fmt: skip
    return REPLAY_MISS if not hit and mode == "replay" else 0


def _findings(c: dict[str, Any], answer: Any, err: str | None) -> list[Any]:
    from rc64.ai import bugs  # noqa: PLC0415
    from rc64.ai.overview import Finding  # noqa: PLC0415

    if err:
        return [Finding("schema", "answer", err)]
    return bugs.check(answer, c["ws"], c["facts"], c["subject"])


def cmd_check(args: argparse.Namespace) -> int:
    try:
        c = _context(args)
        found = _findings(c, *_read(args.answer))
    except (WorkspaceError, OSError) as exc:
        print(f"rc64 ai bugs check: {exc}", file=sys.stderr)
        return 2
    for f in found:
        print(f.text())
    print("ok: every check passes" if not found else f"refused: {len(found)} finding(s)")
    return REFUSED if found else 0


def cmd_record(args: argparse.Namespace) -> int:
    from rc64.ai import answers, bug_packet, calls, packet_archive, tiers, transcripts  # noqa: PLC0415

    try:
        c = _context(args)
        answer, err = _read(args.answer)
        found = _findings(c, answer, err)
        outcome = "refused" if found else "accepted"
        tokens = json.loads(args.tokens) if args.tokens else None
        if tokens is None and args.agent:
            tokens = transcripts.usage(transcripts.find_agent(args.agent))["tokens"]
        task, rid = c["task"], c["subject"]
        events = tiers.task_events(c["ws"].root, task["kind"], rid, c["key"])
        tier = c["cfg"].by_name[tiers.fold(c["cfg"], task["base_tier"], events).tier]
        rec = answers.make(
            bug_packet.TASK, rid, c["packet"], answer, prompt_version=bug_packet.PROMPT_VERSION,
            actions=[] if found else [["ai", "bugs", "write", rid], ["ai", "bugs", "test", rid]],
            model=tier.model_id, tier=tier.name, effort=tier.effort, tokens=tokens,
            outcome=outcome,
        )  # fmt: skip
        tiers.attempt(c["cfg"], c["ws"].root, task, events, outcome, run=args.run, key=c["key"],
                      evidence="; ".join(f.text() for f in found[:6]) or None)  # fmt: skip
        c["store"].put(rec, c["packet"])
        packet_archive.save(c["ws"].root, c["key"], c["packet"])
        calls.append(calls.log_path(c["ws"].root),
                     calls.entry(bug_packet.TASK, rid, run=args.run, key=c["key"], tier=tier.name,
                                 model=tier.model_id, effort=tier.effort, tokens=tokens,
                                 outcome=outcome, source="live", agent=args.agent))  # fmt: skip
    except (tiers.TierError, answers.AnswerError, transcripts.TranscriptError) as exc:
        print(f"rc64 ai bugs record: refused: {exc}", file=sys.stderr)
        return REFUSED
    except (WorkspaceError, OSError, json.JSONDecodeError) as exc:
        print(f"rc64 ai bugs record: {exc}", file=sys.stderr)
        return 2
    for f in found:
        print(f.text())
    print(f"recorded {outcome} at {tier.name} ({tier.effort}) under {c['key']}")
    return REFUSED if found else 0


def write_one(c: dict[str, Any], run: str | None = None) -> tuple[int, str]:
    from rc64.ai import answers, bug_packet, bugs, calls, merged, packet_archive  # noqa: PLC0415

    rec, mode = answers.lookup(c["store"], c["key"]), answers.mode()
    if rec is None:
        return (REPLAY_MISS if mode == "replay" else MISS), f"no recorded answer for {c['key']}"
    if rec["outcome"] != "accepted":
        return REFUSED, f"the stored answer was {rec['outcome']}"
    new = bugs.write(c["ws"], c["facts"], c["subject"], merged.cites(rec["answer"], c["facts"]),
                     c["key"], c["base_key"])  # fmt: skip
    packet_archive.save(c["ws"].root, c["key"], c["packet"])
    calls.append(calls.log_path(c["ws"].root),
                 calls.entry(bug_packet.TASK, c["subject"], run=run, key=c["key"],
                             tier=rec["tier"], model=rec["model"], effort=rec["effort"],
                             outcome="accepted",
                             source="replay" if mode == "replay" else "cache"))  # fmt: skip
    n = sum(v["verdict"] == "bug" for v in new["verdicts"])
    return 0, f"wrote version {new['version']}: {n} bug(s) of {len(new['verdicts'])} verdict(s)"


def _each(args: argparse.Namespace, facts: Any, ws: Workspace) -> list[str]:
    from rc64.ai import bug_packet  # noqa: PLC0415

    if args.routines:
        return [bug_packet.rid_of(r, facts) for r in args.routines]
    return list(bug_packet.routines(ws, facts))


def cmd_write(args: argparse.Namespace) -> int:
    from rc64.ai import bugs  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415

    worst = 0
    try:
        ws = _ws(args.workspace)
        rids = _each(args, Facts.load(ws), ws)
        for rid in rids:
            args.routine = rid
            try:
                code, msg = write_one(_context(args), args.run)
            except bugs.BugsError as exc:
                code, msg = REFUSED, "; ".join(f.text() for f in exc.findings)
            print(f"{rid}: {msg}", file=sys.stderr if code else sys.stdout)
            worst = max(worst, 0 if code == MISS and not args.routines else code)
    except (WorkspaceError, ValueError, OSError) as exc:
        print(f"rc64 ai bugs write: {exc}", file=sys.stderr)
        return 2
    return worst


def cmd_test(args: argparse.Namespace) -> int:
    from rc64.ai import answers, bugs, calls, claim_tests, poke_tests  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415

    try:
        ws = _ws(args.workspace)
        facts = Facts.load(ws)
        store = answers.Store(answers.store_path(ws.root, args.store))
        rids = _each(args, facts, ws) if args.routines else list(bugs.records(facts.semantics))
        bugs.ahead(ws, facts.semantics, store, rids)
        for rid in rids:
            for r in bugs.test(ws, Facts.load(ws), store, rid):
                calls.append(calls.log_path(ws.root),
                             calls.entry(claim_tests.TASK, f"claim:{r['bug']}", run=args.run,
                                         key=r["key"], model="tool", outcome="accepted",
                                         source=r["source_run"]))  # fmt: skip
                print(f"{rid} {r['bug']} {r['test']}: {r['verdict']} ({r['reason']})", flush=True)
    except poke_tests.TestMiss as exc:
        print(f"rc64 ai bugs test: {exc}", file=sys.stderr)
        return REPLAY_MISS
    except (WorkspaceError, ValueError) as exc:
        print(f"rc64 ai bugs test: {exc}", file=sys.stderr)
        return 2
    return show(ws)


def show(ws: Workspace) -> int:
    from rc64.ai import bugs  # noqa: PLC0415

    n: dict[str, int] = {}
    for rid, rec in bugs.records(ws.semantics()).items():
        for v in rec["verdicts"]:
            st = v.get("bug_status") or v["verdict"]
            n[st] = n.get(st, 0) + 1
            if v["verdict"] == "bug":
                print(f"{rid} {st}: {v['title']} ({v['bug_why']})")
        if rec.get("fix") and rec["round"] == 1:
            print(f"{rid} fix round open: {len(rec['fix']['refuted'])} test(s) to correct")
    print("bug hunt: " + (", ".join(f"{k} {v}" for k, v in sorted(n.items())) or "nothing written"))
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    try:
        return show(_ws(args.workspace))
    except WorkspaceError as exc:
        print(f"rc64 ai bugs show: {exc}", file=sys.stderr)
        return 2


def add(s: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    from rc64.cli_program_triage import add as add_triage  # noqa: PLC0415

    b = s.add_parser("bugs", help="the bug hunt: signals, plan, packet, check, record, write, test")
    bs = b.add_subparsers(dest="bugs_cmd", required=True)
    for name, fn, hlp in (("signals", cmd_signals, "places the facts leave room for a bug"),
                          ("plan", cmd_plan, "the routines to ask, calls, tokens, VICE runs"),
                          ("show", cmd_show, "the bugs found and their status")):  # fmt: skip
        p = bs.add_parser(name, help=hlp)
        p.add_argument("workspace", nargs="?")
        if name != "show":
            p.add_argument("--json", action="store_true")
        if name == "plan":
            p.add_argument(
                "--routines",
                metavar="R,...",
                help="only these routines (one with no signal is read all the same)",
            )
            p.add_argument("--store")
            p.add_argument("--tiers", metavar="FILE")
        p.set_defaults(func=fn)
    for name, fn, hlp in (("packet", cmd_packet, "a routine's packet (a moved answer is triaged)"),
                          ("check", cmd_check, "the free checks on an answer file"),
                          ("record", cmd_record, "store one model attempt")):  # fmt: skip
        p = bs.add_parser(name, help=hlp)
        p.add_argument("routine")
        if name != "packet":
            p.add_argument("answer", help="the answer file (- for stdin)")
        p.add_argument("workspace", nargs="?")
        p.add_argument("--store")
        p.add_argument("--tiers", metavar="FILE")
        if name == "packet":
            p.add_argument("--json", action="store_true")
        if name == "record":
            for o in ("--agent", "--tokens", "--run"):
                p.add_argument(o)
        p.set_defaults(func=fn)
    for name, fn, hlp in (("write", cmd_write, "the records from the store"),
                          ("test", cmd_test, "the bugs' tests on VICE (or stored)")):  # fmt: skip
        p = bs.add_parser(name, help=hlp)
        p.add_argument("routines", nargs="*")
        p.add_argument("--workspace", "-w")
        p.add_argument("--store")
        p.add_argument("--tiers", metavar="FILE")
        p.add_argument("--run")
        p.set_defaults(func=fn)
    add_triage(_Routine(bs), "bugs")  # type: ignore[arg-type]


class _Routine:
    """`cli_program_triage.add`'s parser with the routine in front."""

    def __init__(self, sub: Any) -> None:
        self.sub = sub

    def add_parser(self, name: str, **kw: Any) -> argparse.ArgumentParser:
        p: argparse.ArgumentParser = self.sub.add_parser(name, **kw)
        p.add_argument("routine")
        return p

"""`rc64 ai rewrite`: the final rewrite's deterministic side.

`queue` lists the contexts, what each has to settle and why; `estimate` states the calls and
tokens left; `packet CONTEXT` builds a context's packet and says whether the store answers it (a
moved answer is triaged); `check` runs the free checks and the byte gate; `record` stores one
model attempt under the packet's key and moves the ladder; `write` makes the final write from an
answer file or the store, or of every context the store answers; `status` says what is written,
moved or left and whose prediction to ask again; `show` prints what a context changed. After the
last context: `rc64 analyze`, `rc64 build`, `rc64 docs`, `rc64 verify`. No model calls here.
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
OUT_BASE = 6000  # (the rough size of an answer: provisional)
OUT_EACH = 150


def _ws(arg: str | None) -> Workspace:
    return Workspace.find(Path(arg) if arg else Path.cwd())


def scene(ws: Workspace, facts: Any = None) -> Any:
    from rc64.ai.rewrite_select import Scene  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415
    from rc64.semantics import rewritten  # noqa: PLC0415

    return Scene.of(ws, rewritten.base_facts(facts if facts is not None else Facts.load(ws)))


def final_facts(ws: Workspace) -> Any:
    """The facts with today's names, the rewrite's among them (before the next analysis too)."""
    from rc64.facts import Facts  # noqa: PLC0415
    from rc64.semantics import rewritten, tables  # noqa: PLC0415

    f = Facts.load(ws)
    return tables.joined(rewritten.relabel(f, f.semantics))


def contexts(s: Any) -> list[str]:
    from rc64.ai import docs_write  # noqa: PLC0415
    from rc64.ai.rewrite_select import DOCS  # noqa: PLC0415
    from rc64.semantics import rewritten  # noqa: PLC0415

    # (pages written after the rewrite use its words already)
    has = rewritten.before_it(*(docs_write.current(s.facts.semantics, d)
                                for d in ("workings", "interesting", "bugs")))  # fmt: skip
    return [*s.contexts, *([DOCS] if has else [])]


def _context(args: argparse.Namespace, s: Any = None) -> dict[str, Any]:
    from rc64.ai import answers, plan, rewrite_docs, rewrite_packet  # noqa: PLC0415
    from rc64.ai.rewrite_select import DOCS  # noqa: PLC0415

    ws = _ws(args.workspace)
    s = s if s is not None else scene(ws)
    ctx = args.context
    if ctx not in contexts(s):
        raise WorkspaceError(f"no context {ctx!r}: one of {', '.join(contexts(s))}")
    facts = final_facts(ws) if ctx == DOCS else s.facts
    text = rewrite_docs.build(s, facts) if ctx == DOCS else rewrite_packet.build(s, ctx)
    name = f"rewrite-{ctx}"
    key = answers.key(name, text, rewrite_packet.PROMPT_VERSION)
    store = answers.Store(answers.store_path(ws.root, getattr(args, "store", None)))
    cfg = plan.load_tiers(Path(args.tiers) if getattr(args, "tiers", None) else None)
    rows = plan.build(ws, cfg, ["rewrite"], s.facts, {("rewrite", f"rewrite:{ctx}"): key})
    row = next((r for r in rows if r["subject"] == f"rewrite:{ctx}"), None)
    if row is None:
        raise WorkspaceError("no rewrite task: write the architecture first (/re-integrate)")
    return {"ws": ws, "scene": s, "facts": facts, "ctx": ctx, "name": name,
            "packet": text, "key": key, "store": store, "cfg": cfg, "task": row}  # fmt: skip


def _read(path: str) -> tuple[Any, str | None]:
    text = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    try:
        return json.loads(text), None
    except json.JSONDecodeError as exc:
        return text, f"not JSON: {exc.msg} at line {exc.lineno}"


def _findings(c: dict[str, Any], answer: Any, err: str | None, gate: bool = True) -> list[Any]:
    """Every finding on an answer; the byte gate last, on one that passes the rest."""
    from rc64.ai import rewrite, rewrite_docs, rewrite_write  # noqa: PLC0415
    from rc64.ai.overview import Finding  # noqa: PLC0415
    from rc64.ai.rewrite_select import DOCS  # noqa: PLC0415

    if err:
        return [Finding("schema", "answer", err)]
    if c["ctx"] == DOCS:
        return rewrite_docs.check(answer, c["facts"])
    found = rewrite.check(answer, c["scene"], c["ctx"])
    if found or not gate:
        return found
    s = c["scene"]
    return rewrite_write.gate(s, rewrite.candidate(s, c["ctx"], answer, s.ws.semantics()))


def answer_dir(ws: Workspace, ctx: str) -> Path:
    return ws.dir / "ai" / "rewrite" / ctx


def state(c: dict[str, Any]) -> str:
    from rc64.ai import answers, rewrite_write  # noqa: PLC0415

    rec = rewrite_write.current(c["ws"].semantics(), c["ctx"])
    if rec is not None and rec.get("key") == c["key"]:
        return "written"
    got = answers.lookup(c["store"], c["key"])
    return "hit" if got is not None and got.get("outcome") == "accepted" else "ask"


def cmd_queue(args: argparse.Namespace) -> int:
    from rc64.ai import rewrite_write  # noqa: PLC0415
    from rc64.ai.rewrite_select import settle  # noqa: PLC0415

    try:
        s = scene(_ws(args.workspace))
    except (WorkspaceError, KeyError) as exc:
        print(f"rc64 ai rewrite queue: {exc}", file=sys.stderr)
        return 2
    rows = rewrite_write.counts(s)
    if args.json:
        for r in rows:
            r["subjects_listed"] = {k: [list(x) for x in v]
                                    for k, v in settle(s, r["context"]).items()}  # fmt: skip
        print(json.dumps({"partial": s.partial, "contexts": rows}, indent=1))
        return 0
    if s.partial:
        print("partly asked: only what a pass was asked about is rewritten")
    for r in rows:
        why = ", ".join(f"{k} {v}" for k, v in r["why"].items()) or "nothing listed"
        print(f"{r['context']:18} {r['subjects']:4} subjects, {r['listed']:3} to settle: {why}")
    return 0


def rows_of(args: argparse.Namespace) -> list[dict[str, Any]]:
    from rc64.ai import rewrite_packet  # noqa: PLC0415
    from rc64.ai.rewrite_select import DOCS  # noqa: PLC0415

    s = scene(_ws(args.workspace))
    out = []
    for ctx in contexts(s):
        args.context = ctx
        c = _context(args, s)
        st, t = state(c), c["task"]
        n = 0 if ctx == DOCS else len(rewrite_packet.settle(s, ctx))
        out.append({"context": ctx, "state": st, "listed": n, "tier": t["tier"],
                    "model": t["model"], "effort": t["effort"], "packet_chars": len(c["packet"]),
                    "tokens_in": int(len(c["packet"]) / 3.5) if st == "ask" else 0,
                    "tokens_out": OUT_BASE + OUT_EACH * n if st == "ask" else 0,
                    "attempts_left": t["attempts_left"]})  # fmt: skip
    return out


def cmd_estimate(args: argparse.Namespace) -> int:
    try:
        rows = rows_of(args)
    except (WorkspaceError, KeyError) as exc:
        print(f"rc64 ai rewrite estimate: {exc}", file=sys.stderr)
        return 2
    asks = [r for r in rows if r["state"] == "ask"]
    tin, tout = sum(r["tokens_in"] for r in asks), sum(r["tokens_out"] for r in asks)
    if args.json:
        print(json.dumps({"contexts": rows, "calls": len(asks), "tokens_in": tin,
                          "tokens_out": tout}, indent=1))  # fmt: skip
        return 0
    for r in rows:
        print(f"{r['context']:18} {r['state']:8} {r['tier']} ({r['model']} {r['effort']}), packet "
              f"{r['packet_chars']:,} chars, {r['listed']} to settle")  # fmt: skip
    print(f"{len(asks)} call(s), about {tin:,} tokens in and {tout:,} out; at most one retry each")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    from rc64.ai import rewrite_write  # noqa: PLC0415

    try:
        rows = rows_of(args)
        ws = _ws(args.workspace)
        sem = ws.semantics()
        again = rewrite_write.predictions(ws, sem)
    except (WorkspaceError, KeyError) as exc:
        print(f"rc64 ai rewrite status: {exc}", file=sys.stderr)
        return 2
    out = []
    for r in rows:
        rec = rewrite_write.current(sem, r["context"])
        st = r["state"] if rec is None or r["state"] == "written" else f"moved, {r['state']}"
        out.append({"context": r["context"], "state": st, "changed": len((rec or {}).get(
            "changed") or []), "kept": len((rec or {}).get("keep") or []),
            "checks": len((rec or {}).get("checks") or [])})  # fmt: skip
    if args.json:
        print(json.dumps({"contexts": out, "predict_again": again}, indent=1))
        return 0
    for r in out:
        print(f"{r['context']:18} {r['state']:12} changed {r['changed']}, tool names kept "
              f"{r['kept']}, names a second naming now differs from {r['checks']}")  # fmt: skip
    print(f"headers that say something else now (rc64 ai routines predict): {len(again)}"
          + (f": {', '.join(again)}" if again else ""))  # fmt: skip
    return 0


def rewrite_status(ws: Workspace) -> dict[str, Any]:
    """The rewrite for a batch: the contexts left, the pages last."""
    from rc64.ai.rewrite_select import DOCS  # noqa: PLC0415

    rows = rows_of(argparse.Namespace(workspace=str(ws.root), store=None, tiers=None))
    left = [{"subject": f"rewrite:{r['context']}", **({"write_only": True}
                                                      if r["state"] == "hit" else {})}
            for r in rows if r["state"] != "written"]  # fmt: skip
    first = [r for r in left if r["subject"] != f"rewrite:{DOCS}"]
    ready = first or left
    waiting = [r["subject"] for r in left if r not in ready]  # (the pages wait for the source)
    return {"left": ready, "order": [r["subject"] for r in ready], "waiting": waiting,
            "given_up": [], "done": len(rows) - len(left), "variables": True,
            "fixpoint": not left}  # fmt: skip


def cmd_packet(args: argparse.Namespace) -> int:
    from rc64.ai import answers, packet_files, rewrite_packet  # noqa: PLC0415

    try:
        c = _context(args)
        mode = answers.mode()
        hit = answers.lookup(c["store"], c["key"]) is not None
        tri = None
        if not hit:  # a moved answer: carried, questioned or asked again
            from rc64.cli_program_triage import moved  # noqa: PLC0415

            got, tri = moved(c["name"], c)
            hit = got is not None
    except (WorkspaceError, answers.AnswerError) as exc:
        print(f"rc64 ai rewrite packet: {exc}", file=sys.stderr)
        return 2
    out = Path(args.out) if args.out else answer_dir(c["ws"], c["ctx"]) / "packet.txt"
    parts = packet_files.write_parts(out, c["packet"])
    t = c["task"]
    info = {
        "context": c["ctx"], "packet": str(out), "packet_parts": [str(p) for p in parts],
        "answer_file": str(out.with_name("answer.json")), "chars": len(c["packet"]),
        "key": c["key"], "prompt_version": rewrite_packet.PROMPT_VERSION,
        "answer": "hit" if hit else "ask", "mode": mode, "triage": tri,
        **{k: t[k] for k in ("tier", "model", "agent_model", "effort", "agent", "attempts_left",
                             "state")},
    }  # fmt: skip
    if args.json:
        print(json.dumps(info, indent=1))
    else:
        print(f"packet {out} ({info['chars']:,} chars, {len(parts)} part(s))")
        print(f"key {c['key']}: {info['answer']} (mode {mode}); {c['ctx']}: {t['tier']} "
              f"({t['model']}, agent model {t['agent_model']}, effort {t['effort']}), "
              f"{t['attempts_left']} attempt(s) left, {t['state']}")  # fmt: skip
    if not hit and mode == "replay":
        print("rc64 ai rewrite packet: replay mode and no recorded answer", file=sys.stderr)
        return REPLAY_MISS
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    try:
        c = _context(args)
        answer, err = _read(args.answer)
        found = _findings(c, answer, err)
    except (WorkspaceError, OSError) as exc:
        print(f"rc64 ai rewrite check: {exc}", file=sys.stderr)
        return 2
    for f in found:
        print(f.text())
    print("ok: every check passes" if not found else f"refused: {len(found)} finding(s)")
    return REFUSED if found else 0


def cmd_record(args: argparse.Namespace) -> int:
    from rc64.ai import answers, calls, packet_archive, rewrite_packet, tiers, transcripts  # noqa: PLC0415

    try:
        c = _context(args)
        answer, err = _read(args.answer)
        found = _findings(c, answer, err)
        outcome = args.outcome or ("refused" if found else "accepted")
        tokens = json.loads(args.tokens) if args.tokens else None
        if tokens is None and args.agent:
            tokens = transcripts.usage(transcripts.find_agent(args.agent))["tokens"]
        task = c["task"]
        events = tiers.task_events(c["ws"].root, task["kind"], task["subject"], c["key"])
        lad = tiers.fold(c["cfg"], task["base_tier"], [] if args.reopen else events)
        held = c["store"].get(c["key"]) or {}  # (carried by the triage: no attempt of its own)
        done = (
            held.get("source") == "carried"
            or tiers.fold(c["cfg"], task["base_tier"], events).state == "done"
        )
        if args.reopen and not done:
            raise tiers.TierError("--reopen is for an accepted answer the reading found wrong")
        tier = c["cfg"].by_name[lad.tier]
        rec = answers.make(
            c["name"], "program", c["packet"], answer,
            prompt_version=rewrite_packet.PROMPT_VERSION,
            actions=[["ai", "rewrite", "write", c["ctx"]]] if outcome == "accepted" else [],
            model=tier.model_id, tier=tier.name, effort=tier.effort, tokens=tokens,
            outcome=outcome,
        )  # fmt: skip
        why = [f"reopened: {args.reopen}"] if args.reopen else []
        evidence = "; ".join([*why, *(f.text() for f in found[:6])]) or None
        ev, lad = tiers.attempt(c["cfg"], c["ws"].root, task, events, outcome,
                                evidence=evidence, run=args.run, key=c["key"],
                                reopen=bool(args.reopen))  # fmt: skip
        c["store"].put(rec, c["packet"])
        packet_archive.save(c["ws"].root, c["key"], c["packet"])
        calls.append(calls.log_path(c["ws"].root),
                     calls.entry(c["name"], "program", run=args.run, key=c["key"],
                                 tier=ev["tier"], model=ev["model"], effort=ev["effort"],
                                 tokens=tokens, outcome=outcome, source="live",
                                 agent=args.agent))  # fmt: skip
    except (tiers.TierError, answers.AnswerError, transcripts.TranscriptError) as exc:
        print(f"rc64 ai rewrite record: refused: {exc}", file=sys.stderr)
        return REFUSED
    except (WorkspaceError, OSError, json.JSONDecodeError) as exc:
        print(f"rc64 ai rewrite record: {exc}", file=sys.stderr)
        return 2
    for f in found:
        print(f.text())
    print(f"recorded {outcome} at {ev['tier']} ({ev['model']} {ev['effort']}) under {c['key']}; "
          f"task {lad.state.replace('_', ' ')}")  # fmt: skip
    return 0 if outcome == "accepted" else REFUSED


def apply_answer(c: dict[str, Any], answer: Any, key: str, prove: bool = True) -> dict[str, Any]:
    from rc64.ai import rewrite_docs, rewrite_write  # noqa: PLC0415
    from rc64.ai.rewrite_select import DOCS  # noqa: PLC0415

    if c["ctx"] == DOCS:
        return rewrite_docs.write(c["ws"], answer, key)
    return rewrite_write.write(c["scene"], c["ctx"], answer, key, c["store"], prove)


def write_one(args: argparse.Namespace, s: Any, answer_file: str | None) -> tuple[int, str]:
    from rc64.ai import answers, calls, packet_archive  # noqa: PLC0415

    c = _context(args, s)
    if answer_file:
        answer, err = _read(answer_file)
        if err is not None:
            return REFUSED, f"refused: {err}"
    else:
        rec = answers.lookup(c["store"], c["key"])
        mode = answers.mode()
        if rec is None:
            return (REPLAY_MISS if mode == "replay" else MISS), (
                f"no recorded answer for the current packet ({c['key']}, mode {mode})")  # fmt: skip
        if rec["outcome"] != "accepted":
            return REFUSED, f"the stored answer was {rec['outcome']}"
        answer = rec["answer"]
        calls.append(calls.log_path(c["ws"].root),
                     calls.entry(c["name"], "program", run=args.run, key=c["key"],
                                 tier=rec["tier"], model=rec["model"], effort=rec["effort"],
                                 outcome="accepted",
                                 source="replay" if mode == "replay" else "cache"))  # fmt: skip
    new = apply_answer(c, answer, c["key"])
    packet_archive.save(c["ws"].root, c["key"], c["packet"])
    return 0, (f"wrote {len(new['changed'])} subject(s), {len(new['keep'])} tool name(s) kept, "
               f"{len(new['checks'])} name(s) a second naming no longer agrees with")  # fmt: skip


def cmd_write(args: argparse.Namespace) -> int:
    from rc64.ai.rewrite_write import RewriteError  # noqa: PLC0415

    worst = 0
    try:
        s = scene(_ws(args.workspace))
        todo = args.contexts or contexts(s)
    except (WorkspaceError, OSError) as exc:
        print(f"rc64 ai rewrite write: {exc}", file=sys.stderr)
        return 2
    for ctx in todo:
        args.context = ctx
        try:
            code, msg = write_one(args, s, args.answer if len(todo) == 1 else None)
        except RewriteError as exc:
            for f in exc.findings:
                print(f.text())
            code, msg = REFUSED, f"refused: {exc}"
        except (WorkspaceError, OSError, ValueError) as exc:
            code, msg = 2, str(exc)
        print(f"{ctx}: {msg}" if code == 0 else f"rc64 ai rewrite write {ctx}: {msg}",
              file=sys.stdout if code == 0 else sys.stderr)  # fmt: skip
        if code == MISS and not args.contexts:
            code = 0  # (writing every context: one not asked yet is no failure)
        worst = max(worst, code)
    print("next: rc64 analyze, rc64 build, rc64 docs, rc64 verify")
    return worst


def cmd_show(args: argparse.Namespace) -> int:
    from rc64.ai import rewrite_docs, rewrite_write  # noqa: PLC0415
    from rc64.semantics import rewritten  # noqa: PLC0415

    try:
        sem = _ws(args.workspace).semantics()
    except WorkspaceError as exc:
        print(f"rc64 ai rewrite show: {exc}", file=sys.stderr)
        return 2
    prog = rewrite_write.program(sem)
    if args.json:
        print(json.dumps(prog, indent=1, ensure_ascii=False))
        return 0
    if not prog:
        print("no rewrite yet: run /re-rewrite (rc64 ai rewrite queue)")
        return 1
    print("\n".join(rewrite_docs.change_lines(sem, rewritten.base(sem))))
    return 0


def add(s: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    from rc64.cli_program_triage import cmd_triage  # noqa: PLC0415

    d = s.add_parser("rewrite", help="the final rewrite's side: queue, estimate, packet, check, "
                     "record, write, status, show, triage (final-rewrite)")  # fmt: skip
    ds = d.add_subparsers(dest="rewrite_cmd", required=True)

    def common(p: argparse.ArgumentParser, js: bool = False) -> None:
        p.add_argument("workspace", nargs="?")
        p.add_argument("--store")
        p.add_argument("--tiers", metavar="FILE")
        if js:
            p.add_argument("--json", action="store_true")

    for name, fn, hlp in (("queue", cmd_queue, "the contexts and what each has to settle"),
                          ("estimate", cmd_estimate, "the calls and tokens left"),
                          ("status", cmd_status, "what is written, moved or left"),
                          ("show", cmd_show, "what the rewrite changed")):  # fmt: skip
        p = ds.add_parser(name, help=hlp)
        common(p, js=True)
        p.set_defaults(func=fn)
    for name, fn, hlp in (("packet", cmd_packet, "a context's packet (a moved answer is triaged)"),
                          ("check", cmd_check, "the free checks and the byte gate on an answer"),
                          ("record", cmd_record, "store one model attempt")):  # fmt: skip
        p = ds.add_parser(name, help=hlp)
        p.add_argument("context", help="a module, `shared` or `docs`")
        if name != "packet":
            p.add_argument("answer", help="the answer file (- for stdin)")
        common(p, js=name == "packet")
        if name == "packet":
            p.add_argument("--out")
        if name == "record":
            p.add_argument("--agent")
            p.add_argument("--tokens")
            p.add_argument("--run")
            p.add_argument("--outcome", choices=("accepted", "refused"))
            p.add_argument("--reopen", metavar="REASON",
                           help="a corrected answer for a packet already answered: what the "
                                "reading of the source found wrong")  # fmt: skip
        p.set_defaults(func=fn)
    p = ds.add_parser("write", help="the final write from an answer file or the store")
    p.add_argument("contexts", nargs="*", help="contexts (default: every one the store answers)")
    p.add_argument("--workspace", "-w")
    p.add_argument("--answer", metavar="FILE", help="with one context: its answer file")
    p.add_argument("--store")
    p.add_argument("--tiers", metavar="FILE")
    p.add_argument("--run")
    p.set_defaults(func=cmd_write)
    p = ds.add_parser("triage", help="a moved answer: the change-judge's answer recorded")
    p.add_argument("context")
    common(p)
    p.add_argument("--answer", metavar="FILE")
    p.add_argument("--agent")
    p.add_argument("--tokens")
    p.add_argument("--run")
    p.add_argument("--from", dest="from_key", metavar="KEY")
    p.set_defaults(func=lambda a: cmd_triage(_task(a)))


def _task(args: argparse.Namespace) -> argparse.Namespace:
    args.program_task = f"rewrite-{args.context}"
    return args

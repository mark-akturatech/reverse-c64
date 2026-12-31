"""`rc64 ai docs`, `rc64 ai claims` and `rc64 ai findings`: the doc-writer's deterministic side.

`docs plan` states each doc's state and the calls and tokens left before any call; `packet DOC`
builds a doc's packet and says whether the store answers it (a moved answer is triaged); `check`
runs the free checks; `record` stores one model attempt under the packet's key and moves the
ladder; `write` writes the doc's record and file from an answer file or the store, `--static`
the deterministic docs; `show` prints what is written. `claims test` runs every written claim's
test on VICE through the probe (stored runs replay with no VICE) and labels the claims.
`findings` prints the findings view. No model calls here.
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
ANSWER_TOKENS = 6000  # (the rough size of a doc answer, for the estimate)


def _ws(arg: str | None) -> Workspace:
    return Workspace.find(Path(arg) if arg else Path.cwd())


def _context(args: argparse.Namespace) -> dict[str, Any]:
    from rc64.ai import answers, docs_packet, plan  # noqa: PLC0415
    from rc64.semantics import rewritten  # noqa: PLC0415

    ws = _ws(args.workspace)
    pages = (ws.semantics().get("_program") or {}).get("docs") or {}
    facts = rewritten.load_after(ws, *pages.values())
    doc = args.doc
    if doc not in docs_packet.DOCS:
        raise WorkspaceError(f"no doc {doc!r}: one of {', '.join(docs_packet.DOCS)}")
    task = docs_packet.task(doc)
    base = docs_packet.base(ws, facts, doc)
    text = docs_packet.build(ws, facts, doc)
    key = answers.key(task, text, docs_packet.PROMPT_VERSION)
    store = answers.Store(answers.store_path(ws.root, getattr(args, "store", None)))
    cfg = plan.load_tiers(Path(args.tiers) if getattr(args, "tiers", None) else None)
    rows = plan.build(ws, cfg, ["docs"], facts, {("docs", f"doc:{doc}"): key})
    row = next((r for r in rows if r["subject"] == f"doc:{doc}"), None)
    if row is None:
        raise WorkspaceError("no docs task: write the overview first (/re-overview)")
    return {"ws": ws, "facts": facts, "doc": doc, "name": task, "packet": text, "key": key,
            "base_key": answers.key(task, base, docs_packet.PROMPT_VERSION), "store": store,
            "cfg": cfg, "task": row}  # fmt: skip


def _read(path: str) -> tuple[Any, str | None]:
    text = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    try:
        return json.loads(text), None
    except json.JSONDecodeError as exc:
        return text, f"not JSON: {exc.msg} at line {exc.lineno}"


def _findings(c: dict[str, Any], answer: Any, err: str | None) -> list[Any]:
    from rc64.ai import docs, words  # noqa: PLC0415
    from rc64.ai.overview import Finding  # noqa: PLC0415

    if err:
        return [Finding("schema", "answer", err)]
    return [*docs.check(answer, c["ws"], c["facts"], c["doc"]), *words.live(answer)]


def answer_dir(ws: Workspace, doc: str) -> Path:
    return ws.dir / "ai" / "docs" / doc


def state(c: dict[str, Any]) -> str:
    from rc64.ai import answers, docs_write  # noqa: PLC0415

    rec = docs_write.current(c["facts"].semantics, c["doc"])
    if rec is not None and rec.get("answer_key") == c["key"]:
        return "written"
    got = answers.lookup(c["store"], c["key"])
    if got is not None and got.get("outcome") == "accepted":
        return "hit"
    return "ask"


def cmd_plan(args: argparse.Namespace) -> int:
    from rc64.ai import docs_packet  # noqa: PLC0415

    rows = []
    try:
        for doc in docs_packet.DOCS:
            args.doc = doc
            c = _context(args)
            st = state(c)
            t = c["task"]
            toks = len(c["packet"]) // 4 + ANSWER_TOKENS if st == "ask" else 0
            rows.append({"doc": doc, "state": st, "tier": t["tier"], "model": t["model"],
                         "effort": t["effort"], "packet_chars": len(c["packet"]),
                         "tokens": toks, "attempts_left": t["attempts_left"]})  # fmt: skip
    except (WorkspaceError, KeyError) as exc:
        print(f"rc64 ai docs plan: {exc}", file=sys.stderr)
        return 2
    asks = [r for r in rows if r["state"] == "ask"]
    if args.json:
        print(json.dumps({"docs": rows, "calls": len(asks),
                          "tokens": sum(r["tokens"] for r in asks)}, indent=1))  # fmt: skip
        return 0
    for r in rows:
        print(f"{r['doc']:12} {r['state']:8} {r['tier']} ({r['model']} {r['effort']}), packet "
              f"{r['packet_chars']:,} chars" + (f", about {r['tokens']:,} tokens"
                                               if r["state"] == "ask" else ""))  # fmt: skip
    print(f"{len(asks)} call(s), about {sum(r['tokens'] for r in asks):,} tokens (a moved answer "
          "may be carried by the triage instead; one fix round per doc with a refuted test; the "
          "readme is asked last)")  # fmt: skip
    return 0


def docs_status(ws: Workspace) -> dict[str, Any]:
    """The docs pass for a batch: the docs left (no written answer for the current packet; a
    stored one is written only), in order with the readme last."""
    from rc64.ai import docs_packet  # noqa: PLC0415

    left = []
    for doc in docs_packet.DOCS:
        c = _context(argparse.Namespace(workspace=str(ws.root), doc=doc, store=None, tiers=None))
        st = state(c)
        if st != "written":
            left.append({"subject": f"doc:{doc}", **({"write_only": True} if st == "hit" else {})})
    return {"left": left, "order": [r["subject"] for r in left], "waiting": [], "given_up": [],
            "done": len(docs_packet.DOCS) - len(left), "variables": True,
            "fixpoint": not left}  # fmt: skip


def cmd_packet(args: argparse.Namespace) -> int:
    from rc64.ai import answers, packet_files  # noqa: PLC0415
    from rc64.semantics.shown import packet_text  # noqa: PLC0415

    try:
        c = _context(args)
        mode = answers.mode()
        hit = answers.settled(c["store"], c["key"], c["task"]["attempts_left"]) is not None
        tri = None
        if not hit:  # a moved answer: carried, questioned or re-asked
            from rc64.cli_program_triage import moved  # noqa: PLC0415

            got, tri = moved(c["name"], c)
            hit = got is not None
    except (WorkspaceError, answers.AnswerError) as exc:
        print(f"rc64 ai docs packet: {exc}", file=sys.stderr)
        return 2
    from rc64.ai import docs_packet  # noqa: PLC0415

    out = Path(args.out) if args.out else answer_dir(c["ws"], c["doc"]) / "packet.txt"
    shown = packet_text(lambda: docs_packet.build(
        c["ws"], c["facts"], c["doc"], c["base_key"]))  # fmt: skip
    parts = packet_files.write_parts(out, shown)
    earlier = answers.lookup(c["store"], c["base_key"]) if c["key"] != c["base_key"] else None
    mine = out.with_name("answer.json")
    if not hit and earlier is not None and not mine.is_file():  # (a fix round edits it)
        mine.write_text(json.dumps(earlier["answer"], indent=1, ensure_ascii=False) + "\n",
                        encoding="utf-8")  # fmt: skip
    t = c["task"]
    info = {
        "doc": c["doc"], "packet": str(out), "packet_parts": [str(p) for p in parts],
        "answer_file": str(out.with_name("answer.json")), "chars": len(shown), "key": c["key"],
        "prompt_version": docs_packet.PROMPT_VERSION, "answer": "hit" if hit else "ask",
        "mode": mode, "triage": tri,
        **{k: t[k] for k in ("tier", "model", "agent_model", "effort", "agent", "attempts_left",
                             "state")},
    }  # fmt: skip
    if args.json:
        print(json.dumps(info, indent=1))
    else:
        print(f"packet {out} ({info['chars']:,} chars, {len(parts)} part(s))")
        print(f"key {c['key']}: {info['answer']} (mode {mode}); task {c['doc']}: {t['tier']} "
              f"({t['model']}, agent model {t['agent_model']}, effort {t['effort']}), "
              f"{t['attempts_left']} attempt(s) left, {t['state']}")  # fmt: skip
    if not hit and mode == "replay":
        print("rc64 ai docs packet: replay mode and no recorded answer", file=sys.stderr)
        return REPLAY_MISS
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    try:
        c = _context(args)
        answer, err = _read(args.answer)
        found = _findings(c, answer, err)
    except (WorkspaceError, OSError) as exc:
        print(f"rc64 ai docs check: {exc}", file=sys.stderr)
        return 2
    for f in found:
        print(f.text())
    print("ok: every check passes" if not found else f"refused: {len(found)} finding(s)")
    return REFUSED if found else 0


def cmd_record(args: argparse.Namespace) -> int:
    from rc64.ai import answers, calls, packet_archive, tiers, transcripts  # noqa: PLC0415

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
        lad = tiers.fold(c["cfg"], task["base_tier"], events)
        tier = c["cfg"].by_name[lad.tier]
        rec = answers.make(
            c["name"], "program", c["packet"], answer, prompt_version=_pv(),
            actions=[["ai", "docs", "write", c["doc"]], ["ai", "claims", "test", "--doc",
                                                         c["doc"]]] if outcome == "accepted"
            else [],
            model=tier.model_id, tier=tier.name, effort=tier.effort, tokens=tokens,
            outcome=outcome,
        )  # fmt: skip
        evidence = "; ".join(f.text() for f in found[:6]) or None
        ev, lad = tiers.attempt(c["cfg"], c["ws"].root, task, events, outcome,
                                evidence=evidence, run=args.run, key=c["key"])  # fmt: skip
        c["store"].put(rec, c["packet"])
        packet_archive.save(c["ws"].root, c["key"], c["packet"])
        calls.append(calls.log_path(c["ws"].root),
                     calls.entry(c["name"], "program", run=args.run, key=c["key"],
                                 tier=ev["tier"], model=ev["model"], effort=ev["effort"],
                                 tokens=tokens, outcome=outcome, source="live",
                                 agent=args.agent))  # fmt: skip
    except (tiers.TierError, answers.AnswerError, transcripts.TranscriptError) as exc:
        print(f"rc64 ai docs record: refused: {exc}", file=sys.stderr)
        return REFUSED
    except (WorkspaceError, OSError, json.JSONDecodeError) as exc:
        print(f"rc64 ai docs record: {exc}", file=sys.stderr)
        return 2
    for f in found:
        print(f.text())
    print(f"recorded {outcome} at {ev['tier']} ({ev['model']} {ev['effort']}) under {c['key']}; "
          f"task {lad.state.replace('_', ' ')}")  # fmt: skip
    return 0 if outcome == "accepted" else REFUSED


def _pv() -> str:
    from rc64.ai import docs_packet  # noqa: PLC0415

    return docs_packet.PROMPT_VERSION


def write_one(args: argparse.Namespace, doc: str, answer_file: str | None) -> tuple[int, str]:
    from rc64.ai import answers, calls, docs_write, packet_archive  # noqa: PLC0415

    args.doc = doc
    c = _context(args)
    if answer_file:
        answer, err = _read(answer_file)
        if err is not None:
            return REFUSED, f"refused: {err}"
    else:
        rec = answers.lookup(c["store"], c["key"])
        mode = answers.mode()
        if rec is None:
            return (REPLAY_MISS if mode == "replay" else MISS), (
                f"no recorded answer for the current packet ({c['key']}, mode {mode})"
            )
        if rec["outcome"] != "accepted":
            return REFUSED, f"the stored answer was {rec['outcome']}"
        answer = rec["answer"]
        calls.append(calls.log_path(c["ws"].root),
                     calls.entry(c["name"], "program", run=args.run, key=c["key"],
                                 tier=rec["tier"], model=rec["model"], effort=rec["effort"],
                                 outcome="accepted",
                                 source="replay" if mode == "replay" else "cache"))  # fmt: skip
    from rc64.ai import merged  # noqa: PLC0415

    new = docs_write.write(c["ws"], c["facts"], doc, merged.cites(answer, c["facts"]), c["key"],
                           c["base_key"])  # fmt: skip
    packet_archive.save(c["ws"].root, c["key"], c["packet"])
    n = len(docs_write._all(new))
    return 0, f"wrote {docs_write.path_of(c['ws'], doc).name} version {new['version']}: {n} claims"


def cmd_write(args: argparse.Namespace) -> int:
    from rc64.ai import docs_packet, docs_static, docs_write  # noqa: PLC0415
    from rc64.semantics import tables  # noqa: PLC0415

    worst = 0
    docs = args.docs or ([] if args.static else list(docs_packet.DOCS))
    for doc in docs:
        try:
            code, msg = write_one(args, doc, args.answer if len(docs) == 1 else None)
        except docs_write.DocsError as exc:
            for f in exc.findings:
                print(f.text())
            code, msg = REFUSED, f"refused: {exc}"
        except (WorkspaceError, OSError, ValueError) as exc:
            code, msg = 2, str(exc)
        print(f"{doc}: {msg}" if code == 0 else f"rc64 ai docs write {doc}: {msg}",
              file=sys.stdout if code == 0 else sys.stderr)  # fmt: skip
        if code == MISS and not args.docs:
            code = 0  # (writing every doc: one not asked yet is no failure)
        worst = max(worst, code)
    if args.static or not args.docs:
        try:
            ws = _ws(args.workspace)
            for p in docs_static.write(ws, tables.load(ws)):
                print(f"wrote {p.relative_to(ws.root)}")
        except (WorkspaceError, OSError) as exc:
            print(f"rc64 ai docs write --static: {exc}", file=sys.stderr)
            return 2
    return worst


def cmd_show(args: argparse.Namespace) -> int:
    from rc64.ai import docs_packet, docs_write  # noqa: PLC0415

    try:
        ws = _ws(args.workspace)
        sem = ws.semantics()
    except WorkspaceError as exc:
        print(f"rc64 ai docs show: {exc}", file=sys.stderr)
        return 2
    out = {}
    for doc in docs_packet.DOCS:
        rec = docs_write.current(sem, doc)
        if rec is None:
            print(f"{doc:12} not written")
            continue
        cs = docs_write._all(rec)
        labels: dict[str, int] = {}
        verdicts: dict[str, int] = {}
        for x in cs:
            labels[x.get("label", "-")] = labels.get(x.get("label", "-"), 0) + 1
            v = (x.get("result") or {}).get("verdict") or ("untested" if x.get("test") is None
                                                           else "not run")  # fmt: skip
            verdicts[v] = verdicts.get(v, 0) + 1
        out[doc] = {"version": rec["version"], "round": rec.get("round"), "claims": len(cs),
                    "labels": labels, "tests": verdicts}  # fmt: skip
        print(f"{doc:12} version {rec['version']} round {rec.get('round')}: {len(cs)} claims; "
              + ", ".join(f"{k} {v}" for k, v in sorted(labels.items())) + "; tests "
              + ", ".join(f"{k} {v}" for k, v in sorted(verdicts.items())))  # fmt: skip
    if args.json:
        print(json.dumps(out, indent=1))
    return 0


def cmd_claims_test(args: argparse.Namespace) -> int:
    from rc64.ai import answers, calls, claim_tests, docs_packet, docs_write, poke_tests  # noqa: PLC0415
    from rc64.semantics import tables  # noqa: PLC0415

    try:
        ws = _ws(args.workspace)
        facts = tables.load(ws)
        store = answers.Store(answers.store_path(ws.root, getattr(args, "store", None)))
    except WorkspaceError as exc:
        print(f"rc64 ai claims test: {exc}", file=sys.stderr)
        return 2
    counts: dict[str, int] = {}
    docs = [args.doc] if args.doc else list(docs_packet.DOCS)
    recs = [r for d in docs if (r := docs_write.current(facts.semantics, d)) is not None]
    claim_tests.ahead(ws, store, [(c["id"], c["test"]) for r in recs for c in docs_write._all(r)
                                  if c.get("test") is not None])  # fmt: skip
    for doc in docs:
        rec = docs_write.current(facts.semantics, doc)
        if rec is None:
            continue
        results = {}
        for c in docs_write._all(rec):
            if c.get("test") is None:
                continue
            try:
                res = claim_tests.result(ws, store, c["id"], c["test"],
                                         bug=c in (rec.get("bugs") or []))  # fmt: skip
            except poke_tests.TestMiss as exc:
                print(f"rc64 ai claims test: {exc}", file=sys.stderr)
                return REPLAY_MISS
            results[c["id"]] = res
            counts[res["verdict"]] = counts.get(res["verdict"], 0) + 1
            calls.append(calls.log_path(ws.root),
                         calls.entry(claim_tests.TASK, f"claim:{c['id']}", run=args.run,
                                     key=res["key"], model="tool", outcome="accepted",
                                     source=res["source_run"]))  # fmt: skip
            print(f"{doc} {c['id']}: {res['verdict']} ({res['reason']})")
        if results:
            facts = tables.load(ws)
            docs_write.apply_results(ws, facts, doc, results)
    print("claim tests: " + (", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "none"))
    return 0


def cmd_findings(args: argparse.Namespace) -> int:
    from rc64.ai import findings  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415

    try:
        ws = _ws(args.workspace)
        rows = findings.current(ws.root, Facts.load(ws))
    except WorkspaceError as exc:
        print(f"rc64 ai findings: {exc}", file=sys.stderr)
        return 2
    if args.kind:
        rows = [r for r in rows if r["kind"] == args.kind]
    if args.json:
        print(json.dumps(rows, indent=1))
        return 0
    print("\n".join(findings.lines(rows)).rstrip())
    by = findings.by_kind(rows)
    print("current findings: " + ", ".join(f"{k} {len(v)}" for k, v in by.items()))
    return 0


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--store")
    p.add_argument("--tiers", metavar="FILE")


def add(s: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    from rc64.ai import docs_packet  # noqa: PLC0415
    from rc64.cli_program_triage import add as add_triage  # noqa: PLC0415

    d = s.add_parser("docs", help="the doc-writer's side: plan, packet, check, record, write, "
                     "show (doc-writer)")  # fmt: skip
    ds = d.add_subparsers(dest="docs_cmd", required=True)
    p = ds.add_parser("plan", help="each doc's state and the calls and tokens left")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--json", action="store_true")
    _common(p)
    p.set_defaults(func=cmd_plan, doc=None)
    for name, fn, hlp in (("packet", cmd_packet, "a doc's packet (a moved answer is triaged)"),
                          ("check", cmd_check, "the free checks on an answer file"),
                          ("record", cmd_record, "store one model attempt")):  # fmt: skip
        p = ds.add_parser(name, help=hlp)
        p.add_argument("doc", choices=docs_packet.DOCS)
        if name != "packet":
            p.add_argument("answer", help="the answer file (- for stdin)")
        p.add_argument("workspace", nargs="?")
        _common(p)
        if name == "packet":
            p.add_argument("--out")
            p.add_argument("--json", action="store_true")
        if name == "record":
            p.add_argument("--agent")
            p.add_argument("--tokens")
            p.add_argument("--run")
            p.add_argument("--outcome", choices=("accepted", "refused"))
        p.set_defaults(func=fn)
    p = ds.add_parser("write", help="the docs from an answer or the store; --static the "
                      "deterministic docs")  # fmt: skip
    p.add_argument(
        "docs", nargs="*", help=f"docs to write ({', '.join(docs_packet.DOCS)}; default all)"
    )
    p.add_argument("--workspace", "-w")
    p.add_argument("--answer", metavar="FILE", help="with one doc: its answer file")
    p.add_argument("--static", action="store_true", help="CHEATS.md, PATTERNS.md, "
                   "SOURCE_GUIDE.md (no model)")  # fmt: skip
    p.add_argument("--run")
    _common(p)
    p.set_defaults(func=cmd_write)
    p = ds.add_parser("show", help="the written docs: claims, labels, test verdicts")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_show)
    for doc in docs_packet.DOCS:  # (`rc64 ai docs triage-DOC`: the change-judge's answer)
        sub = ds.add_parser(f"triage-{doc}", help=f"a moved {doc} answer: the change-judge's "
                            "answer recorded")  # fmt: skip
        add_triage(_Shim(sub), docs_packet.task(doc))  # type: ignore[arg-type]
    c = s.add_parser("claims", help="claim tests on VICE (doc-writer)")
    cs = c.add_subparsers(dest="claims_cmd", required=True)
    p = cs.add_parser("test", help="run every written claim's test (stored runs replay)")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--doc", choices=docs_packet.DOCS)
    p.add_argument("--run")
    p.add_argument("--store")
    p.set_defaults(func=cmd_claims_test)
    f = s.add_parser("findings", help="the findings log as it stands today")
    f.add_argument("workspace", nargs="?")
    f.add_argument("--kind")
    f.add_argument("--json", action="store_true")
    f.set_defaults(func=cmd_findings)


class _Shim:
    """`cli_program_triage.add` wants a subparsers object; a doc's triage parser is one level
    down (`rc64 ai docs triage-DOC`)."""

    def __init__(self, parser: argparse.ArgumentParser) -> None:
        self.parser = parser

    def add_parser(self, _name: str, **_kw: Any) -> argparse.ArgumentParser:
        return self.parser

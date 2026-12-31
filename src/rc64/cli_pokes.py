"""`rc64 ai pokes`: cheat pokes from the code, tested on VICE.

`candidates` lists what the code offers (facts only); `packet` writes the cheat-finder's packet
and says `hit`, `ask` or `skip`; `check` runs the free checks on an answer; `record` stores one
attempt and moves the ladder (kind `pokes`); `write` writes `_program.pokes` and
`docs/POKES.md` (or the `none` record); `test` runs every poke's test through probe sessions on
VICE (or rebuilds them from the store) and writes the verdicts; `show` prints the record.
Nothing here calls a model; only `test` starts VICE, through the probe.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from rc64.cli_overview import MISS, REFUSED, REPLAY_MISS, _read_answer, _ws
from rc64.store.workspace import WorkspaceError

KIND = "pokes"


def task_dir(ws: Any) -> Path:
    return Path(ws.dir) / "ai" / "pokes"


def _context(args: argparse.Namespace) -> dict[str, Any]:
    from rc64.ai import answers, plan, pokes  # noqa: PLC0415
    from rc64.semantics import rewritten  # noqa: PLC0415

    ws = _ws(args.workspace)
    facts = rewritten.load(ws)
    c: dict[str, Any] = {"ws": ws, "facts": facts, "skip": pokes.gate(facts)}
    c["store"] = answers.Store(answers.store_path(ws.root, getattr(args, "store", None)))
    if c["skip"] is not None:
        return c
    c["full"] = pokes.build(ws, facts)
    c["key"] = pokes.key(c["full"])
    c["cfg"] = plan.load_tiers(Path(args.tiers) if getattr(args, "tiers", None) else None)
    rows = plan.build(ws, c["cfg"], [KIND], facts, {(KIND, pokes.SUBJECT): c["key"]})
    c["task"] = rows[0]
    return c


def cmd_candidates(args: argparse.Namespace) -> int:
    from rc64.ai import poke_candidates  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415

    try:
        facts = Facts.load(_ws(args.workspace))
    except WorkspaceError as exc:
        print(f"rc64 ai pokes candidates: {exc}", file=sys.stderr)
        return 2
    rows = poke_candidates.candidates(facts)
    if args.json:
        print(json.dumps(rows, indent=1))
        return 0
    for r in rows:
        gv = r["game_variable"]
        print(f"{r['cell']}" + (f"  game variable {gv['role']} ({gv['label']})" if gv else ""))
        for i in r["init"]:
            print(
                f"  init {i['value']}: immediate at {i['operand']} (load {i['load']}, store "
                f"{i['store']})"
            )
        for s in r["steps"]:
            print(f"  step {s['amount']} {s['mn']} at {s['site']} ({s['bytes']})")
        for t in r["tests"]:
            print(
                f"  test {t['mn']} at {t['site']}" + (f" -> {t['target']}" if "target" in t else "")
            )
    print(f"{len(rows)} candidate cells")
    return 0


def cmd_packet(args: argparse.Namespace) -> int:
    from rc64.ai import answers, packet_files, pokes  # noqa: PLC0415

    try:
        c = _context(args)
        mode = answers.mode()
    except (WorkspaceError, answers.AnswerError) as exc:
        print(f"rc64 ai pokes packet: {exc}", file=sys.stderr)
        return 2
    if c["skip"] is not None:
        print(
            json.dumps({"answer": "skip", "reason": c["skip"]}, indent=1)
            if args.json
            else f"skip: {c['skip']}"
        )
        return pokes.SKIP
    rec = answers.lookup(c["store"], c["key"])
    hit = rec is not None and rec["outcome"] == "accepted"
    tri = None
    if rec is None:  # a moved answer: carried, questioned or re-asked
        from rc64.cli_program_triage import moved  # noqa: PLC0415

        got, tri = moved("pokes", c)
        hit = got is not None
    out = Path(args.out) if args.out else task_dir(c["ws"]) / "packet.txt"
    parts = packet_files.write_parts(out, c["full"])
    afile = task_dir(c["ws"]) / "answer.json"
    t = c["task"]
    info: dict[str, Any] = {
        "triage": tri,
        "packet": str(out),
        "packet_parts": [str(x) for x in parts],
        "answer_file": str(afile),
        "chars": len(c["full"]),
        "key": c["key"],
        "prompt_version": pokes.PROMPT_VERSION,
        "answer": "hit" if hit else "ask",
        "stored": rec["outcome"] if rec else None,
        "mode": mode,
        **{
            k: t[k]
            for k in (
                "tier",
                "model",
                "agent_model",
                "effort",
                "agent",
                "attempts_left",
                "state",
                "reasons",
            )
        },
    }
    if args.json:
        print(json.dumps(info, indent=1))
    else:
        print(f"packet {out} ({info['chars']:,} chars)")
        print(f"key {info['key']}: {info['answer']} (mode {mode})")
        print(
            f"task pokes program: {t['tier']} ({t['model']}, agent model {t['agent_model']}, "
            f"effort {t['effort']}), {t['attempts_left']} attempt(s) left, {t['state']}"
        )
    if not hit and mode == "replay":
        print("rc64 ai pokes packet: replay mode and no recorded answer", file=sys.stderr)
        return REPLAY_MISS
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    from rc64.ai import pokes  # noqa: PLC0415
    from rc64.ai.overview import Finding  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415

    try:
        ws = _ws(args.workspace)
        answer, err = _read_answer(args.answer)
        found = (
            [Finding("schema", "answer", err)]
            if err is not None
            else pokes.check(answer, Facts.load(ws), ws)
        )
    except (WorkspaceError, OSError) as exc:
        print(f"rc64 ai pokes check: {exc}", file=sys.stderr)
        return 2
    for f in found:
        print(f.text())
    print("ok: every check passes" if not found else f"refused: {len(found)} finding(s)")
    return REFUSED if found else 0


def cmd_record(args: argparse.Namespace) -> int:
    from rc64.ai import answers, calls, pokes, routine_packet, tiers, transcripts  # noqa: PLC0415
    from rc64.ai.overview import Finding  # noqa: PLC0415

    try:
        c = _context(args)
        if c["skip"] is not None:
            print(f"rc64 ai pokes record: skipped: {c['skip']}", file=sys.stderr)
            return pokes.SKIP
        answer, err = _read_answer(args.answer)
        found = (
            [Finding("schema", "answer", err)]
            if err is not None
            else pokes.check(answer, c["facts"], c["ws"])
        )
        outcome = args.outcome or ("refused" if found else "accepted")
        tokens = json.loads(args.tokens) if args.tokens else None
        if tokens is None and args.agent:
            tokens = transcripts.usage(transcripts.find_agent(args.agent))["tokens"]
        task = c["task"]
        events = tiers.task_events(c["ws"].root, KIND, task["subject"], c["key"])
        lad = tiers.fold(c["cfg"], task["base_tier"], events)
        tier = c["cfg"].by_name[lad.tier]
        packet = routine_packet.keyed(c["full"])
        acts = [["ai", "pokes", "write"], ["ai", "pokes", "test"]]
        rec = answers.make(
            pokes.TASK,
            pokes.SUBJECT,
            packet,
            answer,
            prompt_version=pokes.PROMPT_VERSION,
            actions=acts if outcome == "accepted" else [],
            model=tier.model_id,
            tier=tier.name,
            effort=tier.effort,
            tokens=tokens,
            outcome=outcome,
        )
        ev, lad = tiers.attempt(
            c["cfg"],
            c["ws"].root,
            task,
            events,
            outcome,
            evidence="; ".join(f.text() for f in found[:6]) or None,
            run=args.run,
            key=c["key"],
        )
        c["store"].put(rec, packet)
        from rc64.ai import packet_archive  # noqa: PLC0415

        packet_archive.save(c["ws"].root, c["key"], packet)
        calls.append(
            calls.log_path(c["ws"].root),
            calls.entry(
                pokes.TASK,
                pokes.SUBJECT,
                run=args.run,
                key=c["key"],
                tier=ev["tier"],
                model=ev["model"],
                effort=ev["effort"],
                tokens=tokens,
                outcome=outcome,
                source="live",
                agent=args.agent,
            ),
        )
    except (tiers.TierError, answers.AnswerError, transcripts.TranscriptError) as exc:
        print(f"rc64 ai pokes record: refused: {exc}", file=sys.stderr)
        return REFUSED
    except (WorkspaceError, OSError, json.JSONDecodeError) as exc:
        print(f"rc64 ai pokes record: {exc}", file=sys.stderr)
        return 2
    for f in found:
        print(f.text())
    print(
        f"recorded {outcome} at {ev['tier']} ({ev['model']} {ev['effort']}) under {c['key']}; "
        f"task {lad.state.replace('_', ' ')}"
    )
    return 0 if outcome == "accepted" else REFUSED


def cmd_write(args: argparse.Namespace) -> int:  # noqa: PLR0911
    from rc64.ai import answers, calls, pokes, pokes_write  # noqa: PLC0415

    try:
        c = _context(args)
        ws = c["ws"]
        if c["skip"] is not None:
            pokes_write.none(ws, c["skip"])
            print(f"wrote _program.pokes: none ({c['skip']})")
            return 0
        if args.answer:
            answer, err = _read_answer(args.answer)
            if err is not None:
                print(f"rc64 ai pokes write: refused: {err}", file=sys.stderr)
                return REFUSED
        else:
            stored = answers.lookup(c["store"], c["key"])
            mode = answers.mode()
            if stored is None:
                print(
                    f"rc64 ai pokes write: no recorded answer for the current packet "
                    f"({c['key']}, mode {mode})",
                    file=sys.stderr,
                )
                return REPLAY_MISS if mode == "replay" else MISS
            if stored["outcome"] != "accepted":
                print(
                    f"rc64 ai pokes write: the stored answer was {stored['outcome']}",
                    file=sys.stderr,
                )
                return REFUSED
            answer = stored["answer"]
            calls.append(
                calls.log_path(ws.root),
                calls.entry(
                    pokes.TASK,
                    pokes.SUBJECT,
                    run=args.run,
                    key=c["key"],
                    tier=stored["tier"],
                    model=stored["model"],
                    effort=stored["effort"],
                    outcome="accepted",
                    source="replay" if mode == "replay" else "cache",
                ),
            )
        rec = pokes_write.write(ws, c["facts"], answer, c["key"])
    except pokes_write.PokesError as exc:
        for f in exc.findings:
            print(f.text())
        print(f"rc64 ai pokes write: refused: {exc}", file=sys.stderr)
        return REFUSED
    except (WorkspaceError, answers.AnswerError, OSError) as exc:
        print(f"rc64 ai pokes write: {exc}", file=sys.stderr)
        return 2
    print(
        f"wrote _program.pokes version {rec['version']} ({len(rec['pokes'])} pokes), "
        f"{pokes_write.doc_path(ws).relative_to(ws.root)}"
    )
    return 0


def test_all(ws: Any, store: Any, rec: dict[str, Any], say: Any = print) -> dict[str, Any]:
    """Run (or rebuild) every baseline and poked run; the verdicts per poke id."""
    from rc64.ai import poke_tests as pt  # noqa: PLC0415
    from rc64.ai import pokes  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415

    facts_ins = Facts.load(ws).ins()
    plist = rec.get("pokes", [])
    groups: dict[tuple[str, int], list[str]] = {}
    for p in plist:
        t = p["test"]
        ex = t["expect"]
        cells = [*t["watch"], *([ex["cell"]] if ex.get("cell") else [])]
        groups.setdefault((t["script"], int(t["frames"])), []).extend(cells)
    base: dict[tuple[str, int], Any] = {}
    runs = []

    def baseline(script: str, frames: int, cells: list[str]) -> Any:
        req = pt.request(ws, [], script, frames, cells)
        r = pt.run(ws, store, f"baseline:{script}:{frames}", req)
        base[(script, frames)] = (r, cells)
        pic = pt.save_picture(ws, f"baseline-{script}-{frames}", r)
        runs.append(
            {
                "script": script,
                "frames": frames,
                "session": r.session,
                "picture": pic,
                "source": r.source,
                "error": r.error,
            }
        )
        say(f"baseline {script} {frames} frames: {r.source}" + (f" ({r.error})" if r.error else ""))
        return base[(script, frames)]

    def asked(p: dict[str, Any]) -> Any:
        t, over = p["test"], [{"cell": x["addr"], "value": x["value"]} for x in p["bytes"]]
        at = (t["script"], int(t["frames"]))
        return pt.Job(f"poke:{p['id']}", pt.request(ws, over, *at, groups[at]))

    first = [
        pt.Job(f"baseline:{s}:{n}", pt.request(ws, [], s, n, cells))
        for (s, n), cells in groups.items()
    ]
    pt.ahead(ws, store, first + [asked(p) for p in plist])
    for (script, frames), cells in sorted(groups.items()):
        baseline(script, frames, cells)
    own, bad = pt.script_files(ws)
    for why in bad:
        say(f"script file not used: {why}")
    out: dict[str, Any] = {"_baselines": {"runs": runs}}
    for p in plist:
        t = p["test"]
        over = [{"cell": x["addr"], "value": x["value"]} for x in p["bytes"]]
        # the test's own script first; while the baseline never exercises what the test
        # watches, each of the workspace's script files in turn (made to reach a part of the
        # program the profile's scripts do not)
        tries = [(t["script"], int(t["frames"]))]
        tries += [
            (name, int(f["frames"])) for name, f in sorted(own.items()) if name != t["script"]
        ]
        got: Any = None
        for script, frames in tries:
            b, cells = base.get((script, frames)) or baseline(script, frames, groups[tries[0]])
            r = pt.run(ws, store, f"poke:{p['id']}", pt.request(ws, over, script, frames, cells))
            verdict, reason = pt.verdict(t["expect"], b, r, pokes.removed(p, facts_ins))
            got = got or (b, r, verdict, reason, script, frames)
            if not reason.startswith(pt.NOT_EXERCISED):
                got = (b, r, verdict, reason, script, frames)
                break
        b, r, verdict, reason, script, frames = got
        moved = (script, frames) != tries[0]
        if moved:
            reason = (
                f"under the script file {script} ({frames} frames; the test's {t['script']} "
                f"never exercised it): {reason}"
            )
        ids = [f"probe_result:{x.session}>1" for x in (b, r) if not x.error]
        out[p["id"]] = {
            "verdict": verdict,
            "reason": reason,
            "sessions": [b.session, r.session],
            "probe_results": ids,
            "picture": pt.save_picture(ws, p["id"], r),
            "source_run": r.source,
        }
        if moved:
            out[p["id"]]["ran"] = {"script": script, "frames": frames}
        say(f"{p['id']:24} {verdict:11} {reason}")
    return out


def cmd_test(args: argparse.Namespace) -> int:
    from rc64.ai import answers, calls, poke_tests, pokes_write  # noqa: PLC0415

    try:
        ws = _ws(args.workspace)
        rec = pokes_write.current(ws)
        if rec is None or rec.get("status") != "draft":
            print("no pokes to test" + (f" ({rec.get('reason')})" if rec else ""))
            return 0
        store = answers.Store(answers.store_path(ws.root, args.store))
        tests = test_all(ws, store, rec)
        pokes_write.set_tests(ws, tests)
        mode = answers.mode()
        calls.append(
            calls.log_path(ws.root),
            calls.entry(
                poke_tests.TASK,
                "program",
                run=args.run,
                model="tool",
                outcome="accepted",
                source="replay" if mode == "replay" else "live",
            ),
        )
    except poke_tests.TestMiss as exc:
        print(f"rc64 ai pokes test: {exc}; a replay never starts VICE", file=sys.stderr)
        return REPLAY_MISS
    except (WorkspaceError, answers.AnswerError, pokes_write.PokesError, OSError) as exc:
        print(f"rc64 ai pokes test: {exc}", file=sys.stderr)
        return 2
    n = {
        v: sum(1 for k, t in tests.items() if k != "_baselines" and t["verdict"] == v)
        for v in pokes_write.ORDER
    }
    print(
        f"tested {len(tests) - 1} pokes: "
        + ", ".join(f"{v} {c}" for v, c in n.items())
        + "; run `rc64 analyze` for the observed probe_result records"
    )
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    from rc64.ai import pokes_write  # noqa: PLC0415

    try:
        rec = pokes_write.current(_ws(args.workspace))
    except WorkspaceError as exc:
        print(f"rc64 ai pokes show: {exc}", file=sys.stderr)
        return 2
    if rec is None:
        print("no pokes record yet: run /re-variables (rc64 ai pokes packet)")
        return 1
    if args.json:
        print(json.dumps(rec, indent=1, ensure_ascii=False))
        return 0
    print(f"pokes version {rec['version']} ({rec['status']})")
    for p in rec.get("pokes", []):
        print(f"{p['id']:24} {p['kind']:11} {p['test'].get('verdict'):11} {p['basic']}")
    return 0


def add(s: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    ps = s.add_parser(
        "pokes",
        help="cheat pokes from the code, tested on VICE (no model calls)",
        description="The deterministic side of the pokes pass.",
    )
    sub = ps.add_subparsers(dest="pokes_command", metavar="command")

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("workspace", nargs="?")
        p.add_argument("--store", help="answer store (default .rc64/ai/answers.jsonl)")
        p.add_argument("--tiers", metavar="FILE", help="another tier file")

    p = sub.add_parser("candidates", help="what the code offers to poke (facts only)")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_candidates)
    p = sub.add_parser("packet", help="write the cheat-finder packet; key, hit, ask or skip")
    common(p)
    p.add_argument("--out", metavar="FILE")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_packet)
    p = sub.add_parser("check", help="the free checks on an answer (exit 1 refused)")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--answer", required=True, metavar="FILE")
    p.set_defaults(func=cmd_check)
    p = sub.add_parser("record", help="store one attempt's answer and move the ladder")
    common(p)
    p.add_argument("--answer", required=True, metavar="FILE")
    p.add_argument("--agent")
    p.add_argument("--tokens")
    p.add_argument("--outcome", choices=("error", "unknown"))
    p.add_argument("--run")
    p.set_defaults(func=cmd_record)
    p = sub.add_parser("write", help="write _program.pokes and docs/POKES.md")
    common(p)
    p.add_argument("--answer", metavar="FILE")
    p.add_argument("--run")
    p.set_defaults(func=cmd_write)
    p = sub.add_parser("test", help="run every poke's test on VICE (or from the store)")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--store")
    p.add_argument("--run")
    p.set_defaults(func=cmd_test)
    from rc64 import cli_program_triage  # noqa: PLC0415

    cli_program_triage.add(sub, "pokes")
    p = sub.add_parser("show", help="the pokes record")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_show)

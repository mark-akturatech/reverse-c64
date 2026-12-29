"""`rc64 ai deep`: the optional last rewrite's deterministic side (full-rewrite; `/rc64 --deep`).

One model session reads the whole finished program and answers it file by file. `packet` builds the
one packet and says what is left: `ask`, `hit` (every file left is in the store), `written`,
`moved` (written for an earlier state of the program; it stands until `--again`), `too_large` (it
does not fit the model's window: nothing is cut), `questions_open` (questions about the program have
no end yet: `rc64 ai questions` comes first) or `not_ready` (no final rewrite yet). `check`
runs the free checks, the house style and the byte gate on a file's answer; `record` runs them,
stores the answer and writes it; `write` writes what the store holds; `session` logs the session's
tokens; `status` says what is written; `changes` is the list for the owner. No model calls here.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from rc64.store.workspace import Workspace, WorkspaceError

REFUSED, MISS, REPLAY_MISS = 1, 10, 11
TIER_ENV = "RC64_DEEP_TIER"  # (the whole run's --deep-tier, for the sessions under it)
AGENT = "deep-rewriter"
CALL = "deep-rewrite"


def _tier(args: argparse.Namespace) -> tuple[Any, Any]:
    from rc64.ai import plan  # noqa: PLC0415

    cfg = plan.load_tiers(Path(args.tiers) if getattr(args, "tiers", None) else None)
    return cfg, cfg.pick("deep", getattr(args, "tier", None) or os.environ.get(TIER_ENV))


def _load(args: argparse.Namespace) -> dict[str, Any]:
    from rc64.ai import answers, deep, deep_again  # noqa: PLC0415

    ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
    s = deep.scene(ws)
    text, version = deep_again.packet(s)
    files = deep_again.contexts(s)
    keys = {c: answers.key(f"deep-{c}", text, version) for c in files}
    store = answers.Store(answers.store_path(ws.root, args.store))
    return {"ws": ws, "scene": s, "packet": text, "keys": keys, "store": store,
            "version": version}  # fmt: skip


def _states(c: dict[str, Any]) -> dict[str, str]:
    """File -> `written`, `moved` (written under another key), `hit` or `ask`."""
    from rc64.ai import answers, deep  # noqa: PLC0415

    done = deep.contexts(c["ws"].semantics())
    out = {}
    for ctx, key in c["keys"].items():
        rec = done.get(ctx)
        got = answers.lookup(c["store"], key)
        if rec is not None and rec.get("key") == key:
            out[ctx] = "written"
        elif got is not None and got["outcome"] == "accepted":
            out[ctx] = "hit"
        else:
            out[ctx] = "moved" if rec is not None else "ask"
    return out


def _overall(states: dict[str, str], again: bool) -> str:
    got = set(states.values())
    if "ask" in got or (again and "moved" in got):
        return "ask"
    return next((x for x in ("hit", "moved") if x in got), "written")


def _error(what: str, exc: Exception) -> int:
    print(f"rc64 ai deep {what}: {exc}", file=sys.stderr)
    return 2


def cmd_packet(args: argparse.Namespace) -> int:
    from rc64.ai import answers, deep, deep_again, deep_packet, packet_files, tiers  # noqa: PLC0415

    try:
        cfg, tier = _tier(args)
        c = _load(args)
        mode = answers.mode()
    except deep.NotReady as exc:
        print(json.dumps({"answer": "not_ready", "why": str(exc)}) if args.json else str(exc))
        return 2
    except (WorkspaceError, tiers.TierError, answers.AnswerError) as exc:
        return _error("packet", exc)
    states = _states(c)
    left = [x for x, st in states.items() if st == "ask" or (args.again and st == "moved")]
    need, window = deep_packet.needs(c["scene"], c["packet"], list(c["keys"])), cfg.window(tier)
    answer, why = _overall(states, args.again), None
    if window is None:
        return _error("packet", ValueError(f"tiers.json gives no `window` for {tier.model}"))
    if (open_ := deep_again.refused(c["ws"], states, args.again)) is not None:
        answer, why = "questions_open", open_
    if answer == "ask" and need > window:
        answer = "too_large"
        why = (f"the program needs about {need:,} tokens in one session and {tier.model_id} holds "
               f"{window:,}: it is not cut, so the deep rewrite is not run")  # fmt: skip
    root = c["ws"].dir / "ai" / "deep"
    parts = [] if why else packet_files.write_parts(
        root / "packet.txt", c["packet"], deep_packet.READ_CHARS)  # fmt: skip
    info = {
        "answer": answer,
        "why": why,
        "mode": mode,
        "files": states,
        "left": left,
        "packet_parts": [str(p) for p in parts],
        "answer_files": {x: str(root / x / "answer.json") for x in left},
        "tokens_in": deep_packet.tokens(c["packet"]),
        "tokens_out": deep_packet.output(c["scene"], list(c["keys"])),
        "needs": need,
        "window": window,
        "agent": AGENT,
        "tier": tier.name,
        "model": tier.model_id,
        "agent_model": tier.agent_model,
        "effort": tier.effort,
        "prompt_version": c["version"],
        "changes_file": str(
            root / ("CHANGES-2.md" if deep_again.again(c["scene"]) else "CHANGES.md")
        ),
    }
    for x in left:
        (root / x).mkdir(parents=True, exist_ok=True)
    if args.json:
        print(json.dumps(info, indent=1))
    else:
        print(f"{answer}" + (f": {why}" if why else ""))
        print(f"files: {', '.join(f'{x} {st}' for x, st in states.items())}")
        print(f"one session of {tier.model_id} at {tier.effort}: about {info['tokens_in']:,} "
              f"tokens to read, {info['tokens_out']:,} of answers; {need:,} of {window:,} with "
              "its work")  # fmt: skip
        for p in parts:
            print(f"packet {p}")
    return REPLAY_MISS if answer == "ask" and mode == "replay" else 0


def _answer(path: str) -> Any:
    return json.loads(sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8"))


def _one(args: argparse.Namespace) -> tuple[dict[str, Any], Any, list[Any]]:
    from rc64.ai import deep  # noqa: PLC0415
    from rc64.ai.overview import Finding  # noqa: PLC0415

    c = _load(args)
    if args.context not in c["keys"]:
        raise WorkspaceError(f"no file {args.context!r}: one of {', '.join(c['keys'])}")
    try:
        answer = _answer(args.answer)
    except json.JSONDecodeError as exc:
        return c, None, [Finding("schema", "answer", f"not JSON: {exc.msg} at line {exc.lineno}")]
    return c, answer, deep.check(answer, c["scene"], args.context)


def _say(found: list[Any]) -> int:
    for f in found:
        print(f.text())
    print("ok: every check passes" if not found else f"refused: {len(found)} finding(s)")
    return REFUSED if found else 0


def cmd_check(args: argparse.Namespace) -> int:
    from rc64.ai import deep  # noqa: PLC0415

    try:
        return _say(_one(args)[2])
    except (WorkspaceError, deep.NotReady, OSError) as exc:
        return _error("check", exc)


def _written(new: dict[str, Any]) -> str:
    return (f"written: {len(new['changed'])} subject(s) and {len(new.get('tables') or [])} "
            f"table(s) changed, {len(new['checks'])} name(s) a second naming no longer agrees "
            "with")  # fmt: skip


def cmd_record(args: argparse.Namespace) -> int:
    """An accepted answer is stored and written at once: the next file is checked against it."""
    from rc64.ai import answers, deep, deep_again, packet_archive, rewrite_write, tiers  # noqa: PLC0415

    try:
        _cfg, tier = _tier(args)
        c, answer, found = _one(args)
        if found:
            return _say(found)
        if (why := deep_again.refused(c["ws"], {"": "ask"}, False)) is not None:
            raise WorkspaceError(why)
        ctx = args.context
        rec = answers.make(
            f"deep-{ctx}", "program", c["packet"], answer,
            prompt_version=c["version"], actions=[["ai", "deep", "write", ctx]],
            model=tier.model_id, tier=tier.name, effort=tier.effort,
        )  # fmt: skip
        new = deep.write(c["scene"], ctx, answer, c["keys"][ctx], c["store"])
        c["store"].put(rec, c["packet"])
        packet_archive.save(c["ws"].root, c["keys"][ctx], c["packet"])
    except rewrite_write.RewriteError as exc:
        return _say(exc.findings)
    except (WorkspaceError, deep.NotReady, tiers.TierError, answers.AnswerError, OSError) as exc:
        return _error("record", exc)
    left = [x for x, st in _states(c).items() if st in ("ask", "moved")]
    print(f"{ctx}: {_written(new)}; left: {', '.join(left) or 'nothing'}")
    return 0


def cmd_write(args: argparse.Namespace) -> int:
    from rc64.ai import answers, calls, deep, rewrite_write  # noqa: PLC0415

    try:
        c = _load(args)
        states = _states(c)
        mode = answers.mode()
    except (WorkspaceError, deep.NotReady, answers.AnswerError, OSError) as exc:
        return _error("write", exc)
    worst = 0
    for ctx in args.contexts or list(c["keys"]):
        rec = answers.lookup(c["store"], c["keys"].get(ctx, ""))
        if rec is None or rec["outcome"] != "accepted":
            print(f"rc64 ai deep write {ctx}: no recorded answer for the program as it stands "
                  f"({states.get(ctx, 'no such file')})", file=sys.stderr)  # fmt: skip
            worst = max(worst, REPLAY_MISS if mode == "replay" else MISS)
            continue
        try:
            new = deep.write(c["scene"], ctx, rec["answer"], c["keys"][ctx], c["store"])
        except rewrite_write.RewriteError as exc:
            print(f"{ctx}:")
            worst = max(worst, _say(exc.findings))
            continue
        calls.append(calls.log_path(c["ws"].root),
                     calls.entry(f"deep-{ctx}", "program", run=args.run, key=c["keys"][ctx],
                                 tier=rec["tier"], model=rec["model"], effort=rec["effort"],
                                 source="replay" if mode == "replay" else "cache"))  # fmt: skip
        print(f"{ctx}: {_written(new)}")
    print("next: rc64 analyze, rc64 build, rc64 docs, rc64 verify")
    return worst


def cmd_session(args: argparse.Namespace) -> int:
    """The whole session is one model call: its tokens, once, in the call log."""
    from rc64.ai import answers, calls, tiers, transcripts  # noqa: PLC0415

    try:
        _cfg, tier = _tier(args)
        ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
        tokens = json.loads(args.tokens) if args.tokens else transcripts.usage(
            transcripts.find_agent(args.agent))["tokens"]  # fmt: skip
        calls.append(calls.log_path(ws.root),
                     calls.entry(CALL, "program", run=args.run, tier=tier.name,
                                 model=tier.model_id, effort=tier.effort, tokens=tokens,
                                 outcome=args.outcome, agent=args.agent))  # fmt: skip
    except (WorkspaceError, tiers.TierError, answers.AnswerError, transcripts.TranscriptError,
            OSError, json.JSONDecodeError) as exc:  # fmt: skip
        return _error("session", exc)
    print(f"logged one call at {tier.name} ({tier.model_id} {tier.effort}): {json.dumps(tokens)}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    from rc64.ai import answers, deep  # noqa: PLC0415

    try:
        c = _load(args)
    except (WorkspaceError, deep.NotReady, answers.AnswerError, OSError) as exc:
        return _error("status", exc)
    done = deep.contexts(c["ws"].semantics())
    rows = [{"file": x, "state": st, "changed": len((done.get(x) or {}).get("changed") or []),
             "tables": len((done.get(x) or {}).get("tables") or [])}
            for x, st in _states(c).items()]  # fmt: skip
    if args.json:
        print(json.dumps({"files": rows}, indent=1))
        return 0
    for r in rows:
        print(f"{r['file']:18} {r['state']:8} changed {r['changed']}, tables {r['tables']}")
    return 0


def cmd_changes(args: argparse.Namespace) -> int:
    from rc64.ai import deep  # noqa: PLC0415

    try:
        ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
        rows = deep.changes(ws)
    except (WorkspaceError, OSError) as exc:
        return _error("changes", exc)
    if not rows:
        print("no deep rewrite yet (rc64 pipeline run --deep, or /re-deep)")
        return 1
    if args.out:
        Path(args.out).write_text("\n".join(rows) + "\n", encoding="utf-8")
        print(f"wrote {args.out}")
    else:
        print("\n".join(rows))
    return 0


def add(s: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    d = s.add_parser("deep", help="the optional deep rewrite's side: packet, check, record, write, "
                     "session, status, changes (full-rewrite)")  # fmt: skip
    ds = d.add_subparsers(dest="deep_cmd", required=True)

    def one(name: str, fn: Any, hlp: str, context: bool = False) -> argparse.ArgumentParser:
        p: argparse.ArgumentParser = ds.add_parser(name, help=hlp)
        if context:
            p.add_argument("context", help="a file of the packet: a module or `shared`")
            p.add_argument("answer", help="the answer file (- for stdin)")
        p.add_argument("workspace", nargs="?")
        p.add_argument("--store")
        p.add_argument("--tiers", metavar="FILE")
        p.add_argument("--tier", metavar="TIER", help="a tier, or MODEL:EFFORT, in place of the "
                       "`deep` setting of tiers.json")  # fmt: skip
        p.add_argument("--run")
        p.set_defaults(func=fn)
        return p

    p = one("packet", cmd_packet, "the whole program's packet, its estimate and what is left")
    p.add_argument("--json", action="store_true")
    p.add_argument("--again", action="store_true", help="ask again for files written for an "
                   "earlier state of the program")  # fmt: skip
    one("check", cmd_check, "the free checks and the byte gate on a file's answer", True)
    one("record", cmd_record, "check, store and write a file's answer", True)
    p = one("session", cmd_session, "log the session's tokens, once")
    p.add_argument("--agent")
    p.add_argument("--tokens")
    p.add_argument("--outcome", choices=("accepted", "refused"), default="accepted")
    p = one("status", cmd_status, "what is written, stored or left")
    p.add_argument("--json", action="store_true")
    p = one("changes", cmd_changes, "the change list for the owner")
    p.add_argument("--out", metavar="FILE")
    p = ds.add_parser("write", help="write what the store holds")
    p.add_argument("contexts", nargs="*")
    p.add_argument("--workspace", "-w")
    p.add_argument("--store")
    p.add_argument("--run")
    p.set_defaults(func=cmd_write)

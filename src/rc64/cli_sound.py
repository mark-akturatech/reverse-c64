"""`rc64 ai sound`: the sound export's deterministic side.

`packet` builds the whole-program sound packet (or says the program is `silent`) and whether
the answer store holds an answer for it; `check` runs the free checks on an answer and its
converter (the converter run isolated, the proof on rc64's machine); `record` stores one model
attempt (the converter's text inside the answer) and moves the ladder; `write` writes the
`.sid`, the track list, the song lengths, the converter and `docs/SOUND.md` from an answer or
from the store; `prove` runs the frame-by-frame proof on VICE (the hidden display); `image`
writes the 64 KB image a converter reads; `show` prints the current export. No model calls.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from rc64.store.workspace import Workspace, WorkspaceError

REFUSED = 1
MISS = 10
REPLAY_MISS = 11
SILENT = "silent: no code of the program writes the SID; no sound task, no file"


def _ws(arg: str | None) -> Workspace:
    return Workspace.find(Path(arg) if arg else Path.cwd())


def _rom() -> dict[str, bytes]:
    from rc64.load import roms  # noqa: PLC0415

    return roms.locate().images


def _context(args: argparse.Namespace) -> dict[str, Any] | None:
    """The packet, its key, the store and the task; None for a silent program."""
    from rc64.ai import answers, plan  # noqa: PLC0415
    from rc64.semantics import rewritten  # noqa: PLC0415
    from rc64.sound import packet  # noqa: PLC0415

    ws = _ws(args.workspace)
    facts = rewritten.load_after(ws, (ws.semantics().get("_program") or {}).get("sound"))
    if packet.silent(facts):
        return None
    text = packet.build(ws, facts)
    key = answers.key(packet.TASK, text, packet.PROMPT_VERSION)
    store = answers.Store(answers.store_path(ws.root, getattr(args, "store", None)))
    cfg = plan.load_tiers(Path(args.tiers) if getattr(args, "tiers", None) else None)
    rows = plan.build(ws, cfg, ["sound"], facts, {(packet.TASK, "program"): key})
    return {"ws": ws, "facts": facts, "packet": text, "key": key, "store": store, "cfg": cfg,
            "task": rows[0]}  # fmt: skip


def _read(path: str, converter: str | None) -> tuple[Any, str | None, str | None]:
    """(answer, its converter's source, an error)."""
    p = Path(path)
    try:
        answer = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return None, None, f"not JSON: {exc.msg} at line {exc.lineno}"
    src = None
    cp = Path(converter) if converter else p.with_name("converter.py")
    if cp.exists():
        src = cp.read_text(encoding="utf-8")
    elif isinstance(answer, dict) and isinstance(answer.get("converter_source"), str):
        src = answer["converter_source"]
    if isinstance(answer, dict) and src is not None:
        answer["converter_source"] = src
    return answer, src, None


def _print(found: list[Any], rows: list[dict[str, Any]]) -> None:
    from rc64.sound.write import proof_lines  # noqa: PLC0415

    for f in found:
        print(f.text())
    if rows:
        print("\n".join(proof_lines({"backend": "rc64's machine", "date": "now", "rows": rows})))


def cmd_packet(args: argparse.Namespace) -> int:
    from rc64.ai import answers, packet_files  # noqa: PLC0415
    from rc64.semantics.shown import packet_text  # noqa: PLC0415
    from rc64.sound import packet  # noqa: PLC0415

    try:
        c = _context(args)
        if c is None:
            print(json.dumps({"answer": "silent"}) if args.json else SILENT)
            return 0
        mode = answers.mode()
        hit = answers.settled(c["store"], c["key"], c["task"]["attempts_left"]) is not None
    except (WorkspaceError, answers.AnswerError) as exc:
        print(f"rc64 ai sound packet: {exc}", file=sys.stderr)
        return 2
    out = Path(args.out) if args.out else c["ws"].dir / "ai" / "sound" / "packet.txt"
    shown = packet_text(lambda: packet.build(c["ws"], c["facts"]))
    parts = packet_files.write_parts(out, shown)
    t = c["task"]
    info = {
        "packet": str(out), "packet_parts": [str(p) for p in parts],
        "answer_file": str(out.with_name("answer.json")),
        "converter_file": str(out.with_name("converter.py")), "chars": len(shown),
        "key": c["key"], "prompt_version": packet.PROMPT_VERSION,
        "answer": "hit" if hit else "ask", "mode": mode,
        **{k: t[k] for k in ("tier", "model", "agent_model", "effort", "agent", "attempts_left",
                             "state")},
    }  # fmt: skip
    if args.json:
        print(json.dumps(info, indent=1))
    else:
        print(f"packet {out} ({info['chars']:,} chars, {len(parts)} part(s))")
        print(f"key {c['key']} ({packet.PROMPT_VERSION}): {info['answer']} (mode {mode})")
        print(
            f"task sound program: {t['tier']} ({t['model']}, agent model {t['agent_model']}, "
            f"effort {t['effort']}), {t['attempts_left']} attempt(s) left, {t['state']}"
        )
    if not hit and mode == "replay":
        print("rc64 ai sound packet: replay mode and no recorded answer", file=sys.stderr)
        return REPLAY_MISS
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    from rc64.facts import Facts  # noqa: PLC0415
    from rc64.sound import check  # noqa: PLC0415

    try:
        ws = _ws(args.workspace)
        answer, src, err = _read(args.answer, args.converter)
        if err:
            print(f"schema answer: {err}\nrefused: 1 finding(s)")
            return REFUSED
        found, _data, rows = check.check(answer, Facts.load(ws), src, _rom(), not args.no_proof)
    except (WorkspaceError, OSError) as exc:
        print(f"rc64 ai sound check: {exc}", file=sys.stderr)
        return 2
    _print(found, rows)
    print("ok: every check passes" if not found else f"refused: {len(found)} finding(s)")
    return REFUSED if found else 0


def _carried(c: dict[str, Any], answer: Any, key: str) -> dict[str, Any]:
    """The accepted record under `key` whose answer this is: kept for a moved packet, no call."""
    from rc64.ai import answers  # noqa: PLC0415

    for rec in reversed(c["store"].records()):
        if rec["key"].startswith(key) and rec["outcome"] == "accepted":
            if rec["answer"] != answer:
                raise answers.AnswerError(f"the answer under {rec['key']} is another one")
            return dict(rec)
    raise answers.AnswerError(f"no accepted answer under {key}")


def _on_vice(answer: dict[str, Any], facts: Any, data: bytes) -> list[dict[str, Any]]:
    """The proof on VICE: every track without the waits, one that differs again with them."""
    from rc64.sound import check, vice  # noqa: PLC0415

    return check.proof(answer, facts, data, _rom(), lambda ts: vice.run_all(ts, print, wait=False),
                       lambda ts: vice.run_all(ts, print))  # fmt: skip


def _corrected(args: argparse.Namespace, c: dict[str, Any]) -> int:
    """Another answer in place of the accepted one, which VICE refuted after it was recorded. The
    ladder is closed by then, so VICE decides: the old one differs there, the new one does not."""
    from rc64.ai import answers, calls, transcripts  # noqa: PLC0415
    from rc64.sound import check  # noqa: PLC0415
    from rc64.sound import packet as sound_packet  # noqa: PLC0415

    def wrong(answer: Any, src: str | None) -> tuple[list[str], list[Any]]:
        found, data, _rows = check.check(answer, c["facts"], src, _rom())
        if found or data is None:
            return [f.text() for f in found], []
        rows = _on_vice(answer, c["facts"], data)
        return [f.text() for f in check.proof_findings(answer, rows)], rows

    old = answers.lookup(c["store"], c["key"])
    if old is None or old["outcome"] != "accepted":
        raise answers.AnswerError("no accepted answer to correct: record it without --corrected")
    answer, src, err = _read(args.answer, args.converter)
    bad = [err] if err else wrong(answer, src)[0]
    if bad:
        print("\n".join(bad) + "\nrefused: the new answer has to pass every check and VICE")
        return REFUSED
    why = wrong(old["answer"], old["answer"].get("converter_source"))[0]
    if not why:
        print("refused: the accepted answer passes on VICE too, so it stays")
        return REFUSED
    tokens = None
    if args.agent:
        tokens = transcripts.usage(transcripts.find_agent(args.agent))["tokens"]
    rec = answers.make(sound_packet.TASK, sound_packet.SUBJECT, c["packet"], answer,
                       prompt_version=sound_packet.PROMPT_VERSION,
                       actions=[["ai", "sound", "write"]], model=old["model"], tier=old["tier"],
                       effort=old["effort"], tokens=tokens, outcome="accepted")  # fmt: skip
    rec["corrects"] = {"recorded": old["recorded"], "reasons": why[:6]}
    c["store"].put(rec, c["packet"])
    calls.append(calls.log_path(c["ws"].root),
                 calls.entry(sound_packet.TASK, sound_packet.SUBJECT, run=args.run, key=c["key"],
                             tier=old["tier"], model=old["model"], effort=old["effort"],
                             tokens=tokens, source="live", agent=args.agent))  # fmt: skip
    print(f"recorded in place of the answer of {old['recorded']}, which VICE refutes: {why[0]}")
    return 0


def cmd_record(args: argparse.Namespace) -> int:
    from rc64.ai import answers, calls, packet_archive, tiers, transcripts  # noqa: PLC0415
    from rc64.ai.overview import Finding  # noqa: PLC0415
    from rc64.sound import check, packet  # noqa: PLC0415

    try:
        c = _context(args)
        if c is None:
            print(SILENT)
            return REFUSED
        if args.corrected:
            return _corrected(args, c)
        answer, src, err = _read(args.answer, args.converter)
        found = ([Finding("schema", "answer", err)] if err else
                 check.check(answer, c["facts"], src, _rom())[0])  # fmt: skip
        prev = _carried(c, answer, args.carried_from) if args.carried_from else None
        outcome = args.outcome or ("refused" if found else "accepted")
        tokens = json.loads(args.tokens) if args.tokens else None
        if tokens is None and args.agent:
            tokens = transcripts.usage(transcripts.find_agent(args.agent))["tokens"]
        task = c["task"]
        events = tiers.task_events(c["ws"].root, task["kind"], task["subject"], c["key"])
        lad = tiers.fold(c["cfg"], task["base_tier"], events)
        tier = c["cfg"].by_name[lad.tier]
        rec = answers.make(
            packet.TASK, packet.SUBJECT, c["packet"], answer,
            prompt_version=packet.PROMPT_VERSION,
            actions=[["ai", "sound", "write"]] if outcome == "accepted" else [],
            model=tier.model_id, tier=tier.name, effort=tier.effort, tokens=tokens,
            outcome=outcome, source="carried" if prev else "live",
        )  # fmt: skip
        if prev:
            why = "the packet moved; every check passes on it"
            rec["carried"] = {"from": prev["key"], "decision": "carry", "reasons": [why]}
        evidence = "; ".join(f.text() for f in found[:6]) or None
        ev, lad = tiers.attempt(c["cfg"], c["ws"].root, task, events, outcome,
                                evidence=evidence, run=args.run, key=c["key"])  # fmt: skip
        c["store"].put(rec, c["packet"])
        packet_archive.save(c["ws"].root, c["key"], c["packet"])
        calls.append(calls.log_path(c["ws"].root),
                     calls.entry(packet.TASK, packet.SUBJECT, run=args.run, key=c["key"],
                                 tier=ev["tier"], model=ev["model"], effort=ev["effort"],
                                 tokens=tokens, outcome=outcome,
                                 source="carried" if prev else "live",
                                 agent=args.agent))  # fmt: skip
    except (tiers.TierError, answers.AnswerError, transcripts.TranscriptError) as exc:
        print(f"rc64 ai sound record: refused: {exc}", file=sys.stderr)
        return REFUSED
    except (WorkspaceError, OSError, json.JSONDecodeError) as exc:
        print(f"rc64 ai sound record: {exc}", file=sys.stderr)
        return 2
    for f in found:
        print(f.text())
    print(f"recorded {outcome} at {ev['tier']} ({ev['model']} {ev['effort']}) under {c['key']}; "
          f"task {lad.state.replace('_', ' ')}")  # fmt: skip
    return 0 if outcome == "accepted" else REFUSED


def stored(c: dict[str, Any], run: str | None) -> tuple[Any, int]:
    """The accepted answer for the packet from the store (the call logged), or an exit code."""
    from rc64.ai import answers, calls  # noqa: PLC0415
    from rc64.sound import packet  # noqa: PLC0415

    rec = answers.lookup(c["store"], c["key"])
    mode = answers.mode()
    if rec is None:
        print(f"rc64 ai sound: no recorded answer for the current packet ({c['key']}, mode "
              f"{mode}); a replay never calls a model", file=sys.stderr)  # fmt: skip
        return None, REPLAY_MISS if mode == "replay" else MISS
    if rec["outcome"] != "accepted":
        print(f"rc64 ai sound: the stored answer was {rec['outcome']}", file=sys.stderr)
        return None, REFUSED
    calls.append(calls.log_path(c["ws"].root),
                 calls.entry(packet.TASK, packet.SUBJECT, run=run, key=c["key"],
                             tier=rec["tier"], model=rec["model"], effort=rec["effort"],
                             outcome="accepted",
                             source="replay" if mode == "replay" else "cache"))  # fmt: skip
    return rec["answer"], 0


def cmd_write(args: argparse.Namespace) -> int:
    from rc64.ai import answers, packet_archive  # noqa: PLC0415
    from rc64.sound import check, write  # noqa: PLC0415

    try:
        c = _context(args)
        if c is None:
            print(SILENT)
            return 0
        if args.answer:
            answer, src, err = _read(args.answer, args.converter)
            if err:
                print(f"rc64 ai sound write: refused: {err}", file=sys.stderr)
                return REFUSED
        else:
            answer, code = stored(c, args.run)
            if answer is None:
                return code
            src = answer.get("converter_source")
        found, data, rows = check.check(answer, c["facts"], src, _rom(), not args.no_proof)
        if found or data is None:
            _print(found, rows)
            print(f"rc64 ai sound write: refused: {len(found)} finding(s)", file=sys.stderr)
            return REFUSED
        rec = write.write(c["ws"], answer, data, c["key"], c["facts"], rows)
        packet_archive.save(c["ws"].root, c["key"], c["packet"])
    except (WorkspaceError, answers.AnswerError, OSError) as exc:
        print(f"rc64 ai sound write: {exc}", file=sys.stderr)
        return 2
    print(f"wrote _program.sound version {rec['version']} (draft): {rec['tracks']} songs, "
          f"{rec['sounds']} sounds; " + ", ".join(rec["files"]))  # fmt: skip
    return 0


def replay_write(ws: Workspace, answer: dict[str, Any], key: str, facts: Any) -> str | None:
    """Write a stored answer from its converter, without the proof (the bench's current-state
    replay); None when written, else why not."""
    from rc64.sound import check, write  # noqa: PLC0415

    found, data, _rows = check.check(
        answer, facts, answer.get("converter_source"), _rom(), prove=False
    )
    if found or data is None:
        return "; ".join(f.text() for f in found[:3]) or "the converter gave no file"
    write.write(ws, answer, data, key, facts)
    return None


def cmd_prove(args: argparse.Namespace) -> int:
    from rc64.sound import check, vice, write  # noqa: PLC0415

    try:
        c = _context(args)
        if c is None:
            print(SILENT)
            return 0
        if args.answer:
            answer, src, err = _read(args.answer, args.converter)
            if err:
                print(f"rc64 ai sound prove: {err}", file=sys.stderr)
                return REFUSED
        else:
            answer, code = stored(c, args.run)
            if answer is None:
                return code
            src = answer.get("converter_source")
        if src is None or check.imports(src):
            print("rc64 ai sound prove: the converter is missing or refused", file=sys.stderr)
            return REFUSED
        data, why = check.run_converter(src, check.image_bytes(c["facts"]))
        if data is None:
            print(f"rc64 ai sound prove: the converter failed: {why}", file=sys.stderr)
            return REFUSED
        rows = (_on_vice(answer, c["facts"], data) if args.backend == "vice"
                else check.proof(answer, c["facts"], data, _rom()))  # fmt: skip
    except (WorkspaceError, OSError, vice.ViceError) as exc:
        print(f"rc64 ai sound prove: {exc}", file=sys.stderr)
        return 2
    expect = {t["song"]: t.get("expect") for t in answer["tracks"]}
    for r in rows:
        r["expect"] = expect.get(r["song"])
    proof = {"backend": "VICE" if args.backend == "vice" else "rc64's machine",
             "date": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
             "sid_md5": hashlib.md5(data).hexdigest(), "answer_key": c["key"],  # noqa: S324
             "rows": rows}  # fmt: skip
    p = c["ws"].dir / write.PROOF
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(proof, indent=1) + "\n", encoding="utf-8")
    write.refresh(c["ws"], answer, c["facts"].semantics, proof["sid_md5"])
    print("\n".join(write.proof_lines(proof)))
    ok = sum(1 for r in rows if r.get("match"))
    print(f"proof on {proof['backend']}: {ok} of {len(rows)} songs match frame by frame; {p}")
    return 0 if ok == len(rows) else REFUSED


def cmd_live(args: argparse.Namespace) -> int:
    from rc64.facts import Facts  # noqa: PLC0415
    from rc64.sound import check, live, machine, tune, write  # noqa: PLC0415
    from rc64.trace import inputs, profile_store  # noqa: PLC0415
    from rc64.trace.recorder import RecordError  # noqa: PLC0415
    from rc64.trace.vice.capture import CaptureError  # noqa: PLC0415

    try:
        ws = _ws(args.workspace)
        facts = Facts.load(ws)
        if args.answer:
            answer, src, err = _read(args.answer, args.converter)
        else:
            c = _context(args)
            answer, code = stored(c, args.run) if c else (None, 0)
            if answer is None:
                return code
            src, err = answer.get("converter_source"), None
        if err or src is None or check.schema(answer) or check.imports(src):
            print("rc64 ai sound live: the answer or its converter is refused (see check)",
                  file=sys.stderr)  # fmt: skip
            return REFUSED
        data, why = check.run_converter(src, check.image_bytes(facts))
        if data is None:
            print(f"rc64 ai sound live: the converter failed: {why}", file=sys.stderr)
            return REFUSED
        sc, asked = live.script(args.script, profile_store.load(ws.dir / "profile"))
        frames = args.frames or asked or 3000
        marks: dict[int, int] = {}
        for t in answer["tracks"]:
            steps = [tune.step_of(x, "play") for x in t["reference"].get("play") or []]
            marks[t["song"]] = next(x.addr for x in steps if isinstance(x, tune.Call))
        loops = {s["id"]: int(s["frames"]) for s in answer["sounds"] if s.get("loops")}
        songs = {t["song"]: (machine.run(tune.export_tune(data, t["song"], t["frames"]), _rom()),
                             t["frames"], marks[t["song"]], loops.get(t["sound"]))
                 for t in answer["tracks"]}  # fmt: skip
        stream = live.Stream(set(marks.values()))
        if args.until:
            if missing := [n for n in args.until if n not in songs]:
                print(f"rc64 ai sound live: no song {missing[0]}", file=sys.stderr)
                return 2
            stream.enough = live.until(stream, [songs[n] for n in args.until])
        entry = int(str((ws.directives().get("entries") or ["$0"])[0])[1:], 16) or None
        fmt = ws.program_format
        if args.backend == "vice":
            stop = live.on_vice(ws.program_path, fmt, frames, sc, stream, entry)
        else:
            stop = live.on_machine(ws.program_path.read_bytes(), fmt, _rom(), frames, sc, stream,
                                   entry)  # fmt: skip
        frames = stream.ended or frames
        rows = [{"song": n, **live.align(song, length, stream.groups(mark), loop)}
                for n, (song, length, mark, loop) in songs.items()]  # fmt: skip
    except (WorkspaceError, OSError, RecordError, CaptureError, inputs.ScriptError,
            tune.SoundError, StopIteration) as exc:  # fmt: skip
        print(f"rc64 ai sound live: {exc}", file=sys.stderr)
        return 2
    if args.log:
        Path(args.log).write_text(json.dumps({"frames": frames, "stores": stream.stores}) + "\n",
                                  encoding="utf-8")  # fmt: skip
    got = {"backend": "VICE" if args.backend == "vice" else "rc64's machine",
           "script": Path(args.script).name, "frames": frames, "stop": stop,
           "sid_md5": hashlib.md5(data).hexdigest(), "rows": rows}  # noqa: S324  # fmt: skip
    write.save_live(ws, got)
    write.refresh(ws, answer, facts.semantics, str(got["sid_md5"]))
    print("\n".join(write.live_lines([got])))
    return 0


def cmd_writes(args: argparse.Namespace) -> int:
    from rc64.facts import Facts  # noqa: PLC0415
    from rc64.sound import machine, tune  # noqa: PLC0415

    try:
        facts = Facts.load(_ws(args.workspace))
        answer, _src, err = _read(args.answer, None)
        if err:
            print(f"rc64 ai sound writes: {err}", file=sys.stderr)
            return REFUSED
        t = next(t for t in answer["tracks"] if t.get("song") == args.song)
        img = facts.image
        t6 = tune.reference_tune(bytes(img.data), bytes(img.mask), t["reference"],
                                      int(t["frames"]), f"song {args.song}")  # fmt: skip
        r = machine.run(t6, _rom())
        Path(args.out).write_text(
            json.dumps({"frames": r.frames, "stop": r.stop, "writes": r.writes}) + "\n",
            encoding="utf-8",
        )
    except (WorkspaceError, OSError, StopIteration, KeyError, tune.SoundError) as exc:
        print(f"rc64 ai sound writes: {exc!r}", file=sys.stderr)
        return 2
    print(f"wrote {args.out}: {len(r.writes)} SID writes over {r.frames} frames {r.stop}")
    return 0


def cmd_image(args: argparse.Namespace) -> int:
    from rc64.facts import Facts  # noqa: PLC0415
    from rc64.sound import check  # noqa: PLC0415

    try:
        data = check.image_bytes(Facts.load(_ws(args.workspace)))
        Path(args.out).write_bytes(data)
    except (WorkspaceError, OSError) as exc:
        print(f"rc64 ai sound image: {exc}", file=sys.stderr)
        return 2
    print(f"wrote {args.out} ({len(data):,} bytes)")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    from rc64.sound import write  # noqa: PLC0415

    try:
        rec = write.current(_ws(args.workspace).semantics())
    except WorkspaceError as exc:
        print(f"rc64 ai sound show: {exc}", file=sys.stderr)
        return 2
    if rec is None:
        print("no sound export yet: run /re-sound (rc64 ai sound packet)")
        return 1
    print(json.dumps(rec, indent=1))
    return 0


def add(s: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    so = s.add_parser(
        "sound",
        help="the sound export: inventory, converter, multi-song .sid, proof",
        description="The deterministic side of the sound export.",
    )
    sub = so.add_subparsers(dest="sound_command", metavar="command")

    def common(p: argparse.ArgumentParser, answer: bool = False) -> None:
        p.add_argument("workspace", nargs="?")
        p.add_argument("--store", help="answer store (default .rc64/ai/answers.jsonl)")
        p.add_argument("--tiers", metavar="FILE", help="another tier file")
        p.add_argument("--run")
        if answer:
            p.add_argument(
                "--converter",
                metavar="FILE",
                help="the converter (default converter.py beside the answer)",
            )

    p = sub.add_parser("packet", help="write the sound packet; key, hit or ask, tier; or silent")
    common(p)
    p.add_argument("--out", metavar="FILE", help="default .rc64/ai/sound/packet.txt")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_packet)
    p = sub.add_parser("check", help="the free checks on an answer and its converter")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--answer", required=True, metavar="FILE")
    p.add_argument("--converter", metavar="FILE")
    p.add_argument("--no-proof", action="store_true", help="skip the frame-by-frame proof")
    p.set_defaults(func=cmd_check)
    p = sub.add_parser("record", help="store one attempt's answer and move the ladder")
    common(p, answer=True)
    p.add_argument("--answer", required=True, metavar="FILE")
    p.add_argument("--agent", help="the subagent id (tokens from its transcript)")
    p.add_argument("--tokens", help='JSON {"input":..,"output":..,"cache_read":..}')
    p.add_argument(
        "--carried-from",
        metavar="KEY",
        help="no call: the accepted answer under KEY, checked on the moved packet",
    )
    p.add_argument("--corrected", action="store_true", help="in place of the accepted answer "
                   "that VICE refuted; VICE plays both")  # fmt: skip
    p.add_argument("--outcome", choices=("error", "unknown"))
    p.set_defaults(func=cmd_record)
    p = sub.add_parser("write", help="write the .sid and its files from an answer or the store")
    common(p, answer=True)
    p.add_argument("--answer", metavar="FILE")
    p.add_argument("--no-proof", action="store_true", help="skip the frame-by-frame proof")
    p.set_defaults(func=cmd_write)
    p = sub.add_parser("prove", help="the frame-by-frame proof on VICE (or rc64's machine)")
    common(p, answer=True)
    p.add_argument("--answer", metavar="FILE")
    p.add_argument("--backend", choices=("vice", "machine"), default="vice")
    p.set_defaults(func=cmd_prove)
    p = sub.add_parser("live", help="the songs against the program running on its own")
    common(p, answer=True)
    p.add_argument("--answer", metavar="FILE")
    p.add_argument(
        "--script",
        default="idle",
        metavar="S",
        help="an input script file, idle, or profile:NAME (a profile run's events)",
    )
    p.add_argument("--frames", type=int, help="default the profile run's length, else 3000")
    p.add_argument("--until", type=int, nargs="+", metavar="SONG",
                   help="end the run once these songs were heard whole")  # fmt: skip
    p.add_argument("--backend", choices=("vice", "machine"), default="machine")
    p.add_argument(
        "--log", metavar="FILE", help="also write every SID store (frame, register, value)"
    )
    p.set_defaults(func=cmd_live)
    p = sub.add_parser("writes", help="a track's reference SID writes per frame (rc64's machine)")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--answer", required=True, metavar="FILE")
    p.add_argument("--song", required=True, type=int)
    p.add_argument("--out", required=True, metavar="FILE")
    p.set_defaults(func=cmd_writes)
    p = sub.add_parser("image", help="write the 64 KB memory image a converter reads")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--out", required=True, metavar="FILE")
    p.set_defaults(func=cmd_image)
    p = sub.add_parser("show", help="the current sound export")
    p.add_argument("workspace", nargs="?")
    p.set_defaults(func=cmd_show)

"""Looking at the running program.

A look runs the program from its start under an input script to each moment asked for, and gives
for each the picture, the eight hardware sprites as the VIC had them, what the watched cells held
and which code ran since the moment before. A cell can be forced at a frame: the machine is saved
there and goes on with the value in it. It is the probe's own sessions, on VICE behind the hidden
display; each run is stored in the answer store as a tool record keyed by its request, so asked
again (or replayed) it starts no emulator. On rc64's own machine (`machine`) a look is quick, not
stored, and proves nothing: it is for finding the right moment. No model is called here.
"""

from __future__ import annotations

import base64
import json
import re
import shutil
from pathlib import Path
from typing import Any

from rc64.ai import answers, claim_tests, look_sprites, poke_tests
from rc64.analyze.util import hx, parse_hex
from rc64.store.workspace import Workspace
from rc64.trace import inputs

TASK = "look"
PROMPT_VERSION = "look/1"
PREFIX = "look"
PROOF, QUICK = "vice", "machine"
BY = re.compile(r" \(by [^)]*\)")  # (on VICE: where the program stood, not who wrote)
SLICES, SLICE = 10, 600  # a frame is about 5,000 instructions: looked at in this many pieces
MAX_FRAMES = claim_tests.MAX_FRAMES


class LookError(RuntimeError):
    pass


# ---- the request --------------------------------------------------------------------------------


def request(ws: Workspace, script: dict[str, Any], at: list[int], watch: list[str] | None = None,
            force: list[tuple[int, str, str]] | None = None, until: str | None = None,
            backend: str = PROOF, sprites: list[int] | None = None) -> dict[str, Any]:  # fmt: skip
    """`at`: the frames to look at; `force`: (frame, cell, value); `until`: an address that ends the
    last stretch when it runs, before the last frame; `sprites`: hardware sprites to find in the
    frame when they are not in view at its end."""
    if not at or min(at) < 1 or max(at) > MAX_FRAMES:
        raise LookError(f"give the frames to look at, from 1 to {MAX_FRAMES}")
    last = max(at)
    late = [f for f, _c, _v in force or [] if not 0 <= f < last]
    if late:
        raise LookError(f"a cell is forced at a frame before the last look ({last}), not {late[0]}")
    base = poke_tests.base(ws)
    if base is None:
        raise LookError(
            f"the probe starts PRG, snapshot and cartridge inputs, not {ws.program_format}"
        )
    try:
        names = sorted({claim_tests.watch_text(w) for w in watch or []})
        forced = sorted([f, hx(parse_hex(c)), f"${parse_hex(v):02X}"] for f, c, v in force or [])
        stop = f"pc={hx(parse_hex(until))}" if until else None
    except ValueError as exc:
        raise LookError(f"not an address or a value: {exc}") from exc
    return {"program": ws.project()["sha256"], "base": base, "events": script["events"],
            "at": sorted(set(at)), "force": forced, "watch": names, "until": stop,
            "sprites": sorted(set(sprites or [])), "backend": backend}  # fmt: skip


def req_key(req: dict[str, Any]) -> str:
    return answers.key(TASK, json.dumps(req, sort_keys=True), PROMPT_VERSION)


def look_id(req: dict[str, Any]) -> str:
    return f"{PREFIX}:{req_key(req).removeprefix('sha256:')[:10]}"


def shifted(events: list[dict[str, Any]], start: int) -> list[dict[str, Any]]:
    """The input from frame `start` on, as a script of its own: what is held there first."""
    held: dict[str, Any] = {}
    keys: list[str] = []
    out = []
    for e in events:
        if e["frame"] > start:
            out.append({**e, "frame": e["frame"] - start})
            continue
        held |= {k: e[k] for k in ("joy1", "joy2", "phase") if k in e}
        if "keys" in e:
            keys = list(e["keys"])
        keys += [k for k in e.get("keys_down") or [] if k not in keys]
        keys = [k for k in keys if k not in (e.get("keys_up") or [])]
    return [{"frame": 0, **held, "keys": keys}, *out]


# ---- the run ------------------------------------------------------------------------------------


def run(ws: Workspace, store: answers.Store, req: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """The look and where it came from (`cache`, `replay` or `live`)."""
    k = req_key(req)
    if req["backend"] != PROOF:
        return _live(ws, req), "live"
    rec = answers.lookup(store, k)
    if rec is not None and rec["outcome"] == "accepted":
        return rec["answer"], "replay" if answers.mode() == "replay" else "cache"
    if answers.mode() == "replay":
        raise poke_tests.TestMiss(f"no stored look for {look_id(req)}")
    got = _live(ws, req)
    text = json.dumps(req, sort_keys=True)
    store.put(answers.make(TASK, look_id(req), text, got, prompt_version=PROMPT_VERSION,
                           model="tool"), text)  # fmt: skip
    return got, "live"


def _live(ws: Workspace, req: dict[str, Any]) -> dict[str, Any]:
    from rc64.probe import backends, session, state  # noqa: PLC0415

    work = ws.dir / "ai" / "looks" / "states"
    work.mkdir(parents=True, exist_ok=True)
    tag = look_id(req).replace(":", "-") + ("" if req["backend"] == PROOF else "-quick")
    force: dict[int, list[dict[str, str]]] = {}
    for f, c, v in req["force"]:
        force.setdefault(f, []).append({"cell": c, "value": v})
    made: list[str] = []
    out: list[dict[str, Any]] = []

    def start(base: dict[str, Any], frame: int) -> Any:
        name = f"{tag}-{len(made)}"
        if (session.root(ws) / name).exists():
            session.drop(ws, name)
        f = work / f"{name}.json"
        f.write_text(json.dumps({"base": base, "overrides": force.get(frame, [])}))
        s = session.start(ws, f, req["backend"], name, None)
        made.append(name)
        return s

    try:
        s = start(req["base"], 0)
        now = 0
        for to in sorted({*req["at"], *(f for f in force if f)}):
            options: dict[str, Any] = {"watch": req["watch"]} if req["watch"] else {}
            if req["until"] and to == req["at"][-1]:
                options["until"] = [req["until"]]
            script = {"format": inputs.FORMAT, "events": shifted(req["events"], now)}
            step = session.step(s, backends.StepRequest(
                to - now, script, None, poke_tests.time_limit(to - now), options))  # fmt: skip
            v = step["variants"][0]
            stop = v.get("stop") or {}
            if stop.get("reason") == "time_limit":
                raise LookError(f"the run stopped before frame {to} for lack of time")
            m = s.machine(0)
            seen = _in_frame(s, m, req, to) if to in req["at"] else {}
            shot = (s.dir / "steps" / f"{step['step']:04d}-0.png").read_bytes()
            out.append({
                "from": now, "frame": now + int(stop.get("frame") or v.get("frames") or to - now),
                "asked": to in req["at"], "stop": stop, "forced": force.get(now, []),
                "picture": base64.b64encode(shot).decode(), "sprites": look_sprites.table(m),
                "shown": seen,
                "executed": [[r["start"], r["end"]] for r in v.get("executed") or []],
                "watched": claim_tests.watched(poke_tests.Run(s.name, step, None, "live")),
            })  # fmt: skip
            if stop.get("reason") == "jam" or (options.get("until") and to == req["at"][-1]):
                break
            now = to
            if to in force:
                session.checkpoint(s, "at")
                s = start({"kind": "checkpoint", "name": f"{s.name}/at"}, to)
    except (session.ProbeError, state.StateError, backends.BackendError, OSError) as exc:
        raise LookError(str(exc)) from exc
    finally:
        for name in made:
            shutil.rmtree(session.root(ws) / name, ignore_errors=True)
    return {"id": look_id(req), "program": req["program"], "backend": req["backend"], "looks": out}


def _in_frame(s: Any, m: Any, req: dict[str, Any], at: int) -> dict[str, list[dict[str, Any]]]:
    """The sprites asked for that are not in view at the stop, as the next frame shows them: a
    program that uses a sprite several times a frame puts it out of view after the last."""
    from rc64.probe import backends, session  # noqa: PLC0415

    todo = [n for n in req["sprites"] if not look_sprites.in_view(look_sprites.table(m)[n])]
    if not todo:
        return {}
    session.checkpoint(s, tag := f"frame-{at}")
    b = session.branch(s.ws, f"{s.name}/{tag}")
    out: dict[str, list[dict[str, Any]]] = {str(n): [] for n in todo}
    try:
        script = {"format": inputs.FORMAT, "events": shifted(req["events"], at)[:1]}
        for _ in range(SLICES):
            session.step(b, backends.StepRequest(None, script, SLICE, poke_tests.time_limit(1)))
            rows = look_sprites.table(b.machine(0))
            for n in todo:
                if look_sprites.in_view(rows[n]) and rows[n] not in out[str(n)]:
                    out[str(n)].append(rows[n])
    finally:
        session.drop(s.ws, b.name)
    return out


# ---- what a session reads -----------------------------------------------------------------------


def directory(ws: Workspace, lid: str) -> Path:
    return ws.dir / "ai" / "looks" / lid.replace(":", "-")


def known(ws: Workspace, store: answers.Store) -> dict[str, dict[str, Any]]:
    """Look id -> what it showed, for the looks stored about this program."""
    sha = ws.project()["sha256"]
    out = {}
    for r in store.records():
        if r.get("task") == TASK and r.get("outcome") == "accepted" \
                and r["answer"].get("program") == sha:  # fmt: skip
            out[str(r["subject"])] = r["answer"]
    return out


def pictures(ws: Workspace, got: dict[str, Any], sprites: list[int]) -> list[Path]:
    """The look's pictures as files, twice their size; one more per sprite asked for."""
    d = directory(ws, got["id"] if got["backend"] == PROOF else got["id"] + "-quick")
    d.mkdir(parents=True, exist_ok=True)
    out = []
    for x in got["looks"]:
        if not x["asked"]:
            continue
        shot = base64.b64decode(x["picture"])
        p = d / f"frame-{x['frame']}.png"
        p.write_bytes(look_sprites.larger(shot, 2))
        out.append(p)
        for n in sprites:
            for i, sp in enumerate(x["shown"].get(str(n)) or [x["sprites"][n]]):
                p = d / f"frame-{x['frame']}-sprite-{n}{f'-{i + 1}' if i else ''}.png"
                p.write_bytes(look_sprites.beside(sp, shot))
                out.append(p)
    return out


def lines(facts: Any, got: dict[str, Any], sprites: list[int]) -> list[str]:
    """The look in words, with today's names."""
    from rc64.semantics.shown import names_of  # noqa: PLC0415

    names = names_of(facts)
    routines = sorted((parse_hex(r.id[2:]), r.id) for r in facts.of("routine"))
    before: set[str] = set()
    out = [
        f"{got['id']} on {got['backend']}"
        + (
            ""
            if got["backend"] == PROOF
            else " (rc64's own machine: finds the moment, proves "
            "nothing, and its frames may differ from vice's: run it again there for a proof)"
        )
    ]
    for x in got["looks"]:
        stop = x["stop"]
        out.append(f"frame {x['frame']}: stopped by {stop.get('reason')} at {stop.get('pc')}")
        if x["forced"]:
            out.append("  forced: " + ", ".join(f"{o['cell']} = {o['value']} at frame {x['from']}"
                                                for o in x["forced"]))  # fmt: skip
        spans = [(parse_hex(a), parse_hex(b)) for a, b in x["executed"]]
        ran = {
            names.at.get(a, rid) for a, rid in routines if any(lo <= a <= hi for lo, hi in spans)
        }
        new = sorted(ran - before)
        out.append(f"  routines that ran since frame {x['from']}: {len(ran)}"
                   + (f"; for the first time: {', '.join(new)}" if new else ""))  # fmt: skip
        gone = sorted(before - ran)
        if gone:
            out.append(f"  ran before and not now: {', '.join(gone)}")
        before |= ran
        out += [f"  {BY.sub('', w) if got['backend'] == PROOF else w}" for w in x["watched"]]
        away = 0
        for sp in x["sprites"]:
            if look_sprites.in_view(sp) or sp["n"] in sprites:
                out.append(f"  {look_sprites.line(sp)}")
            away += sp["on"] and not look_sprites.in_view(sp) and sp["n"] not in sprites
            out += [f"    within the next frame: {look_sprites.line(o)}"
                    for o in x["shown"].get(str(sp["n"]), [])]  # fmt: skip
        if away:
            out.append(
                f"  {away} more sprite(s) are on and out of view at the frame's end (ask for "
                "one with --sprite to find it within the frame)"
            )
    return out

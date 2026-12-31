"""Poke tests on VICE.

Each poke runs as a probe session on the `vice` backend (VICE only through the probe, which
starts it on a hidden Xvfb display) from the program's start, its bytes as state overrides,
for the test's frames under the profile's recorded input script, watching the test's cells one
watch per cell. One baseline per script and frames watches every cell its tests watch. The
verdict is computed from the two observed steps (the D9 table). A run's step result and picture
are stored in the answer store as a tool record keyed by the request, so a later run (a replay)
rebuilds the session from the store with no VICE run. No model is called here.
"""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rc64.ai import answers, pokes
from rc64.analyze.util import hx, parse_hex
from rc64.store.workspace import Workspace

TASK = "poke-test"
PROMPT_VERSION = "poke-test/1"
BACKEND = "vice"
NOT_EXERCISED = "not exercised by the test input"
NOT_RUN = "the test could not run"  # (a verdict's reason starts with it: no run, or one cut short)


class TestMiss(RuntimeError):
    """Replay mode and no stored run for a request."""


@dataclass
class Run:
    session: str
    step: dict[str, Any]  # the step result (`steps/0001.json`)
    picture: bytes | None
    source: str  # live, cache or replay
    error: str | None = None

    @property
    def variant(self) -> dict[str, Any]:
        return self.step["variants"][0] if self.step.get("variants") else {}


STEP_OPTIONS = ("exact", "until", "stores")


def base(ws: Workspace) -> dict[str, Any] | None:
    fmt = ws.program_format
    if fmt == "prg":
        return {"kind": "post_boot"}
    if fmt == "vsf":
        return {"kind": "input"}
    if fmt == "crt":
        return {"kind": "cartridge"}
    return None


def script_dir(ws: Workspace) -> Path:
    return ws.dir / "input" / "scripts"


def script_files(ws: Workspace) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """The workspace's own input scripts (`.rc64/input/scripts/NAME.json`, the input script
    format plus `frames`, how long the script runs, and `note`, how it was made): name ->
    {events, frames, note}; and what is wrong with any file that is not one."""
    from rc64.trace import inputs  # noqa: PLC0415

    out: dict[str, dict[str, Any]] = {}
    bad: list[str] = []
    d = script_dir(ws)
    for f in sorted(d.glob("*.json")) if d.is_dir() else []:
        try:
            sc = inputs.load(f)
            obj = json.loads(f.read_text())
        except (inputs.ScriptError, OSError, ValueError) as exc:
            bad.append(str(exc))
            continue
        frames = obj.get("frames")
        if not isinstance(frames, int) or isinstance(frames, bool) or frames < 1:
            bad.append(f"{f.name}: `frames` is how many frames the script runs (from 1)")
            continue
        out[f.stem] = {
            "events": sc.to_json()["events"],
            "frames": frames,
            "note": str(obj.get("note") or ""),
        }
    return out, bad


def script(ws: Workspace, name: str, frames: int) -> dict[str, Any]:
    """The events of the workspace's script file `name`, else the profile's recorded events for
    `name`; `joystick` regenerated from its seed so it covers the test's frames."""
    from rc64.trace import inputs, profile  # noqa: PLC0415

    own = script_files(ws)[0].get(name)
    if own is not None:
        return {"format": inputs.FORMAT, "source": f"file:{name}", "events": own["events"]}
    if name == "joystick":
        return dict(profile.script("joystick", frames).to_json())
    rec = pokes.scripts(ws).get(name) or {}
    return {"format": inputs.FORMAT, "source": f"profile:{name}", "events": rec.get("events", [])}


def watches(cells: list[str]) -> list[str]:
    return [f"c{parse_hex(c):04X}={hx(parse_hex(c))}" for c in sorted(set(cells), key=parse_hex)]


def request(
    ws: Workspace, overrides: list[dict[str, str]], name: str, frames: int, cells: list[str]
) -> dict[str, Any]:
    return {
        "program": ws.project()["sha256"],
        "base": base(ws),
        "overrides": overrides,
        "script": script(ws, name, frames),
        "frames": frames,
        "watch": watches(cells),
        "backend": BACKEND,
    }


def req_key(req: dict[str, Any], task: str = TASK, pv: str = PROMPT_VERSION) -> str:
    return answers.key(task, json.dumps(req, sort_keys=True), pv)


def session_name(subject: str, req: dict[str, Any], prefix: str = "poke") -> str:
    tag = hashlib.sha256(json.dumps(req, sort_keys=True).encode()).hexdigest()[:8]
    return f"{prefix}-{subject.removeprefix(prefix + ':').replace(':', '-')}-{tag}"


def _restore(ws: Workspace, name: str, rec: dict[str, Any]) -> Run:
    """The session's files from a stored run (no backend call)."""
    from rc64.probe import session  # noqa: PLC0415

    ans = rec["answer"]
    d = session.root(ws) / name
    meta = dict(ans["session"])
    meta["name"] = name
    meta["replayed"] = rec["key"]
    session._write_json(d / "session.json", meta)
    step = dict(ans["step"])
    step["session"] = name
    session._write_json(d / "steps" / "0001.json", step)
    pic = base64.b64decode(ans["picture"]) if ans.get("picture") else None
    if pic:
        session._write(d / "steps" / "0001-0.png", pic)
    return Run(name, step, pic, "replay" if answers.mode() == "replay" else "cache")


def run(
    ws: Workspace,
    store: answers.Store,
    subject: str,
    req: dict[str, Any],
    task: str = TASK,
    pv: str = PROMPT_VERSION,
    prefix: str = "poke",
) -> Run:
    """One test run: from the store when it holds this request, else live on VICE (replay mode
    raises `TestMiss`). A backend that cannot run gives a Run with `error`. `task`, `pv` and
    `prefix` name a claim test's own series; a request's `exact` and `until`
    (watch names, `pc=$ADDR`) are step options."""
    from rc64.probe import backends, session  # noqa: PLC0415

    k = req_key(req, task, pv)
    name = session_name(subject, req, prefix)
    rec = answers.lookup(store, k)
    if rec is not None and rec["outcome"] == "accepted":
        got = _restore(ws, name, rec)
        if short(got, req) is None or answers.mode() == "replay":
            return _checked(got, req)
        # a stored run the time limit cut short is run again: its verdict said nothing
    if answers.mode() == "replay":
        raise TestMiss(f"no stored {task} run for {subject} ({k})")
    if req["base"] is None:
        return Run(
            name,
            {},
            None,
            "live",
            f"the probe starts PRG, snapshot and cartridge inputs, not {ws.program_format}",
        )
    states = ws.dir / "ai" / "pokes" / "states"
    states.mkdir(parents=True, exist_ok=True)
    sfile = states / f"{name}.json"
    sfile.write_text(json.dumps({"base": req["base"], "overrides": req["overrides"]}, indent=1))
    if (session.root(ws) / name).exists():
        session.drop(ws, name)
    try:
        s = session.start(ws, sfile, BACKEND, name, None)
        step = session.step(
            s,
            backends.StepRequest(
                req["frames"], req["script"], None, time_limit(req["frames"]),
                {"watch": req["watch"], **{o: req[o] for o in STEP_OPTIONS if req.get(o)}},
            ),
        )  # fmt: skip
    except (session.ProbeError, backends.BackendError) as exc:
        return Run(name, {}, None, "live", str(exc))
    png = s.dir / "steps" / "0001-0.png"
    pic = png.read_bytes() if png.is_file() else None
    answer = {
        "session": s.meta,
        "step": step,
        "picture": base64.b64encode(pic).decode() if pic else None,
    }
    store.put(
        answers.make(
            task,
            subject,
            json.dumps(req, sort_keys=True),
            answer,
            prompt_version=pv,
            model="tool",
            outcome="accepted",
        ),
        json.dumps(req, sort_keys=True),
    )
    return _checked(Run(name, step, pic, "live"), req)


@dataclass(frozen=True)
class Job:
    """One run to make ahead: `run`'s own arguments."""

    subject: str
    req: dict[str, Any]
    task: str = TASK
    pv: str = PROMPT_VERSION
    prefix: str = "poke"


class _Aside(answers.Store):
    """The store for a run in a process of its own: what it would write is handed back."""

    made: list[tuple[dict[str, Any], str | None]]

    def put(self, rec: dict[str, Any], packet: str | None = None) -> None:
        self.made.append((rec, packet))


def _aside(job: tuple[Workspace, Path, Job]) -> list[tuple[dict[str, Any], str | None]]:
    ws, path, j = job
    store = _Aside(path)
    store.made = []
    try:
        run(ws, store, j.subject, j.req, j.task, j.pv, j.prefix)
    except (ValueError, OSError, RuntimeError):
        return []  # (it is run again in its turn, which says what is wrong)
    return store.made


def ahead(ws: Workspace, store: answers.Store, jobs: list[Job]) -> int:
    """Make the runs the store does not hold, a few at a time side by side (each has a machine
    and a display of its own), and store them: the tests then find them there, in any order."""
    from rc64.relocate.evidence import spread  # noqa: PLC0415

    if answers.mode() == "replay":
        return 0
    have = store.latest()
    todo: dict[str, Job] = {}
    for j in jobs:
        k = req_key(j.req, j.task, j.pv)
        if k not in have and j.req["base"] is not None:
            todo.setdefault(k, j)
    if len(todo) < 2:
        return 0
    # (the longest first, so that none is left to run alone at the end)
    order = sorted(todo.values(), key=lambda j: -int(j.req["frames"]))
    made = [x for got in spread(_aside, [(ws, store.path, j) for j in order]) for x in got]
    for rec, packet in made:
        store.put(rec, packet)
    return len(made)


def time_limit(frames: int) -> float:
    """Seconds a test run may take: a minute, and a tenth of a second per frame (VICE runs a
    frame in a fiftieth at normal speed, on a busy machine slower): a run stops at its frames,
    so a generous limit costs nothing."""
    return 60.0 + frames / 10


def short(r: Run, req: dict[str, Any]) -> str | None:
    """Why the run stopped before its frames for lack of time, or None."""
    stop = r.variant.get("stop") or {}
    ran = r.variant.get("frames")
    if stop.get("reason") == "time_limit" and isinstance(ran, int) and ran < req["frames"]:
        return f"the run stopped at frame {ran} of {req['frames']} (time limit)"
    return None


def _checked(r: Run, req: dict[str, Any]) -> Run:
    """A run cut short by the time limit is a run that could not finish: its error says so, so
    no verdict rests on the frames it never ran."""
    why = short(r, req)
    if why is not None and r.error is None:
        r.error = why
    return r


# ---- verdicts ---------------------------------------------------------------------------------


def _bytes(text: str) -> list[int]:
    return [int(x.strip().lstrip("$"), 16) for x in str(text).split(",") if x.strip()]


def values(run: Run, cell: str) -> list[int]:
    """Every value the cell held in the run, in order (first the value before its first change,
    then each new value)."""
    name = watches([cell])[0].split("=")[0]
    w = next((t for t in run.variant.get("timeline", []) if t.get("watch") == name), None)
    if w is None:
        return []
    frames = w.get("frames") or []
    if not frames:
        return _bytes(w.get("value", ""))[:1]
    out = _bytes(frames[0]["old"])[:1]
    for f in frames:
        out += _bytes(f["new"])[:1]
    return out


def writes(run: Run, cell: str) -> list[tuple[str, int, int, Any]]:
    """Each change of the cell in the run as (the instruction that made it, old, new, the
    instruction count when it was made); the instruction is "" when the run does not say."""
    name = watches([cell])[0].split("=")[0]
    w = next((t for t in run.variant.get("timeline", []) if t.get("watch") == name), None)
    out = []
    for f in (w or {}).get("frames") or []:
        old, new = _bytes(f["old"])[:1], _bytes(f["new"])[:1]
        if old and new:
            out.append((str(f.get("pc", "")), old[0], new[0], f.get("steps")))
    return out


def changes(run: Run, cell: str, direction: str, shared: frozenset[Any] = frozenset()) -> int:
    """How often the cell changed in `direction`, leaving out the changes in `shared`: made by
    the same instruction with the same values after the same number of instructions in both
    runs, so before the poke changed anything the program did (a start-up clear)."""
    pairs = [(a, b) for pc, a, b, n in writes(run, cell)
             if not pc or n is None or (pc, a, b, n) not in shared]  # fmt: skip
    if not writes(run, cell):  # no frames: the values alone
        vs = values(run, cell)
        pairs = list(zip(vs, vs[1:], strict=False))
    if direction == "down":
        return sum(1 for a, b in pairs if b < a)
    if direction == "up":
        return sum(1 for a, b in pairs if b > a)
    return sum(1 for a, b in pairs if b != a)


def alike(a: Run, b: Run, cell: str) -> frozenset[Any]:
    """The changes of the cell both runs make alike, as each run's `writes` give them: the same
    instruction, values and instruction count; and the cell's first change in both, by one
    instruction with the same values in the same frame. The bytes of a poke can move a start-up
    clear by some instructions: it is still the program's own clear."""
    wa, wb = writes(a, cell), writes(b, cell)
    out = set(wa) & set(wb)
    if wa and wb and wa[0][0] and wa[0][:3] == wb[0][:3]:
        first = [_first_frame(r, cell) for r in (a, b)]
        if first[0] is not None and first[0] == first[1]:
            out |= {wa[0], wb[0]}
    return frozenset(out)


def _first_frame(run: Run, cell: str) -> int | None:
    name = watches([cell])[0].split("=")[0]
    w = next((t for t in run.variant.get("timeline", []) if t.get("watch") == name), None)
    frames = (w or {}).get("frames") or []
    return frames[0].get("frame") if frames else None


def executed(run: Run, addr: str) -> bool:
    """The address ran (a range's end is its last byte, `probe.ran`)."""
    a = parse_hex(addr)
    return any(
        parse_hex(r["start"]) <= a <= parse_hex(r["end"]) for r in run.variant.get("executed", [])
    )


def verdict(
    expect: dict[str, Any], baseline: Run, poked: Run, removed: set[int] | None = None
) -> tuple[str, str]:
    """(confirmed | refuted | unconfirmed, the reason) by the D9 table. `removed`: what the poke
    takes out by construction (`pokes.removed`); an `avoid` of one of them cannot fail."""
    if baseline.error or poked.error:
        return "unconfirmed", f"{NOT_RUN}: {poked.error or baseline.error}"
    k = expect["kind"]
    if k == "avoid" and parse_hex(expect["addr"]) in (removed or set()):
        return "unconfirmed", (
            f"{expect['addr']} is patched out by the poke itself: the test cannot fail"
        )
    if k == "value":
        v = pokes.value_of(expect["value"])
        cell = expect["cell"]
        if v in values(poked, cell) and v not in values(baseline, cell):
            return "confirmed", f"{cell} held ${v:02X} only in the poked run"
        if v not in values(poked, cell):
            return "refuted", f"{cell} never held ${v:02X} in the poked run"
        return "unconfirmed", f"{cell} held ${v:02X} in the baseline too"
    if k == "steady":
        d, cell = expect.get("direction") or "any", expect["cell"]
        # a change both runs make alike while they are still the same run (a start-up clear)
        # says nothing about the poke
        shared = alike(baseline, poked, cell)
        b, p = changes(baseline, cell, d, shared), changes(poked, cell, d, shared)
        if not b:
            return (
                "unconfirmed",
                f"{NOT_EXERCISED}: the baseline never changed {cell} ({d})"
                + (f" apart from {len(shared)} change(s) both runs make alike" if shared else ""),
            )
        if p:
            return "refuted", f"{expect['cell']} still changed {p} time(s) ({d}) in the poked run"
        return (
            "confirmed",
            f"{expect['cell']} changed {b} time(s) ({d}) in the baseline, never poked",
        )
    if k == "avoid":
        if not executed(baseline, expect["addr"]):
            return "unconfirmed", f"{NOT_EXERCISED}: the baseline never ran {expect['addr']}"
        if executed(poked, expect["addr"]):
            return "refuted", f"the poked run still ran {expect['addr']}"
        return "confirmed", f"the baseline ran {expect['addr']}, the poked run never did"
    if k == "reach":
        if executed(baseline, expect["addr"]):
            return "unconfirmed", f"the baseline ran {expect['addr']} too"
        if not executed(poked, expect["addr"]):
            return "refuted", f"the poked run never ran {expect['addr']}"
        return "confirmed", f"only the poked run ran {expect['addr']}"
    same = baseline.picture is not None and baseline.picture == poked.picture
    if baseline.picture is None or poked.picture is None:
        return "unconfirmed", "no picture to compare"
    return ("refuted", "the pictures are equal") if same else ("confirmed", "the pictures differ")


def picture_path(ws: Workspace, name: str) -> Path:
    return ws.root / "docs" / "pokes" / f"{name}.png"


def save_picture(ws: Workspace, name: str, run: Run) -> str | None:
    if not run.picture:
        return None
    p = picture_path(ws, name)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(run.picture)
    return str(p.relative_to(ws.root))

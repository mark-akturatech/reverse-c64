"""One workspace's search for the real start: its input, its answers, its decision.

`.rc64/start/state.json` holds the answers given (each with the screen it answers), the answer
that names the start, and the proofs that failed; the path itself is `path.json`, a function of
the input and the answers. Model answers get here through `rc64 ai start record` only.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.load import disk, formats, p00
from rc64.start import proof, rule, trail, vice
from rc64.start.path import MAX_ANSWERS, Disk, PathError, Route, autostarts
from rc64.start.scout import Candidate
from rc64.store.workspace import Workspace
from rc64.trace import inputs

SEARCHED = ("prg", *formats.CONTAINERS, "vsf")
LOADED = "loaded"
PROOFS = 2  # failed proofs before the search falls back


class SearchError(ValueError):
    """The search cannot run on this workspace."""


def start_dir(ws: Workspace) -> Path:
    return ws.dir / "start"


class Search:
    def __init__(self, ws: Workspace) -> None:
        self.ws = ws
        self.dir = start_dir(ws)
        self.name, self.data = original(ws)
        self.fmt, self.box, self.program, self.entry = _program(ws, self.name, self.data)
        self.state = self._load()
        self.route = self.follow(self.answers)

    # ---- the path -------------------------------------------------------------------------------

    def follow(self, answers: list[dict[str, Any]]) -> Route:
        """The path under `answers`. Where a disk's own loader needs the real drive, the disk is
        booted in VICE with the answers up to there, and the path goes on from the machine at the
        end of that loading."""
        route = Route(self.program, self.fmt, self.entry, self.box, self.dir)
        route.follow(answers)
        self.legs: list[dict[str, Any]] = []
        while self.box is not None and route.stop and route.stop["reason"] == "needs_drive":
            done = route.rests[:-1] if route.rests[-1]["why"] == "stopped" else route.rests
            k = len(done)
            if self.legs and self.legs[-1]["answers"] >= k:
                break  # (the machine VICE saved wants the drive at once: no way past it here)
            got = vice.leg(self.box.data, answers[:k], self.dir)
            self.legs.append({k: v for k, v in got.items() if k != "machine"} | {"answers": k})
            if got["machine"] is None:
                break
            route = Route(got["machine"], "vsf", None, self.box, self.dir, None, done)
            route.follow(answers)
        return route

    # ---- the state ------------------------------------------------------------------------------

    def _load(self) -> dict[str, Any]:
        import hashlib  # noqa: PLC0415

        new: dict[str, Any] = {
            "format": 1, "input_sha256": hashlib.sha256(self.data).hexdigest(),
            "decision": None, "answers": [], "final": None, "failed": [], "idle": None,
        }  # fmt: skip
        try:
            got = json.loads((self.dir / "state.json").read_text())
        except (OSError, ValueError):
            return new
        same = got.get("input_sha256") == new["input_sha256"] and got.get("format") == 1
        return got if same else new

    def save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        for name, obj in (("state.json", self.state), ("path.json", self.path())):
            (self.dir / name).write_text(json.dumps(obj, indent=1, sort_keys=True) + "\n")

    @property
    def answers(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = self.state["answers"]
        return out

    def path(self) -> dict[str, Any]:
        return {**self.route.to_json(), "vice": self.legs}

    # ---- the decision ---------------------------------------------------------------------------

    def decide(self, ask: bool = False) -> dict[str, Any]:
        """The free rule's decision, taken once at the first rest and kept."""
        got: dict[str, Any] | None = self.state["decision"]
        if got is None or (ask and got["rule"] != "ask"):
            at = self.route
            if self.answers:
                at = self.follow([])
            got = self.state["decision"] = rule.decide(at, ask)
            self.save()
        return got

    def given(self) -> str | None:
        """Why no more is asked: too many answers, or the path came to a stop."""
        if len(self.answers) >= MAX_ANSWERS:
            return f"{MAX_ANSWERS} screens were answered and the program was not found"
        if self.route.stop is not None:
            s = self.route.stop
            return f"the path stopped: {s['reason']} at {s['pc']} {s['detail']}".strip()
        return None

    def add(self, answer: dict[str, Any]) -> None:
        """An accepted answer: the next input, or the one that names the start."""
        if answer["do"] in ("press", "wait"):
            keep = ("do", "keys", "frames", "opposite", "asks", "why")
            row = {k: answer[k] for k in keep if answer.get(k) is not None}
            row["rest"] = self.route.rests[-1]["id"]
            self.answers.append(row)
            self.route = self.follow(self.answers)
        else:
            self.state["final"], self.state["idle"] = answer, None
        self.save()

    def tell(self, answer: dict[str, Any]) -> bool:
        """What the program does on its own, as the model saw it. False when it is being played
        already: something given to an earlier stage went on into it, so the start is refused."""
        if answer["what"] == "in_play":
            self.fail({"ok": False, "why": "with no input at all the program is already being "
                       f"played: {answer['says']}"})  # fmt: skip
            return False
        self.state["idle"]["answer"] = answer
        self.save()
        return True

    def fail(self, why: dict[str, Any]) -> bool:
        """A proof failed: True when the question goes back to the model."""
        self.state["failed"].append({"answer": self.state["final"], "proof": why})
        self.state["final"] = self.state["idle"] = None
        self.save()
        return len(self.state["failed"]) < PROOFS

    # ---- a start --------------------------------------------------------------------------------

    def candidate(self, ref: str) -> tuple[int, int, Candidate | None]:
        """(address, step, hand-over) of a start: a hand-over's id, an address the path ran, or
        `loaded`: the machine VICE saved at the end of a loading."""
        assert self.route.m is not None
        if ref == LOADED:
            if self.route.fmt != "vsf":
                raise SearchError("no part of this path ran in VICE")
            return self.route.start_pc, 0, None
        got = self.route.m.handovers()
        if ref.startswith("h") and ref[1:].isdigit():
            i = int(ref[1:]) - 1
            if not 0 <= i < len(got):
                raise SearchError(f"the path has no hand-over {ref}")
            return got[i].dst, got[i].step, got[i]
        try:
            pc = parse_hex(ref if ref.startswith("$") else "$" + ref)
        except ValueError:
            raise SearchError(f"{ref!r} is neither a hand-over nor an address") from None
        for c in got:
            if c.dst == pc:
                return pc, c.step, c
        if not any(a == pc for _f, _l, _s, a, _sd in self.route.m.intervals()):
            raise SearchError(f"the path never runs {hx(pc)}")
        return pc, 0, None

    def too_early(self, step: int) -> str | None:
        """The later hand-over after which nothing in memory at `step` runs or is read: the
        program was not there yet."""
        assert self.route.m is not None
        rests = [r["step"] for r in self.route.rests if r["step"] > step]
        until = rests[0] if rests else self.route.m.steps
        got = self.route.m.handovers()
        late = [c for c in got if step < c.step <= until]
        if not late:
            return None
        ran, read = rule.survives(self.route.m, step, late[-1])
        if ran >= rule.RUNS_ON or read >= rule.READS_ON:
            return None
        return f"h{got.index(late[-1]) + 1}"

    def moves_on(self, step: int) -> str | None:
        """The hand-over at which the program is in place, when the stage that begins at `step`
        only copies it there."""
        assert self.route.m is not None
        got = self.route.m.handovers()
        c = next((x for x in got if x.step == step), None)
        if c is None:
            return None
        until = next((r["step"] for r in self.route.rests if r["step"] > step), self.route.m.steps)
        end = rule.in_place(self.route.m, c, until)
        return f"h{got.index(end) + 1}" if end is not c else None

    def prove(self, pc: int, step: int) -> dict[str, Any]:
        """The start as a workspace needs it: the machine, the memory left, what was changed,
        and the proof (`proof.ok`)."""
        s = trail.begin(self.route, pc, step)
        left = trail.leftover(s)
        got, drop = proof.prove(self.route, s, left)
        other = [
            trail.opposite(self.route, s, a["rest"], list(a["opposite"]), pc)
            for a in self.answers if a.get("opposite")
            and next(r["step"] for r in self.route.rests if r["id"] == a["rest"]) < s.step
        ] if got["ok"] else []  # fmt: skip
        return {
            "machine": s.at, "pc": pc, "step": s.step, "frame": s.frame, "proof": got,
            "left": left if drop else [], "left_seen": left, "pokes": trail.pokes(s, left),
            "opposite": other,
        }  # fmt: skip


def scripted(ws: Workspace, script: inputs.Script) -> Search:
    """A search whose input is the user's script, with no answers."""
    s = Search.__new__(Search)
    s.ws, s.dir = ws, start_dir(ws)
    s.name, s.data = original(ws)
    s.fmt, s.box, s.program, s.entry = _program(ws, s.name, s.data)
    s.state = {**s._load(), "answers": [], "final": None, "decision": None, "failed": [],
               "idle": None}  # fmt: skip
    s.legs = []
    s.route = Route(s.program, s.fmt, s.entry, s.box, s.dir, script)
    s.route.follow([])
    return s


def original(ws: Workspace) -> tuple[str, bytes]:
    """The file the workspace came from: its input, or the original a load kept."""
    prov = ws.project().get("provenance") or {}
    kept = prov.get("original")
    p = ws.dir / kept["path"] if kept else ws.input_path
    return p.name, p.read_bytes()


def _program(ws: Workspace, name: str, data: bytes) -> tuple[str, Disk | None, bytes, int | None]:
    """(format, disk, program, entry) the path starts from."""
    try:
        fmt = formats.detect(Path(name), data)
    except formats.FormatError as exc:
        raise SearchError(str(exc)) from exc
    if fmt == "p00":
        fmt, data = "prg", p00.read(name, data).prg
    if fmt not in SEARCHED:
        raise SearchError(f"a {fmt} input starts where it starts: nothing to search")
    if fmt == "vsf":
        return "vsf", None, data, None
    box = None
    if fmt in formats.CONTAINERS:
        box = Disk(data)
        proj = ws.project()
        boot = (proj.get("container") or {}).get("boot") or (
            proj.get("provenance") or {}).get("boot")  # fmt: skip
        try:
            data = box.box.boot(boot).program() or b""
        except disk.DiskError as exc:
            raise SearchError(str(exc)) from exc
    entry = None
    if data[:2] != b"\x01\x08":
        pins = ws.directives().get("entries") or []
        from rc64.trace.recorder import basic_sys  # noqa: PLC0415

        entry = parse_hex(pins[0]) if pins else basic_sys(data)
        if entry is None and not autostarts(data):
            entry = data[0] | data[1] << 8
    return "prg", box, data, entry


__all__ = ["PathError", "Search", "SearchError", "original", "scripted", "start_dir"]

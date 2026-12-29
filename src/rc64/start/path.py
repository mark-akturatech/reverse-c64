"""The path of a release from power-on: run, rest, answer, run on.

`Path.follow` plays the answers given so far and stops at the first rest that has none. The
answers are the script: each `press` becomes key events at the frame of its rest, so the same
input and answers give the same run, step for step. The machine at each rest is saved under
`.rc64/start/`, and a longer list of answers goes on from the longest one that matches.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import json
import re
from dataclasses import asdict
from pathlib import Path
from typing import Any

from rc64.analyze.util import hx
from rc64.load import disk, roms
from rc64.render import png
from rc64.start import screen
from rc64.start.scout import Candidate, Scout
from rc64.trace import inputs, recorder

QUIET = 75  # frames with nothing new that make a rest
QUIET_BYTES = 8  # bytes new to the stage a rest may still write in them
TIMER = 600  # frames a stage that polls nothing may take to go on by itself
BUSY = 800  # frames after which a stage that never rests is taken as it is
BUSY_BYTES = 256  # ... unless it still writes this many new bytes in `QUIET` frames
LIMIT = 15_000  # frames of one stage, whatever it does (5 minutes)
HOLD, GAP = 6, 12  # frames a key is held, and until the next
WAIT = 500  # frames a `wait` answer lets pass
MAX_ANSWERS = 12  # rests asked before the search gives up
STICKS = {f"joy{p}:{d}": (p, d) for p in (1, 2) for d in inputs.DIRECTIONS}
FORMAT = 2


class PathError(ValueError):
    """The input cannot be followed."""


def events_of(answer: dict[str, Any], frame: int) -> list[inputs.Event]:
    """The key events of a `press` answer given at `frame`, one input after another."""
    out: list[inputs.Event] = []
    f = frame + 1
    for k in answer.get("keys") or []:
        if k in STICKS:
            port, d = STICKS[k]
            down, up = ((d,), ())
            for at, v in ((f, down), (f + HOLD, up)):
                out.append(inputs.Event(at, **{f"joy{port}": v}))  # type: ignore[arg-type]
        else:
            out.append(inputs.Event(f, keys_down=(k,)))
            out.append(inputs.Event(f + HOLD, keys_up=(k,)))
        f += HOLD + GAP
    return out


class Disk:
    """A disk image: its directory and its bytes."""

    def __init__(self, data: bytes) -> None:
        from rc64.load import formats  # noqa: PLC0415

        self.data = data
        self.box: disk.Container = formats.container(data)


def autostarts(data: bytes) -> bool:
    """A file below BASIC's start that covers the system's vectors or the stack: loading it
    starts it, and no `SYS` says where."""
    lo, hi = data[0] | data[1] << 8, (data[0] | data[1] << 8) + len(data) - 2
    return lo < 0x0334 and hi > 0x0300 or lo < 0x0200 and hi > 0x0101


def open_machine(data: bytes, fmt: str, entry: int | None, box: Disk | None) -> Scout:
    """The machine with the input in memory, about to run its first instruction. A program at
    `$0801` starts as a typed `RUN`, so BASIC lines before its `SYS` run too (a question asked in
    BASIC), and the `SYS` is the path's first hand-over. A file that starts itself by being
    loaded is loaded, by a typed `LOAD"*",8,1`."""
    rom = roms.locate().images
    if not {"basic", "kernal", "chargen"} <= set(rom):
        raise PathError("the path needs the BASIC, KERNAL and character ROM images")
    basic = data[:2] == b"\x01\x08"
    auto = fmt == "prg" and entry is None and not basic
    if fmt == "prg" and entry is None:
        m = _typed(data, rom, auto)
    else:
        try:
            m = recorder.start(Scout, data, fmt, rom, None, entry)
        except recorder.RecordError as exc:
            raise PathError(str(exc)) from exc
    if box is not None:
        m.attach(box.box, box.data)
    elif auto:
        m.attach(None, alone=data)
    m.steps = 0
    return m


def _typed(prg: bytes, rom: dict[str, bytes], load: bool) -> Scout:
    from rc64.trace import boot, timed  # noqa: PLC0415

    line = b'L\xcf"*",8,1\r' if load else b"RUN\r"  # (L shift-O: LOAD, in the buffer's ten)
    try:
        got = boot.typed(b"\x01\x08\x00\x00" if load else prg, rom, line)
    except timed.TimedError as exc:
        raise PathError(str(exc)) from exc
    m = Scout(rom)
    m._take(got)
    if not load:
        m.loaded[0x0801 : 0x0801 + len(prg) - 2] = b"\x01" * (len(prg) - 2)
    return m


class Route:
    """One path: the input, the answers, the rests recorded so far."""

    def __init__(self, data: bytes, fmt: str, entry: int | None = None,
                 box: Disk | None = None, out: Path | None = None,
                 script: inputs.Script | None = None,
                 prior: list[dict[str, Any]] | None = None) -> None:  # fmt: skip
        self.prior = list(prior or [])  # the rests answered before this machine was saved
        self.data, self.fmt, self.entry, self.box, self.out = data, fmt, entry, box, out
        self.keep = True  # save the states and pictures (else only go on from what is saved)
        self.script = script
        self.events: list[inputs.Event] = list(script.events) if script else []
        self.rests: list[dict[str, Any]] = []
        self.answers: list[dict[str, Any]] = []
        self.images: dict[str, bytes] = {}
        self.clears: list[int] = []  # steps of the hand-overs where no key may be left waiting
        self.unused: dict[str, list[str]] = {}  # rest -> inputs its answer did not need
        self.stop: dict[str, Any] | None = None
        self.m: Scout | None = None
        self.start_pc = 0

    # ---- running --------------------------------------------------------------------------------

    def _player(self) -> None:
        assert self.m is not None
        self.m.player = inputs.Player(inputs.Script(self.events))
        self.m.player.at(self.m.frame)

    def follow(self, answers: list[dict[str, Any]]) -> None:
        """Play `answers` from the start (or the longest saved prefix) to the next open rest."""
        self.answers = list(answers)
        if not self._resume():
            self.m = open_machine(self.data, self.fmt, self.entry, self.box)
            self.start_pc = self.m.pc
            self._player()
            if self.prior:
                n = len(self.prior)  # (their steps were another machine's: before this one's)
                self.rests = [{**r, "step": i - n} for i, r in enumerate(self.prior)]
            self.m.clears = set(self.clears)
            if self.fmt == "vsf":
                self.m.answered = True  # (its code was all there: any one-way jump may be the one)
            if self.script is not None and self.events:
                self._run(self.events[0].frame)
                self.m.answer()
                self._run(self.events[-1].frame + 1)
            self._rest()
        while self.stop is None and len(self.rests) <= len(self.answers):
            self._answered(self.answers[len(self.rests) - 1])

    def _answered(self, a: dict[str, Any]) -> None:
        """Play an answer and run to the next rest. An answer is for the stage that asked: when
        another stage took over while it was being given, the path is run again from the screen
        with the input stopped at that hand-over, and with no key of it left in the KERNAL's
        buffer. Else what passed a cheat menu would go on into the program and start its game."""
        assert self.m is not None
        state, events, asked = self.m.state(), list(self.events), self.m.steps
        given = events_of(a, self.m.frame) if a["do"] == "press" else []
        self._apply(a)
        why, polled = self._wait()
        taken = next((c for c in self.m.handovers() if c.step > asked), None)
        if taken is not None and self.stop is None and given:
            f = taken.frame + 1
            left = _pressed([e for e in given if e.frame >= f], a["keys"])
            if left:
                self.unused[self.rests[-1]["id"]] = left
            self.clears.append(taken.step)
            m = open_machine(self.data, self.fmt, self.entry, self.box)
            m.restore(state)
            self.m = m
            mine = [e for e in given if e.frame < f]
            self.events = [*events, *mine, inputs.Event(f, joy1=(), joy2=(), keys=())]
            m.clears = set(self.clears)
            self._player()
            m.answer()
            self._run(f)
            why, polled = self._wait()
        self._record(why, polled)

    def _apply(self, a: dict[str, Any]) -> None:
        m = self.m
        assert m is not None
        m.answer()
        if a["do"] != "press":
            self._run(m.frame + int(a.get("frames") or WAIT))
            return
        new = events_of(a, m.frame)
        kept = len(self.events)
        self.events += new
        self._player()
        known = len(m.cands)
        while self.stop is None and m.frame < new[-1].frame:
            self._run(m.frame + 1)
            if any(c.kind == "written" for c in m.cands[known:]):
                # another stage has taken over: a key still held would be its input, not this one's
                f = m.frame + 1
                self.events = [e for e in self.events[:kept] + new if e.frame < f]
                self.events.append(inputs.Event(f, joy1=(), joy2=(), keys=()))
                self._player()
                self._run(f)
                return

    def _run(self, until: int) -> None:
        assert self.m is not None
        if self.stop is None and until > self.m.frame:
            reason, pc, detail = self.m.go(until)
            if reason != "frames":
                self.stop = {"reason": reason, "pc": hx(pc), "frame": self.m.frame,
                             "detail": detail}  # fmt: skip

    def _rest(self) -> None:
        self._record(*self._wait())

    def _wait(self) -> tuple[str, list[dict[str, Any]]]:
        """Run until the stage rests: why it did, and what it polls."""
        m = self.m
        assert m is not None
        begun = m.frame
        why = "limit"
        polled: list[dict[str, Any]] = []
        while self.stop is None:
            self._run(m.frame + 1)
            here = m.frame - max(begun, m.epoch_frame)
            if here < QUIET:
                continue
            code = sum(list(m.new_code)[-QUIET:])
            new = sum(list(m.new_bytes)[-QUIET:])
            if not code and new <= QUIET_BYTES:
                polled = screen.polls(m, QUIET)
                if polled:
                    why = "input"
                    break
                if here >= TIMER:
                    why = "nothing polled"
                    break
            elif here >= BUSY and new < BUSY_BYTES:
                why = "busy"
                break
            if here >= LIMIT:
                break
        return why if self.stop is None else "stopped", polled or screen.polls(m, QUIET)

    def _record(self, why: str, polled: list[dict[str, Any]]) -> None:
        m = self.m
        assert m is not None
        n = len(self.rests) + 1
        img = png.encode(screen.picture(m))
        name = f"rest-{n}.png"
        doubt = screen.doubt(m)
        shot, by = (img, None) if doubt is None else self._seen(m)
        if shot is not None:
            self.images[name] = shot
        since = m.since
        shown = screen.text(m)
        read = screen.texts_read(m, since)
        row = {
            "id": f"s{n}", "frame": m.frame, "step": m.steps, "why": why,
            "mode": screen.modes(m),
            **({"doubt": doubt, "picture_by": by} if doubt else {}),
            "picture": name, "picture_sha256": hashlib.sha256(img).hexdigest(),
            "text": shown, "texts_read": read, "polls": polled, "wants": screen.wanted(m, polled),
            "words": screen.words([" ".join(shown), *(t["text"] for t in read)]),
            "handler": hx(m.handler()), "sp": f"${m.sp:02X}", "files": list(m.drive.files),
            "unchanged": bool(self.rests) and self.rests[-1]["picture_sha256"]
            == hashlib.sha256(img).hexdigest(),
        }  # fmt: skip
        self.rests.append(row)
        self._save(n)

    def _seen(self, m: Scout) -> tuple[bytes | None, str | None]:
        """The screen as VICE shows it, from the machine as it stands: (picture, by whom)."""
        from rc64.start import proof, vice  # noqa: PLC0415

        got, _why = vice.pictures(proof.snapshot(m, [], False, {}), [10])
        return (got[0], "VICE") if got else (None, None)

    # ---- saved states ---------------------------------------------------------------------------

    def _key(self, n: int) -> str:
        """What the machine at rest `n` depends on."""
        from rc64.analyze.cache import source_hash  # noqa: PLC0415

        given = self.answers[: n - 1]
        blob = json.dumps(
            [FORMAT, source_hash(), hashlib.sha256(self.data).hexdigest(), self.fmt, self.entry,
             self.script.to_json() if self.script else None, len(self.prior),
             [[a["do"], a.get("keys"), a.get("frames")] for a in given],
             [hashlib.sha256(e.data or b"").hexdigest() for e in self.box.box.entries]
             if self.box else None],
            sort_keys=True,
        )  # fmt: skip
        return hashlib.sha256(blob.encode()).hexdigest()

    def _state(self, n: int) -> Path:
        """A stretch that goes on from a machine VICE saved has its own files: the stretch before
        it reached a rest of the same number."""
        assert self.out is not None
        leg = f"{len(self.prior)}-" if self.fmt == "vsf" else ""
        return self.out / f"state-{leg}{n}.json.gz"

    def _pictures(self) -> None:
        assert self.out is not None
        if not self.keep:
            return
        for name, img in self.images.items():
            (self.out / name).write_bytes(img)

    def _save(self, n: int) -> None:
        if self.out is None or self.m is None or not self.keep:
            return
        self.out.mkdir(parents=True, exist_ok=True)
        body = {
            "key": self._key(n), "rests": self.rests, "stop": self.stop,
            "events": [e.to_json() for e in self.events], "start": self.start_pc,
            "machine": self.m.state(), "clears": self.clears, "unused": self.unused,
            "images": {k: base64.b64encode(v).decode() for k, v in self.images.items()},
        }  # fmt: skip
        self._state(n).write_bytes(gzip.compress(json.dumps(body).encode(), 1, mtime=0))
        self._pictures()

    def _resume(self) -> bool:
        if self.out is None:
            return False
        for n in range(len(self.answers) + 1, 0, -1):
            try:
                got = json.loads(gzip.decompress(self._state(n).read_bytes()))
            except (OSError, ValueError, EOFError):
                continue
            if got["key"] != self._key(n):
                continue
            self.rests, self.stop, self.start_pc = got["rests"], got["stop"], got["start"]
            self.images = {k: base64.b64decode(v) for k, v in got["images"].items()}
            self._pictures()  # (another path may have written its own under these names)
            self.events = list(inputs.from_json({"events": got["events"]}).events)
            self.m = open_machine(self.data, self.fmt, self.entry, self.box)
            self.m.restore(got["machine"])
            self.clears, self.unused = got["clears"], got["unused"]
            self.m.clears = set(self.clears)
            self._player()
            return True
        return False

    def fork(self, state: dict[str, Any], events: list[inputs.Event]) -> Scout:
        """A second machine at a saved state, with other input from there on."""
        m = open_machine(self.data, self.fmt, self.entry, self.box)
        m.restore(state)
        m.player = inputs.Player(inputs.Script(events))
        m.player.at(m.frame)
        return m

    # ---- the result -----------------------------------------------------------------------------

    def handovers(self) -> list[dict[str, Any]]:
        assert self.m is not None
        return rows(self.m, self.rests)

    def to_json(self) -> dict[str, Any]:
        assert self.m is not None
        return {
            "format": FORMAT, "input_sha256": hashlib.sha256(self.data).hexdigest(),
            "entry": hx(self.start_pc), "frames": self.m.frame, "steps": self.m.steps,
            "handovers": self.handovers(), "rests": self.rests, "answers": self.answers,
            "unused": self.unused, "stop": self.stop, "files": list(self.m.drive.files),
            "script": inputs.Script(self.events, "program-start").to_json(),
        }  # fmt: skip


def _pressed(late: list[inputs.Event], keys: list[str]) -> list[str]:
    """The inputs of an answer whose press comes in the events `late`."""
    n = sum(1 for e in late if e.keys_down or e.joy1 or e.joy2)
    return list(keys[len(keys) - n :]) if n else []


def rows(m: Scout, rests: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The hand-overs as the path keeps them, each with the rest that came before it and the
    code of the stage it starts."""
    got = m.handovers()
    ivs = m.intervals()
    out = []
    for i, c in enumerate(got):
        end = got[i + 1].step if i + 1 < len(got) else m.steps + 1
        ran = [(a, sd) for f, _l, _s, a, sd in ivs if c.step < f <= end]
        before = [r["id"] for r in rests if r["step"] <= c.step]
        out.append(row(c, i + 1, before[-1] if before else None, ran))
    return out


def row(c: Candidate, n: int, after: str | None, ran: list[tuple[int, int]]) -> dict[str, Any]:
    d = asdict(c)
    addrs = sorted(a for a, _sd in ran)
    return {
        "id": f"h{n}", "step": c.step, "frame": c.frame, "from": hx(c.src), "to": hx(c.dst),
        "how": c.how, "kind": c.kind, "from_rom": c.rom, "run": [hx(c.run[0]), hx(c.run[1])],
        "written": c.fresh, "sp": f"${c.sp:02X}", "handler": hx(c.irq), "code": d["code"],
        "after_rest": after, "files_before": c.files,
        "ran": {"instructions": len(addrs), "spans": spans(addrs)},
    }  # fmt: skip


def spans(addrs: list[int], gap: int = 64) -> list[list[str]]:
    """Sorted addresses as spans, gaps of at most `gap` joined (end exclusive)."""
    out: list[list[int]] = []
    for a in addrs:
        if out and a - out[-1][1] <= gap:
            out[-1][1] = a + 1
        else:
            out.append([a, a + 1])
    return [[hx(s), hx(e)] for s, e in out]


def check_answers(raw: Any) -> list[str]:
    """What is wrong with one answer's input (empty: nothing)."""
    bad = [k for k in raw if not isinstance(k, str) or (k not in inputs.KEYS and k not in STICKS)]
    return [f"unknown input {k!r} (keys: {', '.join(sorted(inputs.KEYS))}; "
            f"sticks: {', '.join(sorted(STICKS))})" for k in bad]  # fmt: skip


def safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name)

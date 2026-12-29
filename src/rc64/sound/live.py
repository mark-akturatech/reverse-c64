"""The exported songs against the program running on its own.

The proof compares a song with a recipe; this checks the recipe. The program runs from its input
with an input script, no harness, on rc64's machine or on VICE, and every SID store is kept with
its place in the run. A track's frames are the stores between two entries of its play routine (the
first call of the reference's `play`), as in the proof. `align` looks for the place in the run
where the track's voices are written alike for the most frames in a row from the song's first
sounding frame on. A song the run plays to its end is `heard`; one the run cuts short (another
sound takes the voice, the scene ends) matches in part; one the script never reaches is not heard.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

from rc64.analyze.state.banking import layer
from rc64.sound import vice
from rc64.sound.machine import GATES, Run, per_frame
from rc64.trace import inputs, unpack
from rc64.trace.recorder import Recorder, _Stop, start
from rc64.trace.vice import capture, history
from rc64.trace.vice.monitor import MonitorError

Store = tuple[int, int, int | None]  # the run's frame, register, value
Group = list[tuple[int, int | None]]
ASK = 250  # frames between two looks at whether every wanted song was heard
SHOWN = 12  # stores of a differing frame written out in the docs
MIN_FRAMES = 3  # frames alike in a row, sounding ones among them, before a place is named


class Stream:
    """The SID stores of a run, and where in them each watched address was entered."""

    def __init__(self, marks: set[int]) -> None:
        self.watched = marks
        self.stores: list[Store] = []
        self.entries: dict[int, list[tuple[int, int]]] = defaultdict(list)  # (place, frame)
        self.enough: Callable[[], bool] | None = None  # asked every `ASK` frames: end the run?
        self.asked = 0
        self.ended: int | None = None  # the frame `enough` ended the run at

    def enter(self, pc: int, frame: int) -> None:
        if pc in self.watched:
            self.entries[pc].append((len(self.stores), frame))

    def done(self, frame: int) -> bool:
        if self.enough is None or frame < self.asked + ASK:
            return False
        self.asked = frame
        if self.enough():
            self.ended = frame
        return self.ended is not None

    def groups(self, mark: int) -> list[tuple[int, Group]]:
        """(frame, stores) between each entry of `mark` and the next."""
        at = self.entries.get(mark) or []
        if not at:
            return []
        ends = [p for p, _f in at[1:]] + [len(self.stores)]
        return [(f, [(r, v) for _f, r, v in self.stores[p:e]])
                for (p, f), e in zip(at, ends, strict=True)]  # fmt: skip


class LiveMachine(Recorder):
    stream: Stream

    def note_exec(self, pc: int, n: int, state: tuple[int | None, ...]) -> None:
        self.stream.enter(pc, self.frame)
        if self.stream.done(self.frame):
            raise _Stop("heard", pc, "")
        super().note_exec(pc, n, state)

    def note_write(self, a: int, value: int | None) -> None:
        super().note_write(a, value)
        if 0xD400 <= a < 0xD800 and layer(self.port, a, "write") == "io":
            self.stream.stores.append((self.frame, a & 0x1F, value))


class LiveFold(history.ViceFold):
    stream: Stream

    def note_exec(self, pc: int, n: int, state: tuple[int | None, ...]) -> None:
        self.stream.enter(pc, self.frame)
        if self.stream.done(self.frame):
            self.done = True
        super().note_exec(pc, n, state)

    def note_write(self, a: int, value: int | None) -> None:
        super().note_write(a, value)
        if 0xD400 <= a < 0xD800 and self.io_visible():
            self.stream.stores.append((self.frame, a & 0x1F, value))


def on_machine(data: bytes, fmt: str, rom: dict[str, bytes], frames: int, sc: inputs.Script,
               stream: Stream, entry: int | None = None) -> str:  # fmt: skip
    """Run the program with its SID stores into `stream`; why it ended early, or empty."""
    m = start(LiveMachine, data, fmt, rom, sc, entry)
    m.stream = stream
    reason, pc, detail = m.run_frames(frames)
    if reason in ("frames", "heard"):
        return ""
    return f"{reason} at ${pc:04X} {detail}".strip()


def on_vice(path: Path, fmt: str, frames: int, sc: inputs.Script, stream: Stream,
            entry: int | None = None) -> str:  # fmt: skip
    """The same run on VICE (the hidden display). A PRG is written into RAM and started at its
    entry, as rc64's machine does: one that reaches past $D000 cannot be loaded by the KERNAL (it
    would write the chips)."""
    port = capture.free_port()
    argv = capture.command_line(capture.find(), port)
    try:
        with capture.Session(argv, port, hidden=True) as mon:
            data = path.read_bytes()
            if fmt == "prg":
                load = data[0] | data[1] << 8
                pc = entry or (unpack.sys_address(data) if load == 0x0801 else load)
                vice.place(mon, [(load, data[2:])], pc)
            else:
                capture.start(mon, fmt, path.resolve(), data, entry)
            cap = capture.Capture(mon, sc, frames)
            fold = LiveFold(cap.memory(), sc, frames)
            fold.stream, fold.clock0 = stream, cap.fold.clock0
            cap.fold = fold
            reason, pc = cap.run_frames(frames)
    except (MonitorError, history.HistoryError, vice.ViceError, unpack.UnpackError) as exc:
        raise capture.CaptureError(str(exc)) from exc
    return "" if reason == "frames" else f"{reason} at ${pc:04X}"


def until(stream: Stream, songs: list[tuple[Run, int, int, int | None]]) -> Callable[[], bool]:
    """Whether every song of `songs` (its run, frames, play address and loop) was heard whole."""
    left = list(songs)

    def enough() -> bool:
        left[:] = [(run, n, at, loop) for run, n, at, loop in left
                   if not align(run, n, stream.groups(at), loop)["heard"]]  # fmt: skip
        return not left

    return enough


def align(song: Run, frames: int, groups: list[tuple[int, Group]],
          passes: int | None = None) -> dict[str, Any]:  # fmt: skip
    """Where the run plays `song`'s voices (those whose gate it opens: a player may write the
    others' silence too, where the program plays another sound) alike for the most frames in a
    row. It is heard whole
    when they are alike up to its last store, or for a loop (`passes`: the frames of one) twice
    round. The play routine's last call before a pause is followed by whatever the program does
    next, so there the song's stores need only come first."""
    want = per_frame(song.writes, frames)[1:]
    voices = {r // 7 for g in want for r, v in g if r in GATES and v is not None and v & 1}

    def mine(g: Group) -> Group:
        return [(r, v) for r, v in g if r < 0x15 and r // 7 in voices]

    exp = [mine(g) for g in want]
    first = next((i for i, g in enumerate(exp) if g), None)
    out: dict[str, Any] = {"frames": frames, "entries": len(groups), "matched": 0,
                           "at_frame": None, "heard": False}  # fmt: skip
    if first is None:
        return out
    exp = exp[first:]
    got = [mine(g) for _f, g in groups]
    paused = [i + 1 == len(groups) or groups[i + 1][0] > f + 1
              for i, (f, _g) in enumerate(groups)]  # fmt: skip
    out["frames"] = len(exp)
    need = max(i for i, g in enumerate(exp) if g) + 1
    if passes:
        need = min(need, 2 * passes)

    def same(i: int, n: int) -> bool:
        return got[i] == exp[n] or paused[i] and got[i][: len(exp[n])] == exp[n]

    for i, g in enumerate(got):
        if not g or not same(i, 0):
            continue
        n = 1
        while n < len(exp) and i + n < len(got) and same(i + n, n):
            n += 1
        if n > out["matched"] and (n >= MIN_FRAMES or n == len(exp)):
            out.update(matched=n, at_frame=groups[i][0])
            if n < len(exp) and i + n < len(got):
                out["then"] = {"song": _text(exp[n]), "program": _text(got[i + n])}
            else:
                out.pop("then", None)
    out["heard"] = out["matched"] >= need
    return out


def _text(g: Group) -> str:
    out = " ".join(f"{r:02X}={'??' if v is None else f'{v:02X}'}" for r, v in g[:SHOWN])
    more = f" and {len(g) - SHOWN} more stores" if len(g) > SHOWN else ""
    return out + more or "(none)"


def script(name: str, profile: dict[str, Any] | None) -> tuple[inputs.Script, int]:
    """(the script, the frames it asks for): a script file, `idle`, or `profile:<script>` (the
    events a profile run used, such as `profile:keys`)."""
    if name.startswith("profile:"):
        for r in (profile or {}).get("runs") or []:
            if r["script"] == name.split(":", 1)[1]:
                return inputs.from_json(r["events"]), int(r["ran"])
        raise inputs.ScriptError(f"the profile holds no run {name!r}")
    if name == "idle":
        return inputs.idle_script(), 0
    return inputs.load(Path(name)), 0

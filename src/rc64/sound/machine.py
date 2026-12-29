"""Sound runs on rc64's timed machine, and the comparison of two runs.

`run` plays a `Tune` (`tune.py`) on `SoundMachine`, a `TuneRecorder` that keeps every SID store,
and gives a `Run`: the stores as (frame, register, value), frame 0 being everything before the
first play and frame n the n-th play. `compare` sets two runs side by side: the SID state after
frame 0, then frame by frame the ordered stores.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.state.banking import layer
from rc64.sound.tune import SoundError, Tune, harness_of, steps_code
from rc64.trace.recorder import RecordError
from rc64.trace.tune import TuneRecorder

SID_BASE, SID_END = 0xD400, 0xD800
REGISTERS = 0x19  # $D400-$D418: the registers a store sets (the rest are read-only)
GATES = (0x04, 0x0B, 0x12)  # the voices' control registers
DUMMY = 0xC000  # where the post-boot load puts one byte (taken away again)
Write = tuple[int, int, int | None]  # frame, register, value (None: not known)


@dataclass
class Run:
    writes: list[Write] = field(default_factory=list)
    stop: str = ""  # why the run ended early, '' when it ran every frame
    frames: int = 0  # play frames run


class SoundMachine(TuneRecorder):
    """The timed machine keeping every SID store of a run."""

    def __init__(self, rom: dict[str, bytes]) -> None:
        super().__init__(rom)
        self.sid_writes: list[Write] = []
        self.play_frame = 0

    def note_write(self, a: int, value: int | None) -> None:
        super().note_write(a, value)
        if SID_BASE <= a < SID_END and layer(self.port, a, "write") == "io":
            self.sid_writes.append((self.play_frame, a & 0x1F, value))

    def place(self, tune: Tune) -> tuple[int, int, int]:
        """Load the tune and its stubs into the post-boot machine; the addresses of the init
        stub, the play stub and the return into the harness."""
        self.load_prg(bytes([DUMMY & 0xFF, DUMMY >> 8, 0x60]), DUMMY)
        self.loaded[DUMMY], self.ram[DUMMY] = 0, 0
        init = harness_of(tune)
        first = steps_code(tune.init, init) + b"\x60"
        play = init + len(first)
        code = first + steps_code(tune.play, play) + b"\x60"
        for a, b in [*tune.segments, (init, code)]:
            self.ram[a : a + len(b)] = b
            self.loaded[a : a + len(b)] = b"\x01" * len(b)
        home = init + len(code)
        self.loaded[home] = 0
        if tune.port is not None:
            self.ram[0], self.ram[1] = 0x2F, tune.port
            self.port = (tune.port & 0x2F | ~0x2F) & 0xFF
        self._view()
        self.flags["i"] = 1
        return init, play, home


def run(tune: Tune, rom: dict[str, bytes]) -> Run:
    """Play `tune` on rc64's timed machine."""
    m = SoundMachine(rom)
    try:
        init, play, home = m.place(tune)
    except (RecordError, SoundError) as exc:
        return Run(stop=str(exc))
    for f in range(tune.frames + 1):
        m.play_frame = f
        m.frame += 1 if f else 0
        why = m._call(play if f else init, 0, home)
        if why:
            return Run(m.sid_writes, f"frame {f}: {why}" if f else f"init: {why}", max(0, f - 1))
    return Run(m.sid_writes, "", tune.frames)


# ---- the comparison --------------------------------------------------------------------------


def state_after(writes: list[Write], frame: int) -> list[int | None]:
    """The value of every SID register after `frame` (None: never written)."""
    regs: list[int | None] = [None] * 0x20
    for f, r, v in writes:
        if f > frame:
            break
        regs[r] = v
    return regs[:REGISTERS]


def per_frame(writes: list[Write], frames: int) -> list[list[tuple[int, int | None]]]:
    out: list[list[tuple[int, int | None]]] = [[] for _ in range(frames + 1)]
    for f, r, v in writes:
        if f <= frames:
            out[f].append((r, v))
    return out


def _fmt(ws: list[tuple[int, int | None]]) -> str:
    return " ".join(f"{r:02X}={'??' if v is None else f'{v:02X}'}" for r, v in ws) or "(none)"


def compare(exp: Run, ref: Run, frames: int) -> dict[str, Any]:
    """Export against reference: the init state, then every frame's ordered stores."""
    a, b = per_frame(exp.writes, frames), per_frame(ref.writes, frames)
    init_same = state_after(exp.writes, 0) == state_after(ref.writes, 0)
    ran = min(exp.frames, ref.frames, frames)
    diffs: list[dict[str, Any]] = []
    regs: dict[str, int] = {}
    matched = 0
    for f in range(1, ran + 1):
        if a[f] == b[f]:
            matched += 1
            continue
        if len(diffs) < 8:
            diffs.append({"frame": f, "export": _fmt(a[f]), "reference": _fmt(b[f])})
        for r in {r for r, _ in a[f]} ^ {r for r, _ in b[f]} | {
            r for (r, v), (r2, v2) in zip(a[f], b[f], strict=False) if (r, v) != (r2, v2)
        }:
            regs[f"$D4{r:02X}"] = regs.get(f"$D4{r:02X}", 0) + 1
    for r, (v, w) in enumerate(zip(state_after(exp.writes, 0), state_after(ref.writes, 0),
                                   strict=True)):  # fmt: skip
        if v != w:
            regs[f"$D4{r:02X}"] = regs.get(f"$D4{r:02X}", 0) + 1
    if not init_same:
        diffs.insert(0, {"frame": 0, "export": _fmt(a[0]), "reference": _fmt(b[0])})
    silent = not any(r in GATES and v is not None and v & 1 for g in a for r, v in g)
    return {
        "frames": frames, "ran": ran, "matched": matched, "init_same": init_same,
        "match": init_same and matched == frames and not exp.stop and not ref.stop,
        "differences": diffs, "registers": dict(sorted(regs.items())),
        "export_stop": exp.stop, "reference_stop": ref.stop,
        "export_writes": len(exp.writes), "reference_writes": len(ref.writes), "silent": silent,
    }  # fmt: skip

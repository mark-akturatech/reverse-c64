"""Sound runs on VICE: the proof's second machine.

One hidden session (`capture.Session`, on `display.Display`'s virtual screen: the one way an
unattended run starts VICE) plays every run. Per run: a power cycle, a stop at the screen editor's
wait at `READY.`, the tune's segments written through the monitor's memory-set command into the
`ram` bank (so `$D000-$DFFF` and the ROM areas take the image's bytes, not the chips), the
driver written at the harness address and the PC set to it. (The last run's image may hold a
cartridge signature, which would start that program instead of BASIC: it is cleared
first.) The driver:

    SEI; CIA 1 and 2 interrupts off, VIC interrupts off and acknowledged
    [$00 = $2F, $01 = port]                     (when the tune names a port)
    the init steps                              (`tune.steps_code`)
    loop: BIT $D011 / BPL loop                  (wait for raster line 256 ...)
          BIT $D011 / BMI *-3                   (... and for the next frame's top)
          the play steps                        (the frame mark is their first byte)
          JMP loop

Without `wait` the loop is only the play steps and the jump. The two waits are nine tenths of what
the processor does in a frame, and every instruction is read back; the play steps give the same
stores whenever they are called, unless the player looks at the raster line or a timer. So a tune
is compared without the waits first, and only one that differs is played again with them.

The emulator advances in counted steps and its CPU history is folded by `SidFold`, the
recorder's `ViceFold` keeping every store into `$D400-$D7FF` while I/O is visible (register =
address & `$1F`, value from the registers the history gives) and counting frames at the mark.
"""

from __future__ import annotations

from collections.abc import Callable

from rc64.sound.machine import Run, Write
from rc64.sound.tune import Tune, harness_of, steps_code
from rc64.trace.vice import capture, history
from rc64.trace.vice.monitor import JAM, STOPPED, Monitor, MonitorError, MonitorTimeout

STALL_FRAMES = 200  # frames of the clock with no new play call before a run is given up
IDLE = 20  # steps in a row in which no instruction ran: an interrupt that never lets go
SIGNATURE = 0x8004  # `CBM80` here makes the KERNAL start the program at ($8000) at a reset


class ViceError(RuntimeError):
    pass


def driver(tune: Tune, at: int, wait: bool = True) -> tuple[bytes, int]:
    """The driver's bytes at `at` and the address of its frame mark."""
    code = bytes.fromhex("78a97f8d0ddc8d0ddda9008d1ad0ad0ddcad0ddda9ff8d19d0")
    if tune.port is not None:
        code += bytes([0xA9, 0x2F, 0x85, 0x00, 0xA9, tune.port, 0x85, 0x01])
    code += steps_code(tune.init, at + len(code))
    loop = at + len(code)
    if wait:
        code += bytes.fromhex("2c11d010fb2c11d030fb")
    mark = at + len(code)
    code += steps_code(tune.play, mark)
    code += bytes([0x4C, loop & 0xFF, loop >> 8])
    return code, mark


class SidFold(history.ViceFold):
    def __init__(self, memory: bytes, mark: int, frames: int, cycles: int) -> None:
        super().__init__(memory, None, None, cycles)
        self.mark, self.frames = mark, frames
        self.play_frame = 0
        self.sid: list[Write] = []
        self.mark_clock = 0  # the clock of the last frame mark

    def note_exec(self, pc: int, n: int, state: tuple[int | None, ...]) -> None:
        if pc == self.mark:
            if self.play_frame >= self.frames:
                self.done = True
            self.play_frame += 1
            self.mark_clock = self.clock
        super().note_exec(pc, n, state)

    def note_write(self, a: int, value: int | None) -> None:
        super().note_write(a, value)
        if 0xD400 <= a < 0xD800 and self.io_visible() and not self.done:
            self.sid.append((self.play_frame, a & 0x1F, value))


def place(mon: Monitor, segments: list[tuple[int, bytes]], pc: int) -> None:
    """Power on to `READY.`, write `segments` into RAM and set the PC to `pc`."""
    bank = mon.banks_available().get("ram")
    if bank is None:
        raise ViceError("the monitor names no memory bank `ram`")
    mon.memory_set(SIGNATURE, bytes(5), bank)
    mon.checkpoint_exec(capture.READY_WAIT)
    mon.reset(power_cycle=True)
    capture._stop_at(mon, capture.READY_WAIT, "the READY. prompt")
    names, regs = mon.registers_available(), mon.registers()
    if regs.get(names.get("01", -1), 0x37) & 7 != 7 or regs.get(names["FL"], 0) & 8:
        state = ", ".join(f"{n}={regs.get(i, 0):02X}" for n, i in sorted(names.items()))
        raise ViceError(f"the emulator stopped in a program, not at BASIC's READY. ({state})")
    for a, b in segments:
        for i in range(0, len(b), 0x8000):
            mon.memory_set(a + i, b[i : i + 0x8000], bank)
    mon.registers_set({names["PC"]: pc})


def prepare(mon: Monitor, tune: Tune, wait: bool = True) -> int:
    """Place the tune and its driver, ready to run; the frame mark."""
    at = harness_of(tune)
    code, mark = driver(tune, at, wait)
    place(mon, [*tune.segments, (at, code)], at)
    return mark


def record(mon: Monitor, tune: Tune, mark: int, cycles: int = capture.CYCLES) -> Run:
    """Run the prepared tune until its frames are played; the SID stores per frame."""
    cap = capture.Capture(mon, None, None, cycles)
    fold = SidFold(cap.memory(), mark, tune.frames, cycles)
    fold.clock0 = cap.fold.clock0
    cap.fold = fold
    out = Run()
    idle = 0
    while not fold.done:
        mon.advance(cap.step)
        try:
            ev = mon.wait_event((STOPPED, JAM), 60.0)
        except MonitorTimeout as exc:
            raise ViceError(f"the emulator did not finish a step of {cap.step}") from exc
        jam = ev if ev.type == JAM else next((e for e in mon.events if e.type == JAM), None)
        mon.events.clear()
        new = cap.poll(cap.step)
        idle = 0 if new else idle + 1
        cap.feed(new)
        if jam is not None:
            out.stop = f"the CPU jammed at ${jam.pc:04X}"
            break
        if idle >= IDLE:
            out.stop = f"the emulator runs nothing more at ${fold.last_pc:04X}"
            break
        if not fold.mark_clock:
            fold.mark_clock = fold.clock
        if fold.clock - fold.mark_clock > STALL_FRAMES * cycles:
            out.stop = f"no play call for {STALL_FRAMES} frames (at frame {fold.play_frame})"
            break
    out.writes = fold.sid
    out.frames = min(fold.play_frame, tune.frames) if not out.stop else max(0, fold.play_frame - 1)
    return out


def run_all(tunes: list[Tune], note: Callable[[str], None] | None = None,
            wait: bool = True) -> list[Run]:  # fmt: skip
    """Every tune on one hidden VICE session, in order (`wait`: one play call a frame)."""
    exe = capture.find()
    port = capture.free_port()
    argv = capture.command_line(exe, port)
    out: list[Run] = []
    try:
        with capture.Session(argv, port, hidden=True) as mon:
            for t in tunes:
                mark = prepare(mon, t, wait)
                out.append(record(mon, t, mark))
                if note is not None:
                    r = out[-1]
                    note(f"{t.name}: {r.frames} frames, {len(r.writes)} SID stores {r.stop}")
    except (MonitorError, capture.CaptureError, history.HistoryError) as exc:
        raise ViceError(str(exc)) from exc
    return out

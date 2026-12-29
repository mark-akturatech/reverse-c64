"""The boot run (load-to-run design L4, L5): a disk image booted in VICE with a real drive, on
the probe's virtual display (`display.Display`, the one place an agent may start VICE), until
its loading has settled; the machine then is the snapshot `rc64 load` analyses.

**The machine.** VICE is started as the recorder starts it (`capture.command_line`: warp, no
sound, the binary monitor). Before the autostart the monitor sets drive 8 to a 1541 with true
drive emulation and no virtual device traps, the autostart's own true-drive handling off (so
the boot file itself loads through the real drive) and the disk attached read-only
(`RESOURCES`, each read back: a name the installed VICE lacks refuses the run by name). The
disk is a temporary copy; the original is never handed to VICE. The monitor's autostart types
`LOAD"*",8,1` only; a `RUN` is typed by the RUN rule below.

**Checks** (L5). The emulator advances in counted steps (as the recorder does) and every `every`
frames (default 5) gives: drive 8's VIA 2 port B (`$1C00` in the drive's memory space: bit 2
the motor, bit 3 the LED), the C64's 64 KB of RAM (the monitor's `ram` bank, never the CPU's
view with CIA 1 in it), and the last `SAMPLE` CPU history items (the
instructions that ran most recently). Bytes written are the RAM difference between checks. A
check is quiet when the motor is off, no sampled instruction lies on a byte written since the
window began, and the sample shows a settled program (`unsettled`: no code in zero page or the
stack page, no `BRK`); a busy check starts the window again. The LED is evidence
only: the 1541 keeps it lit while a channel is open, with no disk activity. A window of
`settle` frames (default 100, 2 s PAL) is a settle: the machine is dumped there and kept only if
the motor stays off for `confirm` frames more (default 500, 10 s); a drive that starts again
drops it and the wait goes on. The sample can miss code that ran briefly between checks: that
only moves a settle by a window, and the confirmation catches a load that resumes.

**The RUN rule**. A quiet check at `READY.` in direct mode with no key queued, with a BASIC
program in memory (a line chain from TXTTAB ending within VARTAB) that the run has not yet
started, types `RUN` and starts the window again: the KERNAL's LOAD ends at `READY.`, and RUN is
what a person types next. The same program bytes are never run twice, and at most `MAX_RUNS`
RUNs are typed; each is in the result (`runs`).

**Input**. `answers`, when given, holds input scripts, frames
counted from 0: at each
settle that has one it is played through `send.Sender` and the wait starts again, so a disk's
intro or menu is passed. `Result.loaded` is the machine at the first check after which the
program no longer used the serial bus (`serial`): what the last load brought in is in memory,
and the program it started has hardly run.

**Limits.** `max_frames` emulated frames (default 60,000: 20 minutes PAL) and `wall` seconds of
wall clock (default 600) end the run with no snapshot, as do a JAM and an emulator that exits;
the result then carries the last check's evidence.
"""

from __future__ import annotations

import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rc64.render import png
from rc64.trace import inputs
from rc64.trace.vice import capture, display, history
from rc64.trace.vice.monitor import (
    DRIVE8,
    HISTORY_REGS,
    JAM,
    STOPPED,
    Item,
    Monitor,
    MonitorClosed,
    MonitorError,
    MonitorTimeout,
)
from rc64.trace.vice.send import Sender

# resource -> value; the names are VICE 3.10's, as its binary spells them (`Drive%dType`,
# `TrapDevice%d`, `AttachDevice%dd%dReadonly`; 3.5's `VirtualDevice8` and `AttachDevice8Readonly`
# are refused by 3.10): `rc64 load --check` reads them back
RESOURCES: tuple[tuple[str, int], ...] = (
    ("Drive8Type", 1541),
    ("Drive8TrueEmulation", 1),
    ("TrapDevice8", 0),
    ("AutostartHandleTrueDriveEmulation", 0),
    ("AttachDevice8d0Readonly", 1),
)
VIA2_PB = 0x1C00  # drive 8: VIA 2 port B
MOTOR, LED = 0x04, 0x08
SAMPLE = 4096  # history items read at a check
STEP_MAX = 0xFFFF
MAX_CYCLES = 7
MAX_RUNS = 3  # RUNs the boot run types in one run
MAX_LINES = 10_000  # BASIC lines walked before a chain is taken for no program
RUN_KEYS = b"RUN\r"
SERIAL = b"\x00\xdd"  # the operand of an access to CIA 2's port A, the serial bus
SERIAL_MIN = 8  # ... in one sample that are a transfer (a VIC bank switch is one or two)
BORDER = 32  # pixels of border kept round the inner screen in the settle picture


class BootError(RuntimeError):
    """The boot run could not start (a tool or a resource missing); nothing ran."""


@dataclass
class Settings:
    settle: int = 100  # quiet frames that make a settle
    every: int = 5  # frames between checks
    confirm: int = 500  # idle frames after a settle before it is kept
    max_frames: int = 60_000  # emulated frames (20 minutes PAL)
    wall: float = 600.0  # wall-clock seconds

    def to_json(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class Result:
    kept: bool
    reason: str  # settled, time_limit, jam, exited
    frames: int = 0
    settle_frame: int | None = None
    snapshot: bytes | None = None
    picture: bytes | None = None
    checks: int = 0
    dropped: list[int] = field(default_factory=list)  # settles a resumed drive dropped
    runs: list[dict[str, Any]] = field(default_factory=list)  # each RUN typed: frame, why
    evidence: dict[str, Any] = field(default_factory=dict)  # at the settle, else the last check
    seconds: float = 0.0
    detail: str = ""
    loaded: bytes | None = None  # the machine when the serial bus fell silent for good
    loaded_frame: int | None = None
    answered: list[int] = field(default_factory=list)  # the frames of the answers played

    def to_json(self) -> dict[str, Any]:
        return {
            "kept": self.kept,
            "reason": self.reason,
            "frames": self.frames,
            "settle_frame": self.settle_frame,
            "checks": self.checks,
            "dropped": self.dropped,
            "runs": self.runs,
            "evidence": self.evidence,
            "seconds": round(self.seconds, 1),
            **({"detail": self.detail} if self.detail else {}),
        }


def prepare(mon: Monitor) -> None:
    """Set the drive resources and read each back; refuse by name when one is missing."""
    gone = []
    for name, value in RESOURCES:
        try:
            mon.resource_set(name, value)
            got = mon.resource_get(name)
        except MonitorError:
            gone.append(name)
            continue
        if got != value:
            gone.append(f"{name} (set {value}, reads {got})")
    if gone:
        raise BootError(f"the installed VICE does not take the resources {', '.join(gone)}")


def missing_resources(mon: Monitor) -> list[str]:
    """The drive resources the emulator behind `mon` does not know (`rc64 load --check`)."""
    out = []
    for name, _value in RESOURCES:
        try:
            mon.resource_get(name)
        except MonitorError:
            out.append(name)
    return out


def _ram(mon: Monitor, bank: int) -> bytes:
    """The 64 KB of RAM, read through the monitor's `ram` bank: never through the CPU's view,
    whose I/O page holds CIA 1 (VICE 3.10 disturbed the machine when a read
    covered CIA 1's sixteen registers, side effects off or not; a running LOAD ended with ST
    `$40` and a warm start)."""
    return mon.memory_get(0x0000, 0x7FFF, bank) + mon.memory_get(0x8000, 0xFFFF, bank)


def basic_program(ram: bytes) -> tuple[int, int] | None:
    """The BASIC program in memory as (start, end): a chain of line links from TXTTAB (`$2B`)
    that climbs to a `$0000` link ending at or before VARTAB (`$2D`), one line at least."""
    start, vartab = ram[0x2B] | ram[0x2C] << 8, ram[0x2D] | ram[0x2E] << 8
    at, lines = start, 0
    while lines <= MAX_LINES:
        if at + 1 >= vartab:
            return None
        link = ram[at] | ram[at + 1] << 8
        if link == 0:
            return (start, at + 2) if lines else None
        if link <= at + 4 or link >= vartab:
            return None
        at, lines = link, lines + 1
    return None


def at_ready(ram: bytes, items: list[Item]) -> bool:
    """BASIC waits at `READY.` for a line: the screen editor's key wait ran in the sample, in
    direct mode (CURLIN's high byte `$3A` is `$FF`), with no key queued (`$C6`)."""
    waits = any(it[1] == capture.READY_WAIT for it in items)
    return waits and ram[0x3A] == 0xFF and ram[0xC6] == 0


def unsettled(items: list[Item]) -> list[str]:
    """Why the sample cannot be a settled program: code in zero page or the stack
    page (a depacker or a crash runs there, a program's main loop does not), or a `BRK` run (a
    crash: the CPU running through zeroed memory)."""
    out = []
    low = sorted({it[1] for it in items if it[1] < 0x0200})
    if low:
        out.append("code in zero page or the stack at " + ", ".join(f"${a:04X}" for a in low[:4]))
    brk = sorted({it[1] for it in items if it[6][:1] == b"\x00"})
    if brk:
        out.append("BRK run at " + ", ".join(f"${a:04X}" for a in brk[:4]))
    return out


def serial(items: list[Item]) -> bool:
    """The sample shows bytes going over the serial bus: the KERNAL's routines or a loader's."""
    return sum(1 for it in items if it[6][1:3] == SERIAL) >= SERIAL_MIN


def _picture(mon: Monitor) -> bytes:
    d = mon.display()
    x0, y0, iw, ih = d.inner
    left, top = max(0, x0 - BORDER), max(0, y0 - BORDER)
    right, bottom = min(d.width, x0 + iw + BORDER), min(d.height, y0 + ih + BORDER)
    rows = [
        bytearray(v & 0x0F for v in d.pixels[y * d.width + left : y * d.width + right])
        for y in range(top, bottom)
    ]
    return png.encode(rows)


class _Run:
    def __init__(self, mon: Monitor, work: Path, s: Settings, cycles: int,
                 clock: Callable[[], float],
                 answers: list[inputs.Script] | None = None) -> None:  # fmt: skip
        self.answers = list(answers or [])
        self.track = answers is not None  # (keep `loaded`: a dump at each silence)
        self.mon, self.work, self.s, self.cycles, self.clock = mon, work, s, cycles, clock
        names = mon.registers_available()
        gone = [n for n in HISTORY_REGS if n not in names]
        if gone:
            raise BootError(f"the monitor names no register {', '.join(gone)}")
        self.ids = {n: names[n] for n in HISTORY_REGS}
        bank = mon.banks_available().get("ram")
        if bank is None:
            raise BootError("the monitor names no memory bank `ram`")
        self.bank = bank
        self.ran: set[bytes] = set()  # the BASIC programs the run has typed RUN for
        self.clock0: int | None = None
        self.now = 0  # cycles since the run's first instruction
        self.out = Result(False, "time_limit")
        self.started = clock()

    def frame(self) -> int:
        return self.now // self.cycles

    def advance_to(self, target: int) -> str | None:
        """Run until `target` cycles have passed; `jam` or None."""
        while self.now < target:
            count = max(1, min(STEP_MAX, (target - self.now) // MAX_CYCLES))
            self.mon.advance(count)
            try:
                ev = self.mon.wait_event((STOPPED, JAM), 60.0)
            except MonitorTimeout:
                raise MonitorClosed("the emulator did not finish a step") from None
            jam = ev.type == JAM or any(e.type == JAM for e in self.mon.events)
            self.mon.events.clear()
            items = history.ordered(self.mon.history(1, self.ids))
            if items:
                if self.clock0 is None:
                    self.clock0 = items[-1][0]
                self.now = max(self.now, items[-1][0] - self.clock0)
            if jam:
                return "jam"
            if self.clock() - self.started > self.s.wall:
                return "time_limit"
        return None

    def start_basic(self, ram: bytes, items: list[Item], frame: int) -> bool:
        """The RUN rule: at `READY.` with a BASIC program in memory the run has
        not started, type `RUN` (the KERNAL's LOAD ends at `READY.`, and RUN is what a person
        types next; VICE's autostart is asked for the LOAD only, so every RUN is this rule's)."""
        prog = basic_program(ram)
        if prog is None or len(self.out.runs) >= MAX_RUNS or not at_ready(ram, items):
            return False
        body = ram[prog[0] : prog[1]]
        if body in self.ran:
            return False
        self.ran.add(body)
        self.mon.keyboard_feed(RUN_KEYS)
        self.out.runs.append({
            "frame": frame, "program": [f"${prog[0]:04X}", f"${prog[1]:04X}"],
            "why": "READY. in direct mode with a BASIC program in memory not yet RUN",
        })  # fmt: skip
        return True

    def play(self, script: inputs.Script) -> str | None:
        """Give the emulator the script's input from this frame on; `jam`, `time_limit` or None."""
        base = self.frame() + 1
        self.out.answered.append(base)
        sender = Sender(self.mon, script)
        for f in sorted({e.frame for e in script.events}):
            end = self.advance_to((base + f) * self.cycles)
            if end is not None:
                return end
            sender.apply(f)
        return None

    def _dump(self, name: str) -> bytes:
        path = self.work / name
        self.mon.dump(str(path))
        return path.read_bytes()

    def run(self) -> Result:
        s, mon, out = self.s, self.mon, self.out
        prev = _ram(mon, self.bank)
        window, written = 0, set[int]()
        held: tuple[int, bytes, bytes, dict[str, Any]] | None = None
        check = 0
        while True:
            check += s.every
            if check > s.max_frames:
                out.reason, out.detail = "time_limit", f"{s.max_frames} frames passed"
                return out
            end = self.advance_to(check * self.cycles)
            frame = self.frame()
            out.frames = frame
            if end is not None:
                out.reason = end
                out.detail = (
                    "the CPU jammed" if end == "jam" else f"{s.wall:g} s of wall clock passed"
                )
                return out
            drive = mon.memory_get(VIA2_PB, VIA2_PB, space=DRIVE8)[0]
            ram = _ram(mon, self.bank)
            if ram != prev:
                written.update(a for a, (x, y) in enumerate(zip(ram, prev, strict=True)) if x != y)
            prev = ram
            items = history.ordered(mon.history(SAMPLE, self.ids))
            ran = sorted({it[1] for it in items if it[1] in written})
            busy = bool(drive & MOTOR)  # (the LED stays lit while a channel is open)
            why = unsettled(items)
            out.checks += 1
            if self.track and serial(items):
                out.loaded = None
            elif self.track and out.loaded is None:
                out.loaded, out.loaded_frame = self._dump("loaded.vsf"), frame
            out.evidence = {
                "frame": frame,
                "drive_port": f"${drive:02X}",
                "motor": bool(drive & MOTOR),
                "led": bool(drive & LED),
                "ran_written": [f"${a:04X}" for a in ran[:8]],
                "window_from": window,
                **({"unsettled": why} if why else {}),
            }
            if held is not None:
                if busy:
                    out.dropped.append(held[0])
                    held, window, written = None, frame, set()
                elif frame - held[0] >= s.confirm and self.answers:
                    end = self.play(self.answers.pop(0))
                    if end is not None:
                        out.reason, out.detail = end, "while an answer was given"
                        return out
                    held, window, written = None, self.frame(), set()
                    check = self.frame()
                    prev = _ram(mon, self.bank)
                    out.loaded = None
                elif frame - held[0] >= s.confirm:
                    out.kept, out.reason = True, "settled"
                    out.settle_frame, out.snapshot, out.picture, out.evidence = held
                    out.picture = out.picture or None
                    return out
                continue
            if busy or ran or why or self.start_basic(ram, items, frame):
                window, written = frame, set()
                continue
            if frame - window >= s.settle:
                snap = self._dump("settle.vsf")
                ev = dict(out.evidence)
                try:
                    pic = _picture(mon)
                except MonitorError as exc:  # (the picture is provenance: the snapshot stands)
                    pic, ev["picture_error"] = b"", str(exc)
                held = (frame, snap, pic, ev)


def run(
    mon: Monitor,
    disk: Path,
    work: Path,
    s: Settings | None = None,
    cycles: int = capture.CYCLES,
    clock: Callable[[], float] = time.monotonic,
    answers: list[inputs.Script] | None = None,
) -> Result:
    """Boot `disk` on the emulator behind `mon` (started, stopped in its monitor) and wait for
    its loading to settle."""
    s = s or Settings()
    prepare(mon)
    r = _Run(mon, work, s, cycles, clock, answers)
    mon.autostart(str(disk), run=False)  # (the LOAD only: RUN is the rule's, `start_basic`)
    try:
        out = r.run()
    except MonitorClosed as exc:
        r.out.reason, r.out.detail, out = "exited", str(exc), r.out
    out.seconds = clock() - r.started
    return out


def boot(disk: Path, s: Settings | None = None,
         answers: list[inputs.Script] | None = None) -> Result:  # fmt: skip
    """The boot run on a virtual display (`display.DisplayError` when a tool is missing)."""
    s = s or Settings()
    with tempfile.TemporaryDirectory(prefix="rc64-boot-") as tmp:
        copy = Path(tmp) / f"disk{disk.suffix.lower()}"
        shutil.copyfile(disk, copy)  # (VICE may write to a disk it has attached)
        with display.Display(s.wall) as d:
            d.start()
            port = capture.free_port()
            mon = d.start_vice(capture.command_line(capture.find(), port), port)
            try:
                return run(mon, copy, Path(tmp), s, answers=answers)
            except MonitorError as exc:
                if d.timed_out:
                    return Result(False, "time_limit", detail="the watchdog ended the emulator")
                raise BootError(f"the binary monitor: {exc}") from None


def check() -> list[str]:
    """`rc64 load --check`: what a boot run needs that is missing here (tools, or resources the
    installed VICE lacks, read back from VICE on the virtual display)."""
    gone = display.missing()
    if gone:
        return [display.why_missing(gone)]
    with display.Display(60.0) as d:
        d.start()
        port = capture.free_port()
        mon = d.start_vice(capture.command_line(capture.find(), port), port)
        lacks = missing_resources(mon)
    return [f"the installed VICE has no resource {n}" for n in lacks]

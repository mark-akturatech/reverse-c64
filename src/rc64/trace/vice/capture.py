"""The VICE recorder: start `x64sc`, run the program for its frames with the input script, and
fold the emulator's CPU history into a trace (`history.py`). Its traces are `observed`.

Only a user's `rc64 trace --backend vice` (or `--play`, or `--check`) gets here. `launch` is
the one place a process is started; the tests drive `record` and `check.check_monitor` against a
fake monitor (`tests/trace/fake_monitor.py`) and never reach it.

**The emulator** is started with options from `x64sc -help` and the manual's section 6.17:
`-binarymonitor -binarymonitoraddress ip4://127.0.0.1:<a free port>`, `-monchislines` (the
history length), `+saveres` (the user's settings are not written back), `-pal`, RAM at power-on
without random bits (`POWER_ON`), and for an unattended run `-warp +sound -jamaction 2`; a
cartridge with `-cartcrt`.

**Where the run starts.** A PRG: an exec checkpoint on its `SYS` address, the monitor's
autostart command, and the run begins when the checkpoint stops the emulator, so the KERNAL's
boot and BASIC's `LOAD` are not in the trace (as on the machine recorder, which starts in the
post-boot machine). A PRG with another entry is autoloaded without `RUN`, run until its bytes
are in memory and the screen editor waits at `READY.`, and the PC set. A cartridge: a
checkpoint on the reset vector's target, a power cycle (RAM as at power-on, whatever the
cartridge did before the monitor stopped it), and the machine recorder's registers there.
A snapshot: the monitor's undump (an older rc64 snapshot completed first). VICE 3.10
answers an exit sent while it runs with a stopped event of its own; `Monitor.exit` drops
such stale stops, so a wait after it sees a real one.

**The display**. An unattended run starts the emulator on the probe's
virtual display (`display.Display`: Xvfb, never the desktop), which `Session` ends with it;
only `--play`, where a person plays in the window, opens it on the user's display.

**Polling**. Unattended, the emulator never runs free: the
recorder advances it a counted number of instructions (`STEP_MAX`), then asks for that many
history items and `SLACK` more, never more than `HISTORY_ASK` (VICE 3.10 takes the count
modulo 65,536, and one reply carries about 16,000 items). The items must reach back to the
last item of the poll before (same clock, same address); if they do not even at
`HISTORY_ASK`, the history has a hole, the run fails and nothing is saved. Steps shrink towards
the frame of the next script event (a seventh of the cycles left, an instruction taking at most
seven), so an event is applied within `NEAR` cycles of its frame. With `--play` the emulator
runs free at normal speed and is polled on the wall clock (every `PLAY_INTERVAL`, halved while
a poll brings more than half of `HISTORY_ASK`), with the same overlap check; the run ends when
the window is closed.

**Input** (`send.py`): keys and control port 2's stick held in the machine (its `KEYBOARD` and
`JOYSTICK0` modules through a dump and an undump at the input's frame), port 1's stick through
the joyport command.
"""

from __future__ import annotations

import contextlib
import datetime
import hashlib
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from typing import IO, Any

from rc64.analyze.state import banking
from rc64.load import crt, vsf
from rc64.store import schema
from rc64.trace import inputs, unpack
from rc64.trace.tracefile import Trace, hx
from rc64.trace.vice import history, send
from rc64.trace.vice.bound import bound
from rc64.trace.vice.monitor import (
    HISTORY_REGS,
    JAM,
    STOPPED,
    Item,
    Monitor,
    MonitorClosed,
    MonitorError,
    MonitorTimeout,
)

EMULATOR = "x64sc"
CYCLES = 19656  # CPU cycles to a PAL frame: 63 a line, 312 lines
HISTORY = 1 << 20  # history items the emulator keeps (`-monchislines`)
MIN_HISTORY = 4096
# items asked for in one history request: VICE 3.10 takes the count modulo 65,536 and one
# reply carries about 16,000 items (16,362 seen), so three quarters of that
HISTORY_ASK = 12_288
SLACK = 64  # items asked for beyond those a step ran, to find the overlap in
STEP_MAX = HISTORY_ASK - SLACK  # instructions a step advances, so its items fit one reply
PLAY_INTERVAL = 0.02  # seconds between polls with --play (a C64 runs ~280k instructions a second)
SESSION_LIMIT = 6 * 3600.0  # seconds before the display's watchdog ends a hung emulator
NEAR = 64  # cycles: an event is applied this close before its frame
MAX_CYCLES = 7  # the longest instruction
HISTORY_RESOURCE = "MonitorChisLines"
READY_WAIT = 0xE5CD  # the screen editor's wait for a key at READY. (KERNAL)
# RAM at power-on without VICE's random bits, so two sessions power on alike
POWER_ON = ("-raminitrandomchance", "0", "-raminitstartrandom", "0")
# the registers a cartridge starts with: the machine recorder's (`Recorder.load_cart`)
CART_REGISTERS = {"A": 0, "X": 0, "Y": 0, "SP": 0xFF, "FL": 0x24}
START_TIMEOUT = 120.0  # seconds for the emulator to boot, load and reach the entry


class CaptureError(RuntimeError):
    """The run could not be recorded completely; nothing is saved."""


# ---- the emulator --------------------------------------------------------------------------------


def find() -> str:
    exe = shutil.which(EMULATOR)
    if exe is None:
        raise CaptureError(f"{EMULATOR} (VICE) not found on PATH (run `rc64 doctor`)")
    return exe


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def command_line(exe: str, port: int, cart: Path | None = None, play: bool = False) -> list[str]:
    argv = [exe, "+saveres", "-pal", *POWER_ON, "-binarymonitor"]
    argv += ["-binarymonitoraddress", f"ip4://127.0.0.1:{port}", "-monchislines", str(HISTORY)]
    if not play:
        argv += ["-warp", "+sound", "-jamaction", "2"]
    if cart is not None:
        argv += ["-cartcrt", str(cart)]
    return argv


def launch(
    argv: list[str], log: IO[bytes], env: dict[str, str] | None = None
) -> subprocess.Popen[bytes]:
    """Start the emulator. The only place it is started; never reached by a test. `env`: the
    environment it runs in (the probe's virtual display, `display.py`); it gets a process
    group of its own then, so ending it ends what it started, and ends when this process does,
    however that ends (`bound`)."""
    return subprocess.Popen(
        argv if env is None else bound(argv),
        stdin=subprocess.DEVNULL,
        stdout=log,
        stderr=subprocess.STDOUT,
        env=env,
        start_new_session=env is not None,
    )


class Session:
    """A running emulator and the monitor connected to it; closing it quits the emulator.
    `hidden` (every unattended run): on a virtual display of its own (`display.Display`),
    ended with the session; otherwise (`--play`) on the user's display."""

    def __init__(self, argv: list[str], port: int, wait: float = 60.0, hidden: bool = True) -> None:
        self.display: Any = None
        if hidden:
            from rc64.trace.vice import display  # noqa: PLC0415  (display imports capture)

            try:
                self.display = display.Display(SESSION_LIMIT)
                self.display.start()
                self.mon: Monitor = self.display.start_vice(argv, port, wait)
            except display.DisplayError as exc:
                if self.display is not None:
                    self.display.close()
                raise CaptureError(str(exc)) from exc
            return
        self.log = tempfile.TemporaryFile()  # noqa: SIM115  (lives as long as the session)
        self.proc = launch(argv, self.log)
        deadline = time.monotonic() + wait
        while True:
            code = self.proc.poll()
            if code is not None:
                raise CaptureError(f"{EMULATOR} exited with code {code}: {self._said()}")
            try:
                self.mon = Monitor.connect(port, wait=0.0)
                break
            except MonitorTimeout as exc:
                if time.monotonic() >= deadline:
                    self.close()
                    raise CaptureError(str(exc)) from exc
                time.sleep(0.2)

    def _said(self) -> str:
        self.log.seek(0)
        lines = self.log.read().decode("utf-8", "replace").strip().splitlines()
        return " / ".join(lines[-3:]) or "it said nothing"

    def close(self) -> None:
        if self.display is not None:
            self.display.close()  # (quits VICE, ends its process group and the display)
            return
        mon = getattr(self, "mon", None)
        if mon is not None and self.proc.poll() is None:
            mon.quit()
        if mon is not None:
            mon.close()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.terminate()
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.proc.wait(timeout=5)
        self.log.close()

    def __enter__(self) -> Monitor:
        return self.mon

    def __exit__(self, *exc: object) -> None:
        self.close()


def _stop_at(mon: Monitor, addr: int, what: str) -> None:
    """Let the emulator run until it stops at `addr` (a checkpoint set there). A command that
    resumes the emulator itself (reset, autostart) may have reached the checkpoint already: an
    emulator stopped there is not let go again."""
    deadline = time.monotonic() + START_TIMEOUT
    if mon.halted and mon.registers()[mon.registers_available()["PC"]] == addr:
        return
    mon.exit()
    while True:
        left = deadline - time.monotonic()
        try:
            if left <= 0:
                raise MonitorTimeout("")
            ev = mon.wait_event((STOPPED, JAM), left)
        except MonitorTimeout as exc:
            raise CaptureError(
                f"the emulator did not reach {what} at {hx(addr)} in {START_TIMEOUT:g} s"
            ) from exc
        if ev.type == STOPPED and ev.pc == addr:
            return
        if ev.type == JAM:
            raise CaptureError(f"the CPU jammed at {hx(ev.pc)} before reaching {what}")
        mon.exit()  # (another stop on the way, such as the autostart's own)


def _until_loaded(mon: Monitor, load: int, body: bytes) -> None:
    """Let the emulator run until the program is in memory and the screen editor waits for a
    key (`READY_WAIT`): an autostart without `RUN` does not stop the emulator by itself. The
    checkpoint stays set (it is hit at every pass of the wait loop) until the bytes are there."""
    ends = [(load, body[:64]), (load + max(0, len(body) - 64), body[-64:])]
    ends = sorted({(a, b) for a, b in ends if b and a + len(b) <= 0x10000})
    number = mon.checkpoint_exec(READY_WAIT, temporary=False)
    deadline = time.monotonic() + START_TIMEOUT
    try:
        while True:
            mon.exit()
            left = deadline - time.monotonic()
            try:
                if left <= 0:
                    raise MonitorTimeout("")
                ev = mon.wait_event((STOPPED, JAM), left)
            except MonitorTimeout as exc:
                raise CaptureError(
                    f"the emulator did not load the program in {START_TIMEOUT:g} s"
                ) from exc
            if ev.type == JAM:
                raise CaptureError(f"the CPU jammed at {hx(ev.pc)} while loading the program")
            if all(mon.memory_get(a, a + len(b) - 1) == b for a, b in ends):
                return
    finally:
        with contextlib.suppress(MonitorError):
            mon.checkpoint_delete(number)


def start(mon: Monitor, fmt: str, path: Path, data: bytes, entry: int | None = None) -> None:
    """Bring the program to its first instruction and leave the emulator stopped there."""
    ids = mon.registers_available()
    if fmt == "prg":
        load = data[0] | data[1] << 8 if len(data) >= 2 else 0
        if entry is None and load != 0x0801:
            entry = load
        if entry is None:
            try:
                sys = unpack.sys_address(data)
            except unpack.UnpackError as exc:
                raise CaptureError(f"{exc.reason}: {exc.detail}") from exc
            mon.checkpoint_exec(sys)
            mon.autostart(str(path), run=True)
            _stop_at(mon, sys, "the program's SYS address")
            return
        mon.autostart(str(path), run=False)
        _until_loaded(mon, load, data[2:])
        mon.registers_set({ids["PC"]: entry})
    elif fmt == "crt":
        vec = mon.memory_get(0xFFFC, 0xFFFD)
        target = vec[0] | vec[1] << 8
        mon.checkpoint_exec(target)
        mon.reset(power_cycle=True)  # (RAM as at power-on, not as the cartridge left it)
        _stop_at(mon, target, "the reset vector's target")
        mon.registers_set({ids[n]: v for n, v in CART_REGISTERS.items()})
    elif fmt == "vsf":
        undump(mon, path, data)
    else:
        raise CaptureError(f"the VICE recorder runs PRG, cartridge and snapshot inputs, not {fmt}")


def undump(mon: Monitor, path: Path, data: bytes) -> int:
    """Load the snapshot `data` (read from `path`); a snapshot rc64 wrote with short modules is
    completed first (`vsf.complete`) and handed over as a temporary file. Its PC."""
    try:
        full = vsf.complete(data)
    except vsf.SnapshotError as exc:
        raise CaptureError(f"{path.name}: {exc}") from exc
    if full == data:
        return int(mon.undump(str(path)))
    with tempfile.TemporaryDirectory(prefix="rc64-vsf-") as tmp:
        p = Path(tmp) / path.name
        p.write_bytes(full)
        return int(mon.undump(str(p)))


# ---- recording -----------------------------------------------------------------------------------


class Capture:
    def __init__(
        self,
        mon: Monitor,
        script: inputs.Script | None,
        frames: int | None,
        cycles: int = CYCLES,
    ) -> None:
        self.mon = mon
        names = mon.registers_available()
        missing = [n for n in HISTORY_REGS if n not in names]
        if missing:
            raise CaptureError(f"the monitor names no register {', '.join(missing)}")
        self.ids = {n: names[n] for n in HISTORY_REGS}
        size = mon.resource_get(HISTORY_RESOURCE)
        if not isinstance(size, int) or size < MIN_HISTORY:
            raise CaptureError(
                f"the emulator keeps a CPU history of {size} instructions; the recorder needs "
                f"at least {MIN_HISTORY:,} (see `rc64 trace --check`)"
            )
        self.size = size
        bank = mon.banks_available().get("ram")
        if bank is None:
            raise CaptureError("the monitor names no memory bank `ram`")
        self.ram_bank = bank
        self.step = min(STEP_MAX, size - SLACK)
        self.cycles = cycles
        self.script = script
        self.send = send.Sender(mon, script)
        self.player = self.send.player
        last = history.ordered(mon.history(1, self.ids))
        self.marker: tuple[int, int] | None = (last[-1][0], last[-1][1]) if last else None
        self.fold = history.ViceFold(self.memory(), script, frames, cycles)
        if self.marker is not None:
            self.fold.clock0 = self.marker[0] + 1
        self.started = False  # (no instruction of the run seen yet)

    def memory(self) -> bytes:
        """The 64 KB the CPU sees, but `$D000-$DFFF` as RAM (the `ram` bank): on VICE 3.10 a
        CPU-view read that covers CIA 1's sixteen registers disturbs the running machine, even
        with side effects off. The fold takes nothing else there
        (`ViceFold.peek` gives RAM only)."""
        get = self.mon.memory_get
        return get(0x0000, 0xCFFF) + get(0xD000, 0xDFFF, self.ram_bank) + get(0xE000, 0xFFFF)

    def _since(self, items: list[Item], asked: int) -> list[Item] | None:
        """The items newer than the last poll's newest; None when they do not reach back to it."""
        if self.marker is None:  # (the history was empty where the run started)
            return items if len(items) < asked else None
        clock, pc = self.marker
        i = len(items) - 1
        while i >= 0 and items[i][0] > clock:
            i -= 1
        if i >= 0 and items[i][0] == clock and items[i][1] == pc:
            return items[i + 1 :]
        # the clock went back since the marker (a reset restarts it, an undump sets the
        # snapshot's): the marker is then found by its clock and address alone
        for i in range(len(items) - 1, -1, -1):
            if items[i][0] == clock and items[i][1] == pc:
                return items[i + 1 :]
        return None

    def poll(self, expect: int) -> list[Item]:
        """The instructions that ran since the last poll (about `expect` of them)."""
        top = min(self.size, HISTORY_ASK)
        n = min(top, expect + SLACK)
        while True:
            items = history.ordered(self.mon.history(n, self.ids))
            new = self._since(items, n)
            if new is not None:
                break
            if n >= top:
                raise CaptureError(
                    f"the CPU history ({len(items):,} of the {top:,} instructions one request "
                    "asks for) does not reach back to the last poll: instructions were lost, "
                    "so the run is not recorded"
                )
            n = top
        # the run's clock starts at its first instruction: after a reset or an undump the
        # emulator's clock is not the one the marker was read at
        if (
            new
            and self.marker is not None
            and not self.started
            and not self.marker[0] < new[0][0] <= self.marker[0] + MAX_CYCLES + 1
        ):
            self.fold.clock0 = new[0][0]
        if new:
            self.started = True
            self.marker = (new[-1][0], new[-1][1])
            if history.registers_lag(new):
                raise CaptureError(
                    "this emulator's CPU history shows the registers after each instruction; "
                    "the recorder reads them as the ones it starts with"
                )
        return new

    def feed(self, new: list[Item]) -> None:
        try:
            self.fold.feed(new, self.memory() if new else None)
        except history.HistoryError as exc:
            raise CaptureError(str(exc)) from exc

    def apply(self, frame: int) -> None:
        """Send the script's events up to `frame` to the emulator."""
        try:
            self.send.apply(frame)
        except send.SendError as exc:
            raise CaptureError(str(exc)) from exc

    def now(self) -> int:
        """The clock of the newest instruction seen, relative to the run's first."""
        if self.marker is None or self.fold.clock0 is None:
            return 0
        return self.marker[0] - self.fold.clock0

    def run_frames(self, frames: int) -> tuple[str, int]:
        """Advance step by step until `frames` frames are done or the CPU jams."""
        fold = self.fold
        self.apply(0)
        idle = 0
        while not fold.done:
            pl = self.player
            target = min(frames, pl.events[pl.next].frame if pl.next < len(pl.events) else frames)
            left = target * self.cycles - self.now()
            count = max(1, min(self.step, left // MAX_CYCLES))
            self.mon.advance(count)
            try:
                ev = self.mon.wait_event((STOPPED, JAM), 60.0)
            except MonitorTimeout as exc:
                raise CaptureError(f"the emulator did not finish a step of {count}") from exc
            jam = (
                ev if ev.type == JAM else next((e for e in self.mon.events if e.type == JAM), None)
            )
            self.mon.events.clear()
            new = self.poll(count)
            self.feed(new)
            if jam is not None:
                return "jam", jam.pc
            idle = 0 if new else idle + 1
            if idle > 3:
                raise CaptureError("the emulator stopped advancing")
            self.apply((self.now() + NEAR) // self.cycles)
        return "frames", fold.last_pc

    def run_play(self, interval: float = PLAY_INTERVAL) -> tuple[str, int]:
        """Let the emulator run and poll it until its window is closed."""
        expect = HISTORY_ASK // 2
        try:
            self.mon.exit()
            while True:
                time.sleep(interval)
                new = self.poll(expect)
                self.feed(new)
                jam = next((e for e in self.mon.events if e.type == JAM), None)
                self.mon.events.clear()
                if jam is not None:
                    return "jam", jam.pc
                if 2 * len(new) > HISTORY_ASK:
                    interval /= 2  # (the next poll must still fit one reply)
                expect = min(HISTORY_ASK, max(HISTORY_ASK // 2, 2 * len(new)))
                self.mon.exit()
        except MonitorClosed:
            return "closed", self.fold.last_pc


def record(
    mon: Monitor,
    data: bytes,
    frames: int,
    script: inputs.Script | None = None,
    name: str = "",
    date: str | None = None,
    play: bool = False,
    cycles: int = CYCLES,
    interval: float = PLAY_INTERVAL,
) -> Trace:
    """Record the program the emulator behind `mon` is stopped at the start of: `frames`
    frames with `script`, or (`play`) until the emulator closes. Nothing is written."""
    if not play and frames < 1:
        raise CaptureError("a run is at least one frame")
    try:
        cap = Capture(mon, script, None if play else frames, cycles)
        reason, pc = cap.run_play(interval) if play else cap.run_frames(frames)
        fold = cap.fold
        try:
            fold.flush()
        except history.HistoryError as exc:
            raise CaptureError(str(exc)) from exc
    except MonitorClosed as exc:
        raise CaptureError(f"the emulator went away during the run ({exc})") from exc
    except MonitorError as exc:
        raise CaptureError(f"the binary monitor: {exc}") from exc
    fold.finish()
    tr = fold.trace
    ran = fold.frame + 1 if play and fold.steps else min(fold.frame, frames)
    tr.input_sha256 = hashlib.sha256(data).hexdigest()
    tr.input_name = name
    tr.frames, tr.ran, tr.steps = (ran if play else frames), ran, fold.steps
    tr.stop = {"reason": reason, "pc": hx(pc), "frame": fold.frame}
    detail = []
    if fold.lost:
        detail.append(f"{fold.lost:,} indirect accesses left out (pointer not known)")
    detail += sorted(cap.send.limits)
    if detail:
        tr.stop["detail"] = "; ".join(detail)
    tr.script = script.to_json() if script is not None else None
    tr.date = date or datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")
    schema.validate(tr.to_json(), "trace")
    return tr


def run(
    path: Path,
    fmt: str,
    frames: int,
    script: inputs.Script | None = None,
    entry: int | None = None,
    play: bool = False,
) -> Trace:
    """Start the emulator on the input at `path` and record it. Real use only."""
    exe = find()
    data = path.read_bytes()
    if fmt == "crt":
        try:
            cart, _chips = crt.parse_crt(data)
        except crt.CartError as exc:
            raise CaptureError(str(exc)) from exc
        banking.set_lines(int(cart["game"]), int(cart["exrom"]))
    else:
        banking.set_lines(1, 1)
    port = free_port()
    argv = command_line(exe, port, path if fmt == "crt" else None, play)
    try:
        with Session(argv, port, hidden=not play) as mon:
            start(mon, fmt, path.resolve(), data, entry)
            return record(mon, data, frames, script, path.name, play=play)
    except MonitorError as exc:
        raise CaptureError(f"the binary monitor: {exc}") from exc

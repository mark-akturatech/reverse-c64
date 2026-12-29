"""VICE on a virtual X display, for the probe's `vice` backend. The one place an agent
may start VICE: headless, time-limited, nothing on the desktop.

**The display.** Xvfb (a display server with no screen) is started as
`Xvfb -displayfd FD -screen 0 1024x768x24 -nolisten tcp -noreset`: it picks a free display
number itself and writes it to the pipe `FD`, so two probes never race for one. VICE is started
on it through `capture.launch` (still the one place `x64sc` starts) with `DISPLAY=:N`,
`GDK_BACKEND=x11`, `SDL_VIDEODRIVER=x11` and no `WAYLAND_DISPLAY`: a GTK build would otherwise
open its window on the Wayland desktop whatever `DISPLAY` says.

**Keys.** The VICE window is found with `xdotool search --sync --onlyvisible --pid PID` (VICE
also owns an unmapped window, the first one `--pid` alone lists, and focusing that one fails
with BadMatch on a display with no window manager) and focused once; key
events then go by `xdotool keydown` and `keyup` to the focused window (the only window on that
display), through XTEST, which a GTK program cannot tell from a keyboard (an event sent to a
named window goes by `XSendEvent`, which GTK may ignore as synthetic). The C64 key names of
`rc64.trace.inputs.KEYS` map to the keysyms of VICE's default symbolic keymap (`KEYSYMS`). VICE
reads its window's events at a vsync, so a key lands within a few frames of when it is sent.

**Ending.** Both processes run in process groups of their own. `close` asks VICE to quit, then
ends its group (`SIGTERM`, then `SIGKILL`), then Xvfb's the same way, on every exit path; a
watchdog ends both when the time limit passes by more than `GRACE` seconds, which makes a
monitor call that waits on a hung emulator fail at once (`MonitorClosed`). Both live in this
process, so when it is killed the kernel ends the two (`bound`).

Only this module starts Xvfb (`_spawn`) and xdotool (`_run`); the tests replace both.
"""

from __future__ import annotations

import contextlib
import os
import select
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from collections.abc import Iterable
from typing import Any

from rc64.trace.vice import capture
from rc64.trace.vice.bound import bound
from rc64.trace.vice.monitor import Monitor, MonitorError

XVFB = "Xvfb"
XDOTOOL = "xdotool"
GRACE = 30.0  # seconds past the time limit before the watchdog ends both processes
START_WAIT = 20.0  # seconds for Xvfb to name its display, and for VICE's window to appear
CALL_TIMEOUT = 10.0  # seconds for one xdotool call
SCREEN = "1024x768x24"
# what to install, by tool (Arch package first)
HINTS = {
    XVFB: "the virtual display: install xorg-server-xvfb (Arch) or xvfb (Debian, Ubuntu)",
    XDOTOOL: "key events on that display: install xdotool",
    capture.EMULATOR: "VICE: install vice",
}
_SAME = "0123456789abcdefghijklmnopqrstuvwxyz"
KEYSYMS: dict[str, str] = {
    **{c: c for c in _SAME},
    "space": "space",
    "return": "Return",
    "del": "BackSpace",
    "home": "Home",
    "stop": "Escape",
    "crsr_down": "Down",
    "crsr_right": "Right",
    "f1": "F1",
    "f3": "F3",
    "f5": "F5",
    "f7": "F7",
    "lshift": "Shift_L",
    "rshift": "Shift_R",
    "ctrl": "Tab",
    "cbm": "Control_L",
    "left_arrow": "grave",
    "up_arrow": "asciicircum",
    "pound": "sterling",
    "+": "plus",
    "-": "minus",
    ".": "period",
    ",": "comma",
    ":": "colon",
    ";": "semicolon",
    "@": "at",
    "*": "asterisk",
    "=": "equal",
    "/": "slash",
}


class DisplayError(RuntimeError):
    pass


def missing() -> list[str]:
    """The tools the `vice` backend needs that are not on PATH."""
    return [t for t in (XVFB, XDOTOOL, capture.EMULATOR) if shutil.which(t) is None]


def why_missing(tools: Iterable[str]) -> str:
    return "; ".join(f"{t} missing ({HINTS[t]})" for t in tools)


def xvfb_command(exe: str, fd: int) -> list[str]:
    return [exe, "-displayfd", str(fd), "-screen", "0", SCREEN, "-nolisten", "tcp", "-noreset"]


def vice_env(number: int, base: dict[str, str] | None = None) -> dict[str, str]:
    """The environment VICE runs in: the virtual display only, never the desktop's."""
    env = dict(os.environ if base is None else base)
    for k in ("WAYLAND_DISPLAY", "WAYLAND_SOCKET", "XAUTHORITY"):
        env.pop(k, None)
    env.update(DISPLAY=f":{number}", GDK_BACKEND="x11", SDL_VIDEODRIVER="x11")
    return env


def keysyms(names: Iterable[str]) -> list[str]:
    bad = [n for n in names if n not in KEYSYMS]
    if bad:
        raise DisplayError(f"no key event for {', '.join(bad)}")
    return [KEYSYMS[n] for n in names]


# ---- the two process starts (the tests replace them) ----------------------------------------


def _spawn(argv: list[str], fd: int) -> subprocess.Popen[bytes]:
    """Start Xvfb, handing it the write end of the display pipe."""
    return subprocess.Popen(
        bound(argv),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        pass_fds=(fd,),
        start_new_session=True,
    )


def _run(argv: list[str], env: dict[str, str], timeout: float) -> str:
    """Run one xdotool command on the virtual display; its output."""
    try:
        p = subprocess.run(
            argv, env=env, capture_output=True, text=True, timeout=timeout, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DisplayError(f"{argv[0]} {argv[1]}: {exc}") from exc
    if p.returncode != 0:
        said = (p.stderr or p.stdout).strip().splitlines()
        raise DisplayError(f"{argv[0]} {argv[1]}: exit {p.returncode} {' / '.join(said[-2:])}")
    return p.stdout


def _end(proc: Any, wait: float = 5.0) -> None:
    """End a process and its group: SIGTERM, then SIGKILL."""
    if proc is None:
        return
    for sig in (signal.SIGTERM, signal.SIGKILL):
        if proc.poll() is not None:
            return
        with contextlib.suppress(OSError, ProcessLookupError):
            os.killpg(proc.pid, sig)
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=wait)


class Display:
    """A virtual display with VICE on it. `time_limit`: the step's wall clock seconds; the
    watchdog ends both processes `GRACE` seconds after it."""

    def __init__(self, time_limit: float, grace: float = GRACE) -> None:
        gone = missing()
        if gone:
            raise DisplayError(why_missing(gone))
        self.limit = time_limit
        self.grace = grace
        self.xvfb: Any = None
        self.vice: Any = None
        self.mon: Monitor | None = None
        self.number: int | None = None
        self.window: str | None = None
        self.env: dict[str, str] = {}
        self.timed_out = False
        self.log = tempfile.TemporaryFile()  # noqa: SIM115  (lives as long as the display)
        self._dog = threading.Timer(time_limit + grace, self._watchdog)
        self._dog.daemon = True
        self._closed = False

    # ---- start --------------------------------------------------------------------------------

    def start(self) -> int:
        """Start Xvfb; the display number it took."""
        exe = shutil.which(XVFB) or XVFB
        r, w = os.pipe()
        try:
            self.xvfb = _spawn(xvfb_command(exe, w), w)
            os.close(w)
            w = -1
            self.number = self._read_number(r)
        finally:
            if w >= 0:
                os.close(w)
            os.close(r)
        self.env = vice_env(self.number)
        self._dog.start()
        return self.number

    def _read_number(self, fd: int) -> int:
        deadline = time.monotonic() + START_WAIT
        got = b""
        while not got.endswith(b"\n"):
            left = deadline - time.monotonic()
            if left <= 0 or self.xvfb.poll() is not None:
                raise DisplayError("Xvfb did not name a display (is another X server stuck?)")
            ready, _, _ = select.select([fd], [], [], min(left, 0.2))
            if ready:
                part = os.read(fd, 64)
                if not part:
                    raise DisplayError("Xvfb closed its display pipe without a number")
                got += part
        try:
            return int(got.strip())
        except ValueError as exc:
            raise DisplayError(f"Xvfb named no display number: {got!r}") from exc

    def start_vice(self, argv: list[str], port: int, wait: float = 60.0) -> Monitor:
        """Start VICE on the display and connect to its monitor."""
        if self.number is None:
            raise DisplayError("the display is not started")
        self.vice = capture.launch(argv, self.log, self.env)
        deadline = time.monotonic() + wait
        while True:
            code = self.vice.poll()
            if code is not None:
                raise DisplayError(f"{capture.EMULATOR} exited with code {code}: {self._said()}")
            try:
                self.mon = Monitor.connect(port, wait=0.0)
                return self.mon
            except MonitorError as exc:
                if time.monotonic() >= deadline:
                    raise DisplayError(str(exc)) from exc
                time.sleep(0.2)

    def _said(self) -> str:
        self.log.seek(0)
        lines = self.log.read().decode("utf-8", "replace").strip().splitlines()
        return " / ".join(lines[-3:]) or "it said nothing"

    # ---- keys ---------------------------------------------------------------------------------

    def _xdo(self, *args: str, timeout: float = CALL_TIMEOUT) -> str:
        return _run([shutil.which(XDOTOOL) or XDOTOOL, *args], self.env, timeout)

    def find_window(self) -> str:
        """Find VICE's window on the display and focus it."""
        if self.vice is None:
            raise DisplayError("VICE is not started")
        pid = str(self.vice.pid)
        out = self._xdo("search", "--sync", "--onlyvisible", "--pid", pid, timeout=START_WAIT)
        ids = out.split()
        if not ids:
            raise DisplayError("VICE opened no window on the virtual display")
        self.window = ids[0]
        self._xdo("windowfocus", "--sync", self.window)
        return self.window

    def keys(self, down: Iterable[str] = (), up: Iterable[str] = ()) -> None:
        """Release `up` and press `down` (C64 key names), as key events on the display."""
        ups, downs = keysyms(sorted(up)), keysyms(sorted(down))
        if (ups or downs) and self.window is None:
            self.find_window()
        if ups:
            self._xdo("keyup", "--delay", "0", *ups)
        if downs:
            self._xdo("keydown", "--delay", "0", *downs)

    # ---- end ----------------------------------------------------------------------------------

    def _watchdog(self) -> None:
        self.timed_out = True
        _end(self.vice, 2.0)
        _end(self.xvfb, 2.0)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._dog.cancel()
        try:
            if self.mon is not None:
                if self.vice is not None and self.vice.poll() is None:
                    self.mon.quit()
                self.mon.close()
        finally:
            _end(self.vice)
            _end(self.xvfb)
            self.log.close()

    def __enter__(self) -> Display:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

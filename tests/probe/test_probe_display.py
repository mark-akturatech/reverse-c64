"""The virtual display (state-probes spec "VICE never takes the desktop"; probe-vice design V1,
V2, V6) with every process start replaced: no Xvfb, no xdotool and no VICE is started here.
The trap of `tests/trace/emulator_trap.py` refuses any that slips through."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "trace"))
from emulator_trap import no_emulator  # noqa: E402, F401

from rc64.cli import main
from rc64.probe import session
from rc64.probe.backends import StepRequest
from rc64.store.workspace import Workspace
from rc64.trace import inputs
from rc64.trace.vice import capture, display
from rc64.trace.vice.monitor import Monitor


class Proc:
    """A process that runs until a signal ends it."""

    pids = iter(range(40000, 50000))

    def __init__(self, argv: list[str], **kw: Any) -> None:
        self.argv, self.kw, self.pid = argv, kw, next(Proc.pids)
        self.code: int | None = None
        self.signals: list[int] = []

    def poll(self) -> int | None:
        return self.code

    def wait(self, timeout: float | None = None) -> int:
        if self.code is None:
            raise subprocess.TimeoutExpired(self.argv, timeout or 0)
        return self.code


class Mon:
    def __init__(self) -> None:
        self.quit_called = self.closed = False

    def quit(self) -> None:
        self.quit_called = True

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Every process start of `display.py` replaced; what they were asked is kept."""
    w: dict[str, Any] = {"procs": [], "xdo": [], "killed": [], "env": None}

    def spawn(argv: list[str], fd: int) -> Proc:
        os.write(fd, b"77\n")
        p = Proc(argv, fd=fd)
        w["procs"].append(p)
        return p

    def launch(argv: list[str], log: Any, env: dict[str, str] | None = None) -> Proc:
        p = Proc(argv)
        w["env"] = env
        w["procs"].append(p)
        return p

    def run(argv: list[str], env: dict[str, str], timeout: float) -> str:
        w["xdo"].append((argv[1:], env["DISPLAY"], timeout))
        return "4194305\n" if argv[1] == "search" else ""

    def killpg(pid: int, sig: int) -> None:
        w["killed"].append((pid, sig))
        for p in w["procs"]:
            if p.pid == pid:
                p.signals.append(sig)
                p.code = -sig

    monkeypatch.setattr(display, "missing", list)
    monkeypatch.setattr(display, "_spawn", spawn)
    monkeypatch.setattr(display, "_run", run)
    monkeypatch.setattr(os, "killpg", killpg)
    monkeypatch.setattr(capture, "launch", launch)
    monkeypatch.setattr(Monitor, "connect", classmethod(lambda cls, *a, **k: Mon()))
    return w


def test_the_command_lines_and_the_environment() -> None:
    assert display.xvfb_command("/usr/bin/Xvfb", 9) == [
        "/usr/bin/Xvfb", "-displayfd", "9", "-screen", "0", "1024x768x24", "-nolisten", "tcp",
        "-noreset",
    ]  # fmt: skip
    env = display.vice_env(77, {"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0", "HOME": "/h"})
    assert env == {"DISPLAY": ":77", "GDK_BACKEND": "x11", "SDL_VIDEODRIVER": "x11", "HOME": "/h"}
    argv = capture.command_line("/usr/bin/x64sc", 6510)
    assert "-warp" in argv and "+sound" in argv and "-binarymonitor" in argv


def test_every_c64_key_has_a_key_event() -> None:
    assert set(inputs.KEYS) <= set(display.KEYSYMS)
    assert display.keysyms(["lshift", "a", "cbm", "stop"]) == [
        "Shift_L",
        "a",
        "Control_L",
        "Escape",
    ]
    with pytest.raises(display.DisplayError, match="no key event for restore"):
        display.keysyms(["restore"])


def test_a_display_starts_both_and_ends_both(world: dict[str, Any]) -> None:
    with display.Display(60.0) as d:
        assert d.start() == 77
        mon = d.start_vice(["/usr/bin/x64sc", "-warp"], 6510)
        d.keys(["lshift", "a"], [])
        d.keys([], ["a"])
    xvfb, vice = world["procs"]
    assert xvfb.argv[1:3] == ["-displayfd", str(xvfb.kw["fd"])]
    assert world["env"]["DISPLAY"] == ":77" and "WAYLAND_DISPLAY" not in world["env"]
    assert [x[0] for x in world["xdo"]] == [
        ["search", "--sync", "--onlyvisible", "--pid", str(vice.pid)],
        ["windowfocus", "--sync", "4194305"],
        ["keydown", "--delay", "0", "a", "Shift_L"],
        ["keyup", "--delay", "0", "a"],
    ]
    assert all(disp == ":77" for _a, disp, _t in world["xdo"])
    assert mon.quit_called and mon.closed  # type: ignore[attr-defined]
    # VICE first, then Xvfb, each by its process group
    assert world["killed"] == [(vice.pid, signal.SIGTERM), (xvfb.pid, signal.SIGTERM)]


def test_an_error_inside_still_ends_both(world: dict[str, Any]) -> None:
    with pytest.raises(RuntimeError, match="boom"), display.Display(60.0) as d:
        d.start()
        d.start_vice(["x64sc"], 6510)
        raise RuntimeError("boom")
    assert all(p.code is not None for p in world["procs"]) and len(world["procs"]) == 2


def test_a_process_that_ignores_sigterm_is_killed(world: dict[str, Any], monkeypatch: Any) -> None:
    def stubborn(pid: int, sig: int) -> None:
        world["killed"].append((pid, sig))
        for p in world["procs"]:
            if p.pid == pid and sig == signal.SIGKILL:
                p.code = -sig

    monkeypatch.setattr(os, "killpg", stubborn)
    monkeypatch.setattr(display, "_end", _quick_end(display._end))
    with display.Display(60.0) as d:
        d.start()
    (xvfb,) = world["procs"]
    assert world["killed"] == [(xvfb.pid, signal.SIGTERM), (xvfb.pid, signal.SIGKILL)]


def _quick_end(real: Any) -> Any:
    return lambda proc, wait=5.0: real(proc, 0.0)


def test_the_watchdog_ends_both_after_the_time_limit(world: dict[str, Any]) -> None:
    with display.Display(0.05, grace=0.0) as d:
        d.start()
        d.start_vice(["x64sc"], 6510)
        deadline = time.monotonic() + 5
        while not d.timed_out and time.monotonic() < deadline:
            time.sleep(0.01)
        assert d.timed_out
        assert all(p.code is not None for p in world["procs"])


def test_missing_tools_are_named_with_their_packages(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(display, "missing", lambda: ["Xvfb", "xdotool"])
    with pytest.raises(display.DisplayError) as exc:
        display.Display(60.0)
    assert "Xvfb missing (the virtual display: install xorg-server-xvfb" in str(exc.value)
    assert "xdotool missing (key events on that display: install xdotool)" in str(exc.value)


def test_doctor_lists_the_display_tools_as_optional(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from rc64 import toolchain  # noqa: PLC0415

    def probe(name: str) -> toolchain.ToolStatus:
        required = toolchain.TOOLS[name][0]
        if name in ("Xvfb", "xdotool"):
            return toolchain.ToolStatus(name, required, False, None, None)
        return toolchain.ToolStatus(name, required, True, f"/bin/{name}", "1.0")

    monkeypatch.setattr(toolchain, "probe", probe)
    main(["doctor"])
    lines = {ln.split()[0]: ln for ln in capsys.readouterr().out.splitlines()}
    assert "optional missing  (the probe's vice backend (a virtual display)" in lines["Xvfb"]
    assert "install xdotool" in lines["xdotool"]


# ---- the request file ------------------------------------------------------------------------


def test_a_step_that_cannot_run_is_saved_as_a_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(display, "missing", lambda: ["xdotool"])
    prg = tmp_path / "p.prg"
    prg.write_bytes(bytes.fromhex("01080b080a009e32303631000000") + bytes.fromhex("4c0d08"))
    ws = Workspace(tmp_path / "ws")
    ws.init(prg, "prg", 0x0801, [])
    st = tmp_path / "s.json"
    st.write_text(json.dumps({"base": {"kind": "post_boot"}, "overrides": []}))
    s = session.start(ws, st, "vice", "v")
    script = {"format": 1, "source": "cli", "events": [{"frame": 0, "joy2": ["fire"]}]}
    req = StepRequest(300, script, None, 20.0, {"watch": ["lives=$0C34"], "until": ["lives"]})
    with pytest.raises(session.ProbeError, match="xdotool missing") as exc:
        session.step(s, req)
    path = s.dir / "requests" / "0001.json"
    assert str(path) in str(exc.value)
    got = json.loads(path.read_text())
    assert got["step"] == 1 and got["backend"] == "vice" and "xdotool" in got["why"]
    assert json.loads((s.dir / "requests" / "0001-input.json").read_text()) == script
    assert got["command"].startswith(f"rc64 probe step v -w {ws.root} --frames 300 --input ")
    assert got["command"].endswith("--watch 'lives=$0C34' --until lives --time-limit 20")
    assert s.meta["steps"] == 0 and s.steps() == []  # nothing else of the session changed

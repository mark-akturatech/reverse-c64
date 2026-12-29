"""`rc64 trace --check`: what the installed emulator can record.

Two things are asked without starting it (`-version` and `-features` print and exit): the
version line, and whether `FEATURE_CPUMEMHISTORY` ("the memmap/chis feature in the monitor")
is compiled in. The rest needs the binary monitor, so the emulator is started with no program
and quit again: the version the monitor reports, whether the CPU history command answers
(VICE 3.10 or later), and the longest history the `MonitorChisLines` resource accepts.

Memmap is reported but not used: the binary monitor has no memmap command (manual chapter 13),
so the recorder computes reads and writes from the CPU history.
"""

from __future__ import annotations

import subprocess
from typing import Any

from rc64.trace.vice import capture
from rc64.trace.vice.capture import HISTORY_RESOURCE, MIN_HISTORY, CaptureError
from rc64.trace.vice.monitor import (
    HISTORY_REGS,
    Monitor,
    MonitorClosed,
    MonitorError,
    MonitorTimeout,
)

MEMMAP_FEATURE = "FEATURE_CPUMEMHISTORY"


def describe(exe: str) -> dict[str, Any]:
    """What the installed emulator says of itself without starting: its version line and
    whether the memmap and CPU history feature is compiled in (`-version` and `-features`
    print and exit)."""

    def said(arg: str) -> str:
        try:
            p = subprocess.run([exe, arg], capture_output=True, text=True, timeout=20, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise CaptureError(f"{exe} {arg}: {exc}") from exc
        return p.stdout + p.stderr

    version = next((ln.strip() for ln in said("-version").splitlines() if "VICE" in ln), "?")
    feature = None
    for ln in said("-features").splitlines():
        parts = ln.split()
        if len(parts) >= 2 and parts[0] == MEMMAP_FEATURE:
            feature = parts[1] == "yes"
    return {"version": version, "memmap": feature}


PROBE = (1 << 24, 1 << 22, 1 << 20, 1 << 18, 1 << 16, 1 << 14, MIN_HISTORY)


def check_monitor(mon: Monitor) -> dict[str, Any]:
    """Ask a running emulator its version and the longest CPU history it accepts (the sizes in
    `PROBE`, largest first; 0 when it takes none or has no such resource)."""
    version, svn = mon.info()
    accepted = 0
    for size in PROBE:
        try:
            mon.resource_set(HISTORY_RESOURCE, size)
            if mon.resource_get(HISTORY_RESOURCE) == size:
                accepted = size
                break
        except (MonitorClosed, MonitorTimeout):
            raise
        except MonitorError:
            continue
    ids = mon.registers_available()
    try:
        mon.history(1, {n: ids[n] for n in HISTORY_REGS})
        answers = True
    except (MonitorClosed, MonitorTimeout):
        raise
    except (MonitorError, KeyError):
        answers = False
    return {"monitor": version, "svn": svn, "history": accepted, "history_command": answers}


def check() -> list[str]:
    """The lines of `rc64 trace --check`. Starts the emulator with no program (real use only)
    and quits it."""
    exe = capture.find()
    said = describe(exe)
    port = capture.free_port()
    try:
        with capture.Session([*capture.command_line(exe, port), "-minimized"], port) as mon:
            got = check_monitor(mon)
    except MonitorError as exc:
        raise CaptureError(f"the binary monitor: {exc}") from exc
    return report(exe, said, got)


def report(exe: str, said: dict[str, Any], got: dict[str, Any]) -> list[str]:
    memmap = {True: "compiled in", False: "not compiled in", None: "not listed by -features"}
    lines = [
        f"emulator: {said['version']} at {exe}",
        f"binary monitor: VICE {got['monitor']}"
        + (f" (r{got['svn']})" if got["svn"] else "")
        + ", CPU history command "
        + ("answers" if got["history_command"] else "refused (VICE 3.10 or later is needed)"),
        f"CPU history: {got['history']:,} instructions accepted ({HISTORY_RESOURCE})"
        if got["history"]
        else f"CPU history: no size accepted ({HISTORY_RESOURCE})",
        f"memmap: {memmap[said['memmap']]} ({MEMMAP_FEATURE}); the binary monitor has no memmap "
        "command, so reads and writes are computed from the CPU history",
    ]
    ok = got["history_command"] and got["history"] >= MIN_HISTORY
    lines.append(
        "this emulator can record: `rc64 trace --backend vice`"
        if ok
        else "this emulator cannot record a run (the machine recorder still can)"
    )
    return lines

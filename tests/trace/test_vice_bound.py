"""The hidden display's two processes end with the process that started them, killed or not."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="prctl is Linux")

# a parent that starts a stand-in for Xvfb and one for VICE the way `Display` does
PARENT = """
import os, sys, tempfile, time
from rc64.trace.vice import capture, display
r, w = os.pipe()
a = display._spawn(["sleep", "300"], w)
b = capture.launch(["sleep", "300"], tempfile.TemporaryFile(), dict(os.environ))
print(a.pid, b.pid, flush=True)
time.sleep(300)
"""


def _what(pid: int) -> str | None:
    """The command of a process that runs, None for one that ended (or waits to be reaped)."""
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        return None if state in "ZX" else Path(f"/proc/{pid}/comm").read_text().strip()
    except (FileNotFoundError, ProcessLookupError):
        return None


def _until(pids: list[int], want: str | None) -> list[str | None]:
    end = time.monotonic() + 20
    while time.monotonic() < end and any(_what(p) != want for p in pids):
        time.sleep(0.05)
    return [_what(p) for p in pids]


@pytest.mark.parametrize("sig", [signal.SIGKILL, signal.SIGTERM])
def test_both_children_end_when_the_parent_is_killed(sig: signal.Signals) -> None:
    parent = subprocess.Popen([sys.executable, "-c", PARENT], stdout=subprocess.PIPE, text=True)
    pids: list[int] = []
    try:
        assert parent.stdout is not None
        pids = [int(n) for n in parent.stdout.readline().split()]
        assert _until(pids, "sleep") == ["sleep", "sleep"]  # (they became the programs)
        assert all(os.getsid(p) == p for p in pids)  # sessions of their own: no group ends them
        parent.send_signal(sig)
        parent.wait(timeout=10)
        assert _until(pids, None) == [None, None]
    finally:
        parent.kill()
        parent.wait()
        for p in pids:
            if _what(p) == "sleep":
                os.kill(p, signal.SIGKILL)

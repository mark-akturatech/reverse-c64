"""The process over a detached run: it starts the run again when the run died.

A run that ends says so (`ended` in its events), and one its owner stopped says that (`stop`). One
that did neither was killed: by memory, a crash, a shell that went away. It is started again, at
most `MOST` times for one start by the owner, and resumes where it stood. The run ends with this
process (`bound`), so stopping either stops both.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from rc64.fullrun import state
from rc64.trace.vice.bound import bound

MOST = 3
PAUSE = 30.0  # seconds before a new start: what killed the run may need a moment to pass
REFUSED = 2  # (the exit of a run that did not start: its input or options)


def asked_to_stop(root: Path) -> None:
    """The run's own polite end: said in its events, so nobody starts it again."""

    def stop(sig: int, _frame: Any) -> None:
        state.append(root, state.run_id(state.events(root)) or "", "-", "stop", signal=sig)
        raise SystemExit(128 + sig)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)


def run(
    root: Path,
    argv: list[str],
    start: Callable[..., Any] = subprocess.Popen,
    sleep: Callable[[float], None] = time.sleep,
    say: Callable[[str], None] = print,
) -> int:
    """`argv`: the rc64 arguments of the run. The last exit code."""
    child: list[Any] = []

    def pass_on(sig: int, _frame: Any) -> None:
        for c in child:
            c.send_signal(sig)

    old = {s: signal.signal(s, pass_on) for s in (signal.SIGTERM, signal.SIGINT)}
    try:
        for n in range(MOST + 1):
            seen = len(state.events(root))
            env = {**os.environ, state.RESTART: str(n)}
            p = start(bound([sys.executable, "-m", "rc64.cli", *argv]), env=env)
            child[:] = [p]
            code = int(p.wait())
            child.clear()
            new = state.events(root)[seen:]
            if state.over(new) is not None or code in (0, REFUSED) or not any(
                    e.get("event") == "run" for e in new):  # fmt: skip
                return code
            if n == MOST:
                break
            say(f"the run died (exit {code}); starting it again in {PAUSE:.0f} s "
                f"({n + 1} of {MOST})")  # fmt: skip
            sleep(PAUSE)
            if any(e.get("event") == "stop" for e in state.events(root)[seen:]):
                return code
    finally:
        for s, h in old.items():
            signal.signal(s, h)
    say(f"the run died {MOST + 1} times; not started again: rc64 pipeline status says where it "
        "stands")  # fmt: skip
    return code

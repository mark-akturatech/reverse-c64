"""One heavy analysis at a time for the whole runs of this user.

A large program's analysis can take 10 GB and many cores. A whole run is sequential, but its
sessions' agents run rc64 commands side by side, and two runs may be going at once. `rc64
pipeline run` puts the lock file's path in `RC64_RUN_QUEUE`, which every command under it
inherits; `profile`, `analyze` and `trace` then take the lock and hold it until they end. The
lock is the kernel's (`flock`), so a killed holder never leaves it taken. Without the variable
(a command typed by hand, the tests) nothing queues.
"""

from __future__ import annotations

import fcntl
import os
import sys
from pathlib import Path
from typing import IO

ENV = "RC64_RUN_QUEUE"
HELD = "RC64_RUN_QUEUE_HELD"
HEAVY = ("profile", "analyze", "trace")
_held: list[IO[str]] = []


def default() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "rc64" / "analysis.lock"


def open_queue() -> None:
    """Everything this process starts queues its heavy analyses."""
    os.environ.setdefault(ENV, str(default()))


def take(command: str | None) -> None:
    """Wait for the turn when `command` is heavy and runs under a whole run."""
    path = os.environ.get(ENV)
    if command not in HEAVY or not path or os.environ.get(HELD):
        return
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fh = p.open("a+", encoding="utf-8")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.seek(0)
        print(f"rc64 {command}: waiting for its turn ({fh.read().strip() or 'another analysis'})",
              file=sys.stderr, flush=True)  # fmt: skip
        fcntl.flock(fh, fcntl.LOCK_EX)
    fh.seek(0)
    fh.truncate()
    fh.write(f"rc64 {command} (pid {os.getpid()})")
    fh.flush()
    _held.append(fh)  # (held until this process ends)
    os.environ[HELD] = "1"  # what it starts itself does not queue behind it

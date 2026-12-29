"""The single-writer lock on semantics.json: `rc64 set` and `rc64 propose` hold it for the whole
read, check and write. POSIX `flock` on `.rc64/semantics.lock`; a second writer waits up to the
timeout and then fails without writing."""

from __future__ import annotations

import fcntl
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from rc64.store.workspace import Workspace

TIMEOUT = 10.0


class LockTimeout(RuntimeError):
    pass


@contextmanager
def locked(ws: Workspace, timeout: float = TIMEOUT) -> Iterator[None]:
    ws.dir.mkdir(parents=True, exist_ok=True)
    with open(ws.semantics_lock_path, "a+") as fh:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise LockTimeout(
                        f"semantics.json is locked by another writer (waited {timeout:g} s)"
                    ) from None
                time.sleep(0.02)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def write(ws: Workspace, sem: dict[str, Any]) -> None:
    """Validate and write atomically; the first write through a tool marks the file v2."""
    out = {"_version": 2, **{k: v for k, v in sem.items() if k != "_version"}}
    ws.write_json(ws.semantics_path, out, "semantics")

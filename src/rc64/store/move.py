"""A workspace moved to another directory (`rc64 workspace move`): the run's events, its log, the
batches and the assembler's debug file name it by its absolute path, and follow it."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

LOCKS = ("run/lock", "ai/batch/lock")
TEXT = {".json", ".jsonl", ".log", ".md", ".asm", ".dbg", ".vs", ".sym", ".txt", ".dot"}


class MoveError(RuntimeError):
    """The workspace stays where it is."""


def held(root: Path) -> str | None:
    """Who works in the workspace now."""
    from rc64.ai import batch  # noqa: PLC0415

    for name in LOCKS:
        lock = batch.Lock(root)
        lock.path = root / ".rc64" / name
        try:
            with lock:
                pass
        except batch.BatchError as exc:
            return str(exc)
    return None


def _follow(root: Path, old: str, new: str) -> int:
    """`old` as `new` in every text file and link under `root`; how many changed."""
    n = 0
    a, b = old.encode(), new.encode()
    for d, dirs, files in os.walk(root):
        for f in [*dirs, *files]:
            p = Path(d) / f
            if p.is_symlink():
                to = os.readlink(p)
                if to == old or to.startswith(old + "/"):
                    p.unlink()
                    p.symlink_to(new + to[len(old) :])
                    n += 1
            elif p.is_file() and (p.suffix in TEXT):
                body = p.read_bytes()
                if a not in body:
                    continue
                # (only the directory itself: `/x/frogger-old` is another one)
                parts = body.split(a)
                out = parts[0]
                for part in parts[1:]:
                    inside = not part[:1] or not (part[:1].isalnum() or part[:1] in b"-_.")
                    out += (b if inside else a) + part
                if out != body:
                    mode, when = p.stat().st_mode, p.stat()
                    p.write_bytes(out)
                    os.chmod(p, mode)
                    os.utime(p, ns=(when.st_atime_ns, when.st_mtime_ns))
                    n += 1
    return n


def move(source: Path, dest: Path) -> int:
    """Move the workspace `source` to `dest`; the number of files that followed."""
    old, new = source.resolve(), dest.resolve()
    if not (old / ".rc64" / "project.json").is_file():
        raise MoveError(f"{source} is no workspace")
    if new.exists():
        raise MoveError(f"{dest} is there already")
    if new.is_relative_to(old):
        raise MoveError(f"{dest} lies in the workspace itself")
    who = held(old)
    if who:
        raise MoveError(who)
    new.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(old), str(new))
    return _follow(new, str(old), str(new))

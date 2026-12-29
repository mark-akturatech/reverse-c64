"""Packet files and pending answers.

A packet is one text (its key covers all of it); a packet larger than one `Read` of an agent is
written as numbered part files cut at lines, so every part fits a read and nothing is left out.
A pending marker beside an answer file says which packet key an agent was asked about, so an
answer an interrupted batch left behind is recorded instead of asked again. Check packets
(second, blind, predict) are written in a sealed directory outside the workspace.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

# what one `Read` of an agent takes comfortably (its limit is in tokens; listings run about three
# characters a token): a size to fit a reader, never a cap on the packet
READ_CHARS = 60_000
PENDING = "pending.json"
SEALED_ENV = "RC64_SEALED_DIR"


def split(text: str, size: int = READ_CHARS) -> list[str]:
    """The text in parts of at most `size` characters, cut after a newline (a longer line is a
    part of its own). Joined, the parts are the text."""
    parts: list[str] = []
    cur: list[str] = []
    n = 0
    for line in text.splitlines(keepends=True):
        if cur and n + len(line) > size:
            parts.append("".join(cur))
            cur, n = [], 0
        cur.append(line)
        n += len(line)
    if cur or not parts:
        parts.append("".join(cur))
    return parts


def part_path(path: Path, i: int) -> Path:
    """`packet.txt`, `packet.2.txt`, `packet.3.txt`, ..."""
    return path if i == 0 else path.with_name(f"{path.stem}.{i + 1}{path.suffix}")


def write_parts(path: Path, text: str, size: int = READ_CHARS) -> list[Path]:
    """Write the text as part files (removing parts a longer earlier packet left); the paths in
    reading order. Each part but the last ends with a line naming the next."""
    parts = split(text, size)
    path.parent.mkdir(parents=True, exist_ok=True)
    out = []
    for i, body in enumerate(parts):
        p = part_path(path, i)
        if i + 1 < len(parts):
            nxt = part_path(path, i + 1).name
            body += f"\n[part {i + 1} of {len(parts)}; continued in {nxt}]\n"
        p.write_text(body, encoding="utf-8")
        out.append(p)
    i = len(parts)
    while part_path(path, i).exists():
        part_path(path, i).unlink()
        i += 1
    return out


def mark_pending(answer: Path, key: str, at: str) -> None:
    """The agent about to be asked answers `key` in `answer` (written when a packet says ask)."""
    answer.parent.mkdir(parents=True, exist_ok=True)
    (answer.parent / f"{answer.stem}.{PENDING}").write_text(
        json.dumps({"key": key, "answer_file": str(answer), "at": at}), encoding="utf-8"
    )


def names_routine(rid: str) -> Callable[[dict[str, Any]], bool]:
    return lambda a: a.get("routine") == rid


def names_all(field: str, item: str, subjects: Iterable[str]) -> Callable[[dict[str, Any]], bool]:
    """Whether an answer's `field` (a list of records) has one `item` for each of `subjects` and
    for nothing else: a group's cells or objects."""
    want = {str(s).removeprefix("d:") for s in subjects}

    def test(a: dict[str, Any]) -> bool:
        rows = a.get(field)
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            return False
        return {str(r.get(item)).removeprefix("d:") for r in rows} == want

    return test


def pending_answer(answer: Path, key: str, names: Callable[[dict[str, Any]], bool]) -> Path | None:
    """An answer file written after the pending marker for `key`, parsable and naming its subject
    (`names`): an answer an interrupted session left behind (record it, do not ask again)."""
    marker = answer.parent / f"{answer.stem}.{PENDING}"
    try:
        m = json.loads(marker.read_text(encoding="utf-8"))
        if m.get("key") != key or answer.stat().st_mtime < marker.stat().st_mtime:
            return None
        a = json.loads(answer.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return answer if isinstance(a, dict) and names(a) else None


def clear_pending(answer: Path) -> None:
    (answer.parent / f"{answer.stem}.{PENDING}").unlink(missing_ok=True)


def sealed_root() -> Path:
    return Path(os.environ.get(SEALED_ENV) or tempfile.gettempdir()) / "rc64-sealed"


def sealed_dir(key: str, meta: dict[str, Any]) -> Path:
    """A directory outside the workspace for one check packet: the packet, `meta.json` (the
    workspace, routine and check, for the hooks) and the agent's answer, nothing else."""
    d = sealed_root() / key.split(":")[-1][:24]
    d.mkdir(parents=True, exist_ok=True)
    (d / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return d


def sealed_meta(path: Path) -> dict[str, Any] | None:
    """The meta of the sealed directory a file is in, if it is in one."""
    try:
        rel = path.resolve().relative_to(sealed_root().resolve())
    except ValueError:
        return None
    m = sealed_root() / rel.parts[0] / "meta.json" if rel.parts else None
    try:
        return dict(json.loads(m.read_text(encoding="utf-8"))) if m else None
    except (OSError, ValueError):
        return None


def same_question(path: str | Path, key: str) -> None:
    """Refuse an answer an agent gave in the sealed directory of another question: the packet
    (or the code that builds it) changed since the agent read it, so the answer is not one to
    `key`. An answer file outside a sealed directory says nothing about its question."""
    from rc64.ai.answers import AnswerError  # noqa: PLC0415

    asked = (sealed_meta(Path(path)) or {}).get("key")
    if asked and asked != key:
        raise AnswerError(f"{path} answers {asked}, but the question is now {key}: "
                          "ask the agent again on today's packet")  # fmt: skip

"""Write a rendered tree and its manifest, and tell whether the tree on disk still matches.

`build/manifest.json` lists every file a build wrote with its SHA-256 and kind (`source` for
what the assembler reads, `asset` and `doc` for the rest) and one digest over the source files.
A later build removes the files the previous manifest listed and it no longer writes, and
touches nothing else. `rc64 verify` records the digest of the tree it assembled, so editing a
rendered file reopens the gate.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

NAME = "manifest.json"
ORIG = "build/orig"  # the orig (audit) tree, with its manifest and line map at its own root
LEGACY = ("unprocessed/u_*.asm", "unprocessed/ram_*.asm")  # written before there was a manifest


@dataclass
class Written:
    files: list[Path] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    digest: str = ""


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def digest_of(entries: list[dict[str, Any]]) -> str:
    """One digest over the source files: their paths and hashes, in path order."""
    h = hashlib.sha256()
    for e in sorted(entries, key=lambda e: e["path"]):
        if e["kind"] == "source":
            h.update(f"{e['path']}\0{e['sha256']}\n".encode())
    return h.hexdigest()


def load(root: Path, meta: Path | None = None) -> dict[str, Any] | None:
    p = (meta or root / "build") / NAME
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text())
    except ValueError:
        return None
    return data if isinstance(data, dict) and isinstance(data.get("files"), list) else None


Blobs = dict[str, tuple[bytes, str, dict[str, Any]]]


def source_blobs(binaries: dict[str, bytes]) -> Blobs:
    return {path: (data, "source", {}) for path, data in binaries.items()}


def write(
    root: Path,
    texts: dict[str, list[str]],
    blobs: Blobs,
    linemap: list[dict[str, Any]],
    meta: Path | None = None,
) -> Written:
    """Write `texts` (source lines per path) and `blobs` (path -> bytes, kind, extra manifest
    fields), then the manifest and the line map (in `meta`, default `root/build`). Files of the
    previous manifest that are not written now are removed."""
    meta = meta or root / "build"
    prev = load(root, meta)
    entries: list[dict[str, Any]] = []
    out = Written()
    todo: list[tuple[str, bytes, str, dict[str, Any]]] = [
        (path, ("\n".join(lines) + "\n").encode(), "source", {}) for path, lines in texts.items()
    ]
    todo += [(path, data, kind, extra) for path, (data, kind, extra) in blobs.items()]
    for path, data, kind, extra in sorted(todo, key=lambda t: t[0]):
        p = root / path
        p.parent.mkdir(parents=True, exist_ok=True)
        if not p.is_file() or p.read_bytes() != data:
            p.write_bytes(data)
        out.files.append(p)
        entries.append({"path": path, "sha256": _sha(data), "kind": kind, **extra})
    now = {e["path"] for e in entries}
    stale = [f["path"] for f in prev["files"] if f["path"] not in now] if prev else []
    if prev is None:
        stale = [
            str(p.relative_to(root)) for pat in LEGACY for p in root.glob(pat)
            if str(p.relative_to(root)) not in now
        ]  # fmt: skip
    for path in sorted(stale):
        p = root / path
        if p.is_file():
            p.unlink()
            out.removed.append(path)
            if p.parent != root and not any(p.parent.iterdir()):
                p.parent.rmdir()
    out.digest = digest_of(entries)
    meta.mkdir(parents=True, exist_ok=True)
    (meta / NAME).write_text(json.dumps({"digest": out.digest, "files": entries}, indent=1) + "\n")
    (meta / "linemap.json").write_text(json.dumps(linemap, indent=0) + "\n")
    return out


def current(root: Path, meta: Path | None = None) -> tuple[str | None, list[str]]:
    """(digest of the source files as they are on disk now, paths that differ from the
    manifest or are missing). (None, []) when there is no manifest."""
    man = load(root, meta)
    if man is None:
        return None, []
    entries, changed = [], []
    for f in man["files"]:
        p = root / f["path"]
        sha = _sha(p.read_bytes()) if p.is_file() else "missing"
        if sha != f["sha256"]:
            changed.append(f["path"])
        entries.append({**f, "sha256": sha})
    return digest_of(entries), changed

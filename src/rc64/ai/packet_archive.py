"""The keyed packet texts answers were asked on.

The answer store keeps keys, not texts; the triage of a moved answer needs the text the answer
was asked on. `record`, `write` and a carry save the keyed text under its key in the workspace,
`.rc64/ai/packets/<hex>.txt.gz`. `RC64_AI_PACKETS` names more archives to read (`:`-separated):
another workspace's packet directory, or a capture log (JSON lines
of `key` and `packet`), so a bench round can triage against the texts of the tree before the
change. Nothing here calls a model or writes facts.
"""

from __future__ import annotations

import gzip
import json
import os
from functools import lru_cache
from pathlib import Path

from rc64.ai.answers import KEY


def archive_dir(ws_root: Path) -> Path:
    return ws_root / ".rc64" / "ai" / "packets"


def _file(d: Path, key: str) -> Path:
    return d / f"{key.removeprefix('sha256:')}.txt.gz"


def save(ws_root: Path, key: str, text: str) -> None:
    """Keep `text` under `key` (once: the key is the text's hash)."""
    if not KEY.match(key):
        return
    p = _file(archive_dir(ws_root), key)
    if p.is_file():
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_bytes(gzip.compress(text.encode("utf-8"), mtime=0))
    tmp.replace(p)


@lru_cache(maxsize=8)
def _log(path: str, mtime: float) -> dict[str, str]:
    out: dict[str, str] = {}
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                e = json.loads(line)
                out.setdefault(str(e["key"]), str(e["packet"]))
    return out


def load(ws_root: Path | None, key: str) -> str | None:
    """The keyed text of `key`: the workspace's archive, then each `RC64_AI_PACKETS` source."""
    dirs = [archive_dir(ws_root)] if ws_root is not None else []
    extra = [Path(x) for x in (os.environ.get("RC64_AI_PACKETS") or "").split(":") if x]
    for d in dirs + [x for x in extra if x.is_dir()]:
        p = _file(d, key)
        if p.is_file():
            return gzip.decompress(p.read_bytes()).decode("utf-8")
    for f in extra:
        if f.is_file():
            got = _log(str(f), f.stat().st_mtime).get(key)
            if got is not None:
                return got
    return None

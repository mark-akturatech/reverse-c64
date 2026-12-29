"""The analysis cache: what `state_propagation` computed in earlier runs, so a rerun is cheap.

Opt-in: only `rc64 analyze --cache` reads or writes it; a run without it touches nothing here.

A rerun (warm start) replays the whole fixpoint from round 1, exactly as a cold run does; the
cache only lets `state_propagation` keep an earlier computation of a routine instead of redoing
it, and only when every question that computation asked gets the same answer again (sweep.py).
So a warm run writes the records a cold run would, whatever changed in between (a directive, a
semantic, a proposal). The cache holds no records.

It is keyed by the input's SHA-256, the rc64 version and the hash of rc64's own source, and the
settings that change results; any mismatch is a cold run.
`rc64 init --force` deletes it with the rest of `.rc64/`. The file is a pickle written by rc64
itself into the workspace; a workspace from someone else should be analysed without `--cache`.
"""

from __future__ import annotations

import functools
import hashlib
import pickle
import zlib
from pathlib import Path
from typing import Any

from rc64 import __version__

ARTIFACT = "propagation_memo"  # the store artifact sweep.py keeps its computations in
FILE = Path("cache") / "propagation.pickle"
FORMAT = 2  # zlib-compressed pickle (the states compress about 40 to 1)
RESULT_SETTINGS = ("contexts", "visits", "load")  # settings that change what the analysis computes


@functools.cache
def source_hash() -> str:
    """rc64's own code: a change to any pass invalidates every kept computation."""
    root = Path(__file__).resolve().parents[1]
    h = hashlib.sha256()
    for p in sorted(root.rglob("*.py")):
        h.update(str(p.relative_to(root)).encode())
        h.update(p.read_bytes())
    return h.hexdigest()


def key(input_sha256: str, settings: dict[str, Any]) -> dict[str, Any]:
    return {
        "format": FORMAT,
        "input": input_sha256,
        "rc64": __version__,
        "source": source_hash(),
        "settings": {k: settings.get(k) for k in RESULT_SETTINGS},
    }


def load(rc64_dir: Path, want: dict[str, Any]) -> tuple[Any, str]:
    """The kept computations and `warm start`, or None and why the run is cold."""
    p = rc64_dir / FILE
    if not p.is_file():
        return None, "cold run: no cache"
    try:
        # rc64's own file in the user's workspace
        got = pickle.loads(zlib.decompress(p.read_bytes()))  # noqa: S301
    except (OSError, zlib.error, pickle.UnpicklingError, EOFError, AttributeError, ImportError):
        return None, "cold run: unreadable cache"
    have = got.get("key", {}) if isinstance(got, dict) else {}
    for part, why in (
        ("format", "cache format changed"),
        ("input", "input changed"),
        ("rc64", "rc64 changed"),
        ("source", "rc64 changed"),
        ("settings", "settings changed"),
    ):
        if have.get(part) != want[part]:
            return None, f"cold run: {why}"
    return got.get("memo"), "warm start: kept results of the previous run"


def save(rc64_dir: Path, k: dict[str, Any], memo: Any) -> None:
    p = rc64_dir / FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    blob = pickle.dumps({"key": k, "memo": memo}, protocol=pickle.HIGHEST_PROTOCOL)
    tmp.write_bytes(zlib.compress(blob, 6))
    tmp.replace(p)


def drop(rc64_dir: Path) -> None:
    (rc64_dir / FILE).unlink(missing_ok=True)

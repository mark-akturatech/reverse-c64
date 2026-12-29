"""Sandbox replays for the splitters: run routines of the program on the concrete core and
keep what they read and wrote, byte by byte.

`split_music` plays a known player to check a template against what the player really reads;
`split_packed` runs a depacker to see where its source ends. A replay is a function of the
image, the routines run and the values set, so it is kept in an artifact under that key: the
splitters run again every round, the replay once.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

from rc64.analyze.base import StoreView
from rc64.analyze.util import image
from rc64.trace.sandbox import Sandbox, SandboxError

ARTIFACT = "split_replays"


@dataclass
class Replay:
    exit: str  # `returned` when every call came back, else why the run stopped
    detail: str = ""
    calls: int = 0
    steps: int = 0
    reads: dict[int, set[int]] = field(default_factory=dict)  # address -> reading sites
    writes: dict[int, set[int]] = field(default_factory=dict)  # address -> writing sites
    last_pc: int = 0

    @property
    def ok(self) -> bool:
        return self.exit == "returned"


def replay(
    view: StoreView,
    calls: list[tuple[int, int]],
    sets: dict[str, int] | None = None,
    max_steps: int = 1_000_000,
) -> Replay:
    """Run each `(routine, times)` in turn on one machine, seeded from the first routine's
    entry context with `sets` on top. `max_steps` bounds the whole replay."""
    img = image(view)
    digest = view.artifacts.get("split_replay_image")
    if digest is None:
        digest = hashlib.sha1(bytes(img.data)).hexdigest()
        view.artifacts["split_replay_image"] = digest
    key = (digest, tuple(calls), tuple(sorted((sets or {}).items())), max_steps)
    cache = view.artifacts.setdefault(ARTIFACT, {})
    if key in cache:
        return cache[key]  # type: ignore[no-any-return]
    out = Replay("returned")
    try:
        box = Sandbox(view, img, max_steps)
        box.seed(calls[0][0], None, dict(sets or {}))
    except (SandboxError, IndexError) as exc:
        cache[key] = Replay("not_run", str(exc))
        return cache[key]  # type: ignore[no-any-return]
    m = box.m
    plain = m.read

    def read(addr: int) -> int:
        if not m.quiet:
            out.reads.setdefault(addr & 0xFFFF, set()).add(m.site)
        return plain(addr)

    m.read = read  # type: ignore[method-assign]
    left = max_steps
    for routine, times in calls:
        for _ in range(times):
            box.max_steps = left
            run = box.call(routine, [])
            out.calls += 1
            out.steps += run.steps
            left -= run.steps
            out.last_pc = run.pc
            if run.exit != "returned":
                out.exit, out.detail = run.exit, run.detail
                break
        if not out.ok:
            break
    out.writes = {a: set(sites) for a, (_b, _v, sites) in m.log.writes.items()}
    cache[key] = out
    return out

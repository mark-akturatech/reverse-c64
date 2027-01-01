"""The origins runs of a workspace, `.rc64/origins.json`: which image bytes
the addresses the program used came from, and which bytes it ran, read or wrote, over all scripts
it was run with. `rc64 analyze` reads it (`address_bytes`)."""

from __future__ import annotations

import dataclasses
import hashlib
import json
from collections import Counter
from collections.abc import Callable
from multiprocessing import current_process, get_context
from pathlib import Path
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.relocate import resolve
from rc64.trace import recorder
from rc64.trace.inputs import Script
from rc64.trace.origins import Tracer
from rc64.trace.shown import STAYS, Span

FORMAT = 1
METHOD = 4  # how the tracer tells an address (4: a mask is none); more: trace again
NAME = "origins.json"
JOBS = 4  # scripts run side by side


def spans(cells: set[int]) -> list[list[str]]:
    out: list[list[int]] = []
    for a in sorted(cells):
        if out and out[-1][1] == a:
            out[-1][1] = a + 1
        else:
            out.append([a, a + 1])
    return [[hx(s), hx(e)] for s, e in out]


def widest(shown: Counter[Span], ran: set[int]) -> list[list[str]]:
    """The areas the VIC read, one per start and kind: the longest of those shown for `STAYS`
    looks. One shown for less is taken too, unless code ran there: then it was no picture."""
    out: dict[tuple[int, str], tuple[bool, int]] = {}
    for (s, e, what), n in shown.items():
        if n >= STAYS or ran.isdisjoint(range(s, e)):
            out[s, what] = max((n >= STAYS, e), out.get((s, what), (False, 0)))
    return [[hx(s), hx(e), what] for (s, what), (_, e) in sorted(out.items())]


def cells(rows: list[list[str]]) -> set[int]:
    return {a for s, e in rows for a in range(parse_hex(s), _end(e))}


def _end(e: str) -> int:
    return parse_hex(e) or 0x10000


def spread[T, R](do: Callable[[T], R], jobs: list[T]) -> list[R]:
    """Each job in a process of its own, a few at a time, in order."""
    if len(jobs) < 2 or current_process().daemon:
        return [do(j) for j in jobs]
    with get_context("fork").Pool(min(JOBS, len(jobs)), maxtasksperchild=1) as pool:
        return pool.map(do, jobs, chunksize=1)


def _one(job: tuple[bytes, str, dict[str, bytes], str, Script, int]) -> dict[str, Any]:
    data, fmt, rom, name, script, frames = job
    m = recorder.start(Tracer, data, fmt, rom, script)
    reason, pc, detail = m.run_frames(frames)
    return {
        "run": {"script": name, "frames": min(m.frame, frames), "stop": reason, "pc": hx(pc),
                **({"detail": detail} if detail else {})},
        "uses": m.uses, "compares": m.compares, "shown": m.shown,
        "steps": m.again,
        "ran": set().union(*(ph.exec for ph in m.trace.phases)),
        "touched": set().union(*(ph.read | ph.write for ph in m.trace.phases)),
    }  # fmt: skip


def run(
    data: bytes,
    fmt: str,
    rom: dict[str, bytes],
    scripts: list[tuple[str, Script]],
    frames: int,
    inside: Callable[[int], bool],
    read: Callable[[int], int],
    said: Callable[[str], None] = lambda _s: None,
) -> dict[str, Any]:
    """Every script run once from the start; the addresses used, joined."""
    uses: dict[Any, Any] = {}
    compares: dict[Any, Any] = {}
    runs, ran, touched, shown = [], set[int](), set[int](), Counter[Span]()
    steps: set[int] = set()
    for one in spread(_one, [(data, fmt, rom, name, script, frames) for name, script in scripts]):
        runs.append(one["run"])
        said(f"{runs[-1]['script']}: {runs[-1]['frames']} frames, {runs[-1]['stop']}")
        for key, u in one["uses"].items():
            old = uses.get(key)
            if old is None:
                uses[key] = u
            else:
                old.bases |= u.bases
                old.first, old.last = min(old.first, u.first), max(old.last, u.last)
                old.count += u.count
        compares.update(one["compares"])
        shown += one["shown"]
        steps |= one["steps"]
        ran |= one["ran"]
        touched |= one["touched"]
    told = [dataclasses.replace(u, lo=u.lo - steps, hi=u.hi - steps) for u in uses.values()]
    got = resolve.pairs([u for u in told if u.lo or u.hi], read, inside)
    pushed = {u.site for u in uses.values() if u.kind == "return"}  # (`rts` goes one further)
    ends = []
    for c, h in resolve.compared(compares.values(), got.halves):
        (at,) = c.right if h.at in c.left else c.left
        page = read(at) - (h.target >> 8)
        if h.half == "hi" and at == c.site + 1 and 0 < page <= 0x40:
            ends.append({"at": hx(at), "target": hx(h.target), "plus": page << 8})
    return {
        "format": FORMAT,
        "runs": runs,
        "pairs": [
            {"lo": hx(lo) if lo >= 0 else None, "hi": hx(hi), "target": hx(t),
             "sites": [hx(s) for s in sorted(sites)],
             "last": hx(got.last[lo, hi, t]),
             **({"pushed": True} if sites <= pushed else {})}
            for (lo, hi, t), sites in sorted(got.pairs.items())
        ],
        "ends": sorted({e["at"]: e for e in ends}.values(), key=lambda e: str(e["at"])),
        "unresolved": sorted({hx(u.site) for u in got.unresolved}),
        "ran": spans(ran),
        "touched": spans(touched),
        "shown": widest(shown, ran),
    }  # fmt: skip


def save(path: Path, got: dict[str, Any], sha: str) -> None:
    path.write_text(json.dumps({**got, "input_sha256": sha}, indent=1) + "\n")


def load(path: Path | str | None) -> dict[str, Any] | None:
    if path is None or not Path(path).is_file():
        return None
    got: dict[str, Any] = json.loads(Path(path).read_text())
    return got if got.get("format") == FORMAT else None


def of(ctx: Any) -> dict[str, Any] | None:
    """The runs of an analysis, or None when there are none or they are another input's."""
    got = load(ctx.origins)
    if got is None or got["input_sha256"] != hashlib.sha256(ctx.input_bytes).hexdigest():
        return None
    return got

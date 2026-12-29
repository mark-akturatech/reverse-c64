"""The `run_profile` pass: the workspace's profile (`rc64 profile`, `rc64.trace.profile`)
mapped onto the routines.

- one `run_profile` per routine (`run_profile:r:$XXXX`): per script whether it ran, its first
  frame, the frames it was active in, its calls (its entry reached by a `JSR`, an interrupt, a
  `BRK`, or a `JMP`, `JMP (ind)` or untracked `RTS`/`RTI` from outside its blocks) and the
  executions of its own instruction starts; then what its own sites wrote and what it wrote
  with its callees (its `calls` and `tail_calls`, transitively), over all scripts. A shared
  tail counts as run, and its writes as written, for every routine that shares it;
- one `profile_run` per script (`profile_run:<script>`): frames asked and run, the stop, the
  instructions, and the executed starts no routine holds;
- one `run_picture` per saved picture (`run_picture:<script>:<frame>`): its frame, why it was
  taken, the display mode, its file and the routines that ran after the picture before it, up
  to and including its frame.

Screen, colour RAM and bitmap cells print as rectangles: one per run of consecutive rows
written, with the lowest and highest column and the cell count. Everything is `inferred`
(the timed machine is not a C64: a simulated run proves nothing) and no other pass reads these
records. With no profile nothing is written; a profile of another input is an
`unknown.run_profile`.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.util import hx, parse_hex
from rc64.store.records import Record
from rc64.trace import profile_store

CALL_KINDS = frozenset({"jsr", "irq", "brk"})  # a call whatever the site
CELLS = ("screen", "colour", "bitmap")
SETTLE = "profile this input again (`rc64 profile`) or drop the profile (`rc64 profile --drop`)"


def rectangles(cells: Iterable[int], width: int = 40) -> list[list[int]]:
    """[first row, last row, first column, last column, cells] per run of consecutive rows."""
    rows: dict[int, list[int]] = {}
    n: dict[int, int] = {}
    for c in set(cells):
        r, col = divmod(c, width)
        span = rows.setdefault(r, [col, col])
        span[0], span[1] = min(span[0], col), max(span[1], col)
        n[r] = n.get(r, 0) + 1
    out: list[list[int]] = []
    for r in sorted(rows):
        lo, hi = rows[r]
        if out and out[-1][1] == r - 1:
            last = out[-1]
            last[1], last[2], last[3] = r, min(last[2], lo), max(last[3], hi)
            last[4] += n[r]
        else:
            out.append([r, r, lo, hi, n[r]])
    return out


def _merge(ranges: Iterable[list[int]]) -> list[list[int]]:
    out: list[list[int]] = []
    for a, b in sorted(ranges):
        if out and a <= out[-1][1] + 1:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def _spans(addrs: list[int], gap: int = 3) -> list[list[str]]:
    """Address ranges of sorted instruction starts (a gap of at most `gap` joins them)."""
    out: list[list[int]] = []
    for a in addrs:
        if out and a - out[-1][1] <= gap:
            out[-1][1] = a
        else:
            out.append([a, a])
    return [[hx(a), hx(b)] for a, b in out]


class _Writes:
    """What a set of sites wrote, joined."""

    def __init__(self) -> None:
        self.sets: dict[str, set[Any]] = {}
        self.via_rom = False

    def add(self, w: dict[str, Any]) -> None:
        for k, v in w.items():
            if k == "via_rom":
                self.via_rom = True
            elif k == "sprite":
                got = self.sets.setdefault("sprite", set())
                got.update((int(n), g) for n, gs in v.items() for g in gs)
            else:
                self.sets.setdefault(k, set()).update(v)

    def join(self, other: _Writes) -> None:
        for k, v in other.sets.items():
            self.sets.setdefault(k, set()).update(v)
        self.via_rom |= other.via_rom

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k in CELLS:
            if k in self.sets:
                out[k] = rectangles(self.sets[k])
        for k in ("sprite_pointer", "sprite_data"):
            if k in self.sets:
                out[k] = sorted(self.sets[k])
        if "sprite" in self.sets:
            spr: dict[str, list[str]] = {}
            for n, g in sorted(self.sets["sprite"]):
                spr.setdefault(str(n), []).append(g)
            out["sprite"] = spr
        for k in ("vic", "sid"):
            if k in self.sets:
                out[k] = sorted(self.sets[k])
        if self.via_rom:
            out["via_rom"] = True
        return out


class RunProfile(Pass):
    name = "run_profile"
    stage = "finish"
    needs = frozenset({"routine", "block"})
    produces = frozenset({"run_profile", "profile_run", "run_picture"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        if not ctx.profile_dir:
            return
        where = str(Path(ctx.profile_dir).name + "/" + profile_store.FILE)
        try:
            prof = profile_store.load(Path(ctx.profile_dir))
        except profile_store.ProfileError as exc:
            yield self.unknown("profile_file", where, str(exc), SETTLE, "inferred")
            return
        if prof is None:
            return
        sha = hashlib.sha256(ctx.input_bytes).hexdigest()
        if prof["input_sha256"] != sha:
            why = (
                f"{where} was recorded from an input with SHA-256 {prof['input_sha256'][:12]}..., "
                f"not this one ({sha[:12]}...)"
            )
            yield self.unknown("profile_input", where, why, SETTLE, "inferred")
            return
        yield from self._records(view, prof)

    def _records(self, view: StoreView, prof: dict[str, Any]) -> Iterable[Record]:
        blocks = {b.data["start"]: b.data for b in view.of("block")}
        routines = sorted(view.of("routine"), key=lambda r: parse_hex(r.data["entry"]))
        own: dict[int, list[str]] = {}  # instruction start -> routines whose blocks hold it
        held: dict[int, list[str]] = {}  # ... own or shared
        inside: dict[str, set[int]] = {}
        for r in routines:
            mine: set[int] = set()
            for b in r.data["blocks"]:
                for a in blocks.get(b, {}).get("ins", []):
                    own.setdefault(parse_hex(a), []).append(r.id)
                    mine.add(parse_hex(a))
            for b in r.data.get("shared", []):
                for a in blocks.get(b, {}).get("ins", []):
                    mine.add(parse_hex(a))
            for a in mine:
                held.setdefault(a, []).append(r.id)
            inside[r.id] = mine
        runs = prof["runs"]
        run_ids = [f"profile_run:{run['script']}" for run in runs]
        per: dict[str, dict[str, dict[str, Any]]] = {r.id: {} for r in routines}
        frames_of: dict[str, dict[str, list[list[int]]]] = {r.id: {} for r in routines}
        own_w: dict[str, _Writes] = {r.id: _Writes() for r in routines}
        entry_of = {parse_hex(r.data["entry"]): r.id for r in routines}
        for run, run_id in zip(runs, run_ids, strict=True):
            name = run["script"]
            spans: dict[str, list[list[int]]] = {}
            count: dict[str, int] = {}
            outside: list[int] = []
            for a_s, (n, _first, rs) in run["starts"].items():
                a = parse_hex(a_s)
                for rid in held.get(a, []):
                    spans.setdefault(rid, []).extend(rs)
                for rid in own.get(a, []):
                    count[rid] = count.get(rid, 0) + n
                if a not in held:
                    outside.append(a)
            calls: dict[str, int] = {}
            for site_s, target_s, kind, n in run["transfers"]:
                to = entry_of.get(parse_hex(target_s))
                if to is None:
                    continue
                if kind in CALL_KINDS or site_s == "rom" or parse_hex(site_s) not in inside[to]:
                    calls[to] = calls.get(to, 0) + n
            for site_s, w in run["writes"].items():
                if site_s == "rom":
                    continue
                for rid in held.get(parse_hex(site_s), []):
                    own_w[rid].add(w)
            for r in routines:
                fr = _merge(spans.get(r.id, []))
                frames_of[r.id][name] = fr
                per[r.id][name] = {
                    "ran": bool(fr),
                    "first_frame": fr[0][0] if fr else None,
                    "frames_active": sum(b - a + 1 for a, b in fr),
                    "calls": calls.get(r.id, 0),
                    "instructions": count.get(r.id, 0),
                }
            outside.sort()
            yield self.rec(
                "profile_run",
                run_id,
                "inferred",
                {
                    "script": name,
                    "input": run["events"].get("source", name),
                    "events": len(run["events"].get("events", [])),
                    "frames": run["frames"],
                    "ran": run["ran"],
                    "stop": run["stop"],
                    "instructions": run["instructions"],
                    "rom_instructions": run["rom_instructions"],
                    "phases": run["phases"],
                    "pictures": len(run["pictures"]),
                    "equal_pictures": run["equal"],
                    "outside": {"starts": len(outside), "ranges": _spans(outside)},
                    "machine": "rc64 timed machine",
                },
            )
            yield from self._pictures(run, run_id, routines, frames_of)
        callees = self._closure(routines)
        for r in routines:
            withc = _Writes()
            for c in callees[r.id]:
                withc.join(own_w[c])
            yield self.rec(
                "run_profile",
                f"run_profile:{r.id}",
                "inferred",
                {
                    "routine": r.id,
                    "scripts": per[r.id],
                    "writes": own_w[r.id].to_json(),
                    "writes_with_callees": withc.to_json(),
                },
                [r.id, *run_ids],
            )

    def _pictures(
        self,
        run: dict[str, Any],
        run_id: str,
        routines: list[Record],
        frames_of: dict[str, dict[str, list[list[int]]]],
    ) -> Iterable[Record]:
        name = run["script"]
        prev = -1
        for p in run["pictures"]:
            f = p["frame"]
            ran = [
                r.id for r in routines if any(a <= f and b > prev for a, b in frames_of[r.id][name])
            ]
            data: dict[str, Any] = {
                "script": name,
                "frame": f,
                "why": p["why"],
                "mode": p["mode"],
                "file": f".rc64/profile/{profile_store.PICTURES}/{p['file']}",
                "routines": ran,
            }
            if p.get("notes"):
                data["notes"] = p["notes"]
            yield self.rec("run_picture", f"run_picture:{name}:{f}", "inferred", data, [run_id])
            prev = f

    @staticmethod
    def _closure(routines: list[Record]) -> dict[str, list[str]]:
        """Each routine with every routine it calls or tail-calls, at any depth."""
        ids = {r.id for r in routines}
        direct = {
            r.id: [f"r:{c}" for c in [*r.data["calls"], *r.data["tail_calls"]] if f"r:{c}" in ids]
            for r in routines
        }
        out: dict[str, list[str]] = {}
        for rid in direct:
            seen = {rid}
            todo = list(direct[rid])
            while todo:
                c = todo.pop()
                if c not in seen:
                    seen.add(c)
                    todo += direct[c]
            out[rid] = sorted(seen)
        return out

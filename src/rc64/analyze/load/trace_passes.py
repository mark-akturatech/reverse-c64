"""The trace passes: what recorded runs saw, as records.

`rc64 trace` saves each run as a file under `.rc64/trace/`; these two load-stage passes are the
only readers. Every file is read once per analysis (the first pass to ask keeps the merged
runs as an artifact for the other), a file whose input SHA-256 is not this input's is skipped
and named in an open question, and the remaining runs are merged: each record names the runs
and phases behind it.

- `trace_coverage`: `trace_exec` (executed byte ranges, with the instruction starts in them;
  `starts_simulated` are the starts only a simulated run saw inside an observed range),
  `trace_access` (read and written ranges), `trace_patch` (bytes written that also executed,
  with the values and the writers);
- `trace_state`: `trace_value` (per executed range, the values each instruction started with),
  `trace_transfer` (an indirect transfer's site and targets), `trace_handler` (an interrupt
  entry's handler, vector, source and `$01`).

Authority follows the recorder: a record that an `observed` run (VICE) supports is `observed`,
one only `simulated` runs (the machine recorder) support is `inferred`. Ranges are cut where
the supporting runs and phases change, so dropping a run and analysing again leaves no record
that only it supported. With no trace file the passes write nothing.

What an `observed` record says is what the observed runs saw: where simulated runs supporting
the same record saw more (other values at an instruction, other targets of a transfer, another
`$01` at a handler's entry, other values stored into a patched byte), that is listed apart
under a `_simulated` key (`ins_simulated`, `targets_simulated`, `port_simulated` and
`sources_simulated`, a patch cell's `values_simulated` and `sites_simulated`), as
`starts_simulated` is for `trace_exec`: a record's authority is never read as theirs.
"""

from __future__ import annotations

import bisect
import hashlib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.util import hx
from rc64.store.records import Record, rid
from rc64.trace import tracefile
from rc64.trace.tracefile import Merged, Support, grouped, runs_of

ARTIFACT = "trace_runs"


@dataclass
class Runs:
    merged: Merged
    skipped: list[tuple[str, str, str]] = field(default_factory=list)  # (file, kind, why)
    # (the observed runs alone, the simulated runs alone) when there are both kinds
    split: tuple[Merged, Merged] | None = None


def runs(view: StoreView, ctx: RunContext) -> Runs:
    """The workspace's runs for this input, merged (read once per analysis)."""
    got: Runs | None = view.artifact(ARTIFACT)
    if got is not None:
        return got
    sha = hashlib.sha256(ctx.input_bytes).hexdigest()
    kept: list[tuple[str, tracefile.Trace]] = []
    skipped: list[tuple[str, str, str]] = []
    trace_dir = Path(ctx.trace_dir) if ctx.trace_dir else None
    for p in tracefile.files(trace_dir) if trace_dir is not None else []:
        try:
            tr = tracefile.load(p)
        except tracefile.TraceError as exc:
            skipped.append((p.name, "trace_file", str(exc)))
            continue
        if tr.input_sha256 != sha:
            skipped.append(
                (
                    p.name,
                    "trace_input",
                    f"{p.name} was recorded from an input with SHA-256 {tr.input_sha256[:12]}..., "
                    f"not this one ({sha[:12]}...)",
                )
            )
            continue
        kept.append((tracefile.run_name(p), tr))
    out = Runs(tracefile.merge(kept), skipped)
    kinds = {tr.evidence for _n, tr in kept}
    if len(kinds) > 1:
        out.split = (
            tracefile.merge((n, tr) for n, tr in kept if tr.evidence == "observed"),
            tracefile.merge((n, tr) for n, tr in kept if tr.evidence != "observed"),
        )
    view.artifacts[ARTIFACT] = out
    return out


def _auth(m: Merged, sup: Iterable[tuple[str, str]]) -> str:
    return "observed" if m.evidence(sup) == "observed" else "inferred"


def _about(m: Merged, sup: Support | set[tuple[str, str]]) -> dict[str, Any]:
    return {**runs_of(sup), "evidence": m.evidence(sup)}


class TraceCoverage(Pass):
    name = "trace_coverage"
    stage = "load"
    needs = frozenset({"image"})
    produces = frozenset({"trace_exec", "trace_access", "trace_patch"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        got = runs(view, ctx)
        for file, kind, why in got.skipped:
            settle = (
                "record the run again for this input (`rc64 trace`) or drop it "
                "(`rc64 trace --drop`)"
            )
            yield self.unknown(kind, file, why, settle, "observed")
        m = got.merged
        if not m.runs:
            return
        starts = sorted(m.starts)
        for s, e, sup in grouped(m.exec):
            # a byte an observed run executed can also be where only a simulated run started an
            # instruction (inside the observed one): such a start is listed apart, so that the
            # record's authority is never read as that start's
            ev = m.evidence(sup)
            mine: list[str] = []
            weak: list[str] = []
            for a in _within(starts, s, e):
                (mine if m.evidence(m.starts[a]) == ev else weak).append(hx(a))
            yield self.rec(
                "trace_exec",
                rid("trace_exec", s),
                _auth(m, sup),
                {
                    "start": hx(s),
                    "end": hx(e),
                    "bytes": e - s,
                    "starts": mine,
                    **({"starts_simulated": weak} if weak else {}),
                    **_about(m, sup),
                },
            )
        for access, by_addr in (("read", m.read), ("write", m.write)):
            for s, e, sup in grouped(by_addr):
                yield self.rec(
                    "trace_access",
                    rid("trace_access", access, s),
                    _auth(m, sup),
                    {
                        "access": access,
                        "start": hx(s),
                        "end": hx(e),
                        "bytes": e - s,
                        **_about(m, sup),
                    },
                )
        split = got.split
        for s, e, sup in grouped({a: sp for a, (_p, sp) in m.patches.items()}):
            obs = split is not None and m.evidence(sup) == "observed"
            cells = []
            for a in range(s, e):
                p = (split[0] if obs and split else m).patches[a][0]
                cell: dict[str, Any] = {
                    "addr": hx(a),
                    "values": p.values.to_json(),
                    "sites": [hx(x) for x in sorted(p.sites)],
                }
                if obs and split and a in split[1].patches:
                    q = split[1].patches[a][0]
                    if not _covers(p.values, q.values):
                        cell["values_simulated"] = q.values.to_json()
                    if q.sites - p.sites:
                        cell["sites_simulated"] = [hx(x) for x in sorted(q.sites - p.sites)]
                cells.append(cell)
            yield self.rec(
                "trace_patch",
                rid("trace_patch", s),
                _auth(m, sup),
                {"start": hx(s), "end": hx(e), "cells": cells, **_about(m, sup)},
            )


class TraceState(Pass):
    name = "trace_state"
    stage = "load"
    needs = frozenset({"image"})
    produces = frozenset({"trace_value", "trace_transfer", "trace_handler"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        got = runs(view, ctx)
        m, split = got.merged, got.split
        if not m.runs:
            return
        starts = sorted(m.values)
        for s, e, sup in grouped(m.exec):
            obs = split is not None and m.evidence(sup) == "observed"
            own = split[0].values if obs and split else m.values
            ins: dict[str, Any] = {}
            more: dict[str, Any] = {}
            for a in _within(starts, s, e):
                mine = own.get(a, {})
                if mine:
                    ins[hx(a)] = {r: v.to_json() for r, v in sorted(mine.items())}
                if obs and split:
                    extra = {
                        r: v.to_json()
                        for r, v in sorted(split[1].values.get(a, {}).items())
                        if r not in mine or not _covers(mine[r], v)
                    }
                    if extra:
                        more[hx(a)] = extra
            if ins or more:
                yield self.rec(
                    "trace_value",
                    rid("trace_value", s),
                    _auth(m, sup),
                    {
                        "start": hx(s),
                        "end": hx(e),
                        "ins": ins,
                        **({"ins_simulated": more} if more else {}),
                        **_about(m, sup),
                    },
                )
        for site, (t, tsup) in sorted(m.transfers.items()):
            obs = split is not None and m.evidence(tsup) == "observed"
            targets = split[0].transfers[site][0].targets if obs and split else t.targets
            extra_t = t.targets - targets
            yield self.rec(
                "trace_transfer",
                rid("trace_transfer", site),
                _auth(m, tsup),
                {
                    "site": hx(site),
                    "kind": t.kind,
                    **({"cell": hx(t.cell)} if t.cell is not None else {}),
                    "targets": [hx(x) for x in sorted(targets)],
                    **({"targets_simulated": [hx(x) for x in sorted(extra_t)]} if extra_t else {}),
                    **_about(m, tsup),
                },
            )
        for key, (h, hsup) in sorted(m.handlers.items()):
            handler, vector, via = key
            parts: list[int | str] = [handler, vector]
            if via >= 0:
                parts.append(via)
            obs = split is not None and m.evidence(hsup) == "observed"
            mine_h = split[0].handlers[key][0] if obs and split else h
            data: dict[str, Any] = {
                "handler": hx(handler),
                "vector": hx(vector),
                "via": hx(via) if via >= 0 else None,
                "sources": sorted(mine_h.sources),
                "port": mine_h.port.to_json(),
            }
            if obs and split and key in split[1].handlers:
                sh = split[1].handlers[key][0]
                if not _covers(mine_h.port, sh.port):
                    data["port_simulated"] = sh.port.to_json()
                if sh.sources - mine_h.sources:
                    data["sources_simulated"] = sorted(sh.sources - mine_h.sources)
            yield self.rec(
                "trace_handler",
                rid("trace_handler", *parts),
                _auth(m, hsup),
                {**data, **_about(m, hsup)},
            )


def _covers(mine: tracefile.Values, other: tracefile.Values) -> bool:
    """Whether `mine` already says everything `other` does (merging adds nothing)."""
    both = mine.copy()
    both.merge(other)
    return both == mine


def _within(sorted_addrs: list[int], s: int, e: int) -> Iterator[int]:
    i = bisect.bisect_left(sorted_addrs, s)
    while i < len(sorted_addrs) and sorted_addrs[i] < e:
        yield sorted_addrs[i]
        i += 1

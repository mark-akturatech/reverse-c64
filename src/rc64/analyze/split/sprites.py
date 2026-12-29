"""The `split_sprites` pass: sprite sets as frames of one stride, grouped by their tables.

A sprite region is a run of bytes a sink says are sprite shapes. Its stride comes, in order,
from the offset-table accessor that reads it (Archon's 54-byte frames), from a copy's length,
from the 64-byte grid when the VIC fetches the shapes itself, else 64 as a guess (`inferred`).
Touching sinks with one stride on one grid are one set: the entries of the tables that address
it become groups, never objects. A piece claim is made only where a run breaks
(another stride or grid right behind it) or where a table reaches a second, disjoint run.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.base import RunContext, StoreView
from rc64.analyze.split.common import (
    CPU_PAGES,
    Region,
    Row,
    Splitter,
    authority_of,
    code_bytes,
    groups,
    hex_rows,
    regions,
    row,
    span,
    splitter_types,
)
from rc64.analyze.util import parse_hex, program_mask, runs
from rc64.store.records import Record

GRID = 64


@dataclass
class Run:
    start: int
    end: int
    stride: int
    basis: str  # offset_table, copy, vic, guess
    sources: list[Record] = field(default_factory=list)
    cites: set[str] = field(default_factory=set)
    entries: list[tuple[int, str]] = field(default_factory=list)
    tables: set[str] = field(default_factory=set)
    conflict: bool = False  # two strides over the same bytes that neither divides


RANK = {"offset_table": 3, "copy": 2, "vic": 1, "guess": 0}


def _join(prev: Run, r: Run) -> None:
    prev.end = max(prev.end, r.end)
    prev.sources += r.sources
    prev.cites |= r.cites
    prev.tables |= r.tables
    prev.entries += r.entries
    prev.conflict |= r.conflict


def _overlap(prev: Run, r: Run) -> None:
    """`r` starts where `prev` does: one run over both. The frame stride is the smaller where one
    divides the other (a copy that moves several frames at once, the VIC showing one), else the
    one of the stronger basis, and the run is then only `inferred`. A guessed stride gives way
    to any evidence."""
    small, big = sorted((prev, r), key=lambda x: x.stride)
    if r.basis == "guess" or prev.basis == "guess":
        win = prev if r.basis == "guess" else r
    elif big.stride % small.stride == 0:
        win = small
    else:
        win = max((prev, r), key=lambda x: RANK[x.basis])
        prev.conflict = True
    prev.stride, prev.basis = win.stride, win.basis
    _join(prev, r)


class SplitSprites(Splitter):
    name = "split_sprites"
    family = "sprites"
    needs = frozenset({"sink", "accessor", "copy", "vic_layout_fact", "vic_sprite", "cand"})
    uses = frozenset({"dispatch_table", "pointer", "ins"})
    produces = splitter_types("sprites")

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        self.view = view
        mask = program_mask(view)
        code = code_bytes(view)
        shown = self._shown()
        found: list[Run] = []
        for s in sorted(view.of("sink"), key=lambda r: (span(r), r.id)):
            if s.data["kind"] != "sprites":
                continue
            stride, basis, cites, acc = self._stride(s)
            for cs, ce in runs(a for a in range(*span(s)) if mask[a] and a not in code):
                r = Run(cs, ce, stride, basis, [s], {s.id, *cites})
                if acc is not None:
                    r.tables |= set(acc.data.get("tables", []))
                    r.entries += [(parse_hex(e), acc.id) for e in acc.data.get("entries", [])]
                found.append(r)
        runs_: list[Run] = []
        for r in sorted(found, key=lambda r: (r.start, r.end)):
            prev = runs_[-1] if runs_ else None
            if prev is not None and r.start == prev.start:
                # sinks that start at one address: one run, never two records with one id (a
                # run starting inside another stays its own, as the layouts nest them)
                _overlap(prev, r)
            elif (
                prev is not None
                and prev.end == r.start
                and prev.stride == r.stride
                and (r.start - prev.start) % r.stride == 0
            ):
                _join(prev, r)
            else:
                runs_.append(r)
        self._pointer_entries(runs_)
        by_table: dict[str, int] = {}
        for r in runs_:
            for t in r.tables:
                by_table[t] = by_table.get(t, 0) + 1
        for i, r in enumerate(runs_):
            weak = r.basis == "guess" or r.conflict
            auth = authority_of(view, r.cites, *(["inferred"] if weak else []))
            mode, slots = self._mode(r, shown)
            rows = self._rows(r.end - r.start, r.stride, mode)
            yield self.split(
                r.start,
                r.end,
                "sprites",
                rows,
                auth,
                r.cites,
                groups(r.start, r.end, [e for e in r.entries if (e[0] - r.start) % r.stride == 0]),
                self._preview(r.stride, mode, slots),
                stride=r.stride,
                stride_basis=r.basis,
                whole=True if auth != "inferred" and self._one_sheet(r) else None,
            )
            prev = runs_[i - 1] if i else None
            if prev is not None and prev.end == r.start:
                # another stride or grid right behind the last run: the set ends there
                yield self.piece(r.start, r.end, "sprites", "run_break", auth, r.cites)
            elif any(by_table[t] > 1 for t in r.tables):
                # one table reaches several disjoint runs: each is a set of its own
                yield self.piece(
                    r.start, r.end, "sprites", "pointer_entry", auth, {*r.cites, *r.tables}
                )
        taken = [(r.start, r.end) for r in runs_]
        # a stored set (off the grid) has its own frame origin: it is never joined with a
        # grid guess that overlaps it
        for c in sorted(view.of("cand"), key=lambda r: (span(r), r.id)):
            if c.data["kind"] != "sprites" or not (c.data.get("params") or {}).get("stored"):
                continue
            cs, ce = span(c)
            if cs < CPU_PAGES or any(s < ce and cs < e for s, e in taken):
                continue
            if all(mask[a] and a not in code for a in range(cs, ce)):
                taken.append((cs, ce))
                yield from self._guess(Region(cs, ce, "sprites", [c]))
        for g in regions(view, [], ["sprites"]):
            if any(s < g.end and g.start < e for s, e in taken):
                continue
            yield from self._guess(g)

    # evidence --------------------------------------------------------------------------------

    def _stride(self, sink: Record) -> tuple[int, str, list[str], Record | None]:
        """The frame stride of one sprite sink, its basis, and what says so."""
        s, e = span(sink)
        accs = [
            a
            for a in (self.view.get(i) for i in sink.supports if i.startswith("acc:"))
            if a is not None
        ]
        for a in accs:
            if a.data.get("size_evidence") == "offset_table" and a.data.get("stride"):
                return int(a.data["stride"]), "offset_table", [a.id], a
        for c in (self.view.get(i) for i in sink.supports if i.startswith("copy:")):
            if c is None:
                continue
            n = int(c.data["len"])
            if n in (GRID - 1, GRID):
                return GRID, "copy", [c.id], None
            if n > GRID and n % GRID == 0:
                return GRID, "copy", [c.id], None  # (several shapes at once)
            if 3 <= n < GRID and (e - s) % n == 0:
                return n, "copy", [c.id], None
        if "sprite_pointer" in sink.data["evidence"]:
            return GRID, "vic", [], None
        return GRID, "guess", [], None

    def _one_sheet(self, r: Run) -> bool:
        """The frames of the run are moved by copies of one frame each, to sprite blocks in one
        row: a sheet that is copied shape by shape."""
        ids = sorted({i for s in r.sources for i in s.supports if i.startswith("copy:")})
        to: dict[int, int] = {}
        for c in (self.view.get(i) for i in ids):
            if (
                c is not None
                and int(c.data["len"]) == r.stride
                and not parse_hex(c.data["dst"]) % GRID
            ):
                to[span(c)[0]] = parse_hex(c.data["dst"])
        at = range(r.start, r.end, r.stride)
        steps = {to[b] - to[a] for a, b in zip(at, at[1:], strict=False) if a in to and b in to}
        return len(at) > 1 and set(at) == set(to) and len(steps) == 1

    def _pointer_entries(self, runs_: list[Run]) -> None:
        """Pointer writers and word tables that name a frame of a run add group starts."""
        for p in self.view.of("pointer"):
            for w in p.data.get("writers", []):
                a = parse_hex(w["target"])
                for r in runs_:
                    if r.start <= a < r.end:
                        r.entries.append((a, p.id))

    def _shown(self) -> dict[int, list[Record]]:
        """Shape start -> the `vic_sprite` records that display it."""
        out: dict[int, list[Record]] = {}
        for v in self.view.of("vic_sprite"):
            for shape in v.data.get("shapes") or []:
                out.setdefault(parse_hex(shape), []).append(v)
        return out

    def _mode(self, r: Run, shown: dict[int, list[Record]]) -> tuple[str, list[int]]:
        """`hires` or `multicolour` when every sprite that shows a frame of the run agrees
        (`$D01C` at the pointer store), else `unknown`; and the slots that show it."""
        recs = [v for a in range(r.start, r.end, GRID) for v in shown.get(a, [])]
        flags = {v.data.get("multicolour") for v in recs}
        slots = sorted({int(v.data["slot"]) for v in recs})
        for v in recs:
            r.cites.add(v.id)
        if flags == {True}:
            return "multicolour", slots
        if flags == {False}:
            return "hires", slots
        return "unknown", slots

    # records ---------------------------------------------------------------------------------

    @staticmethod
    def _rows(n: int, stride: int, mode: str) -> list[Row]:
        out = [row(stride, n // stride, "sprite", mode=mode)] if n >= stride else []
        rest = n % stride
        if rest == stride - 1 and stride == GRID:
            # the 64th byte of a shape is never shown: a last frame may stop one short
            out.append(row(rest, 1, "sprite", mode=mode))
        else:
            out += hex_rows(rest)
        return out

    @staticmethod
    def _preview(stride: int, mode: str, slots: list[int]) -> dict[str, Any]:
        p: dict[str, Any] = {"generator": "sprites", "stride": stride, "mode": mode}
        if slots:
            p["slots"] = slots
        return p

    def _guess(self, g: Region) -> Iterable[Record]:
        """Detector shapes: 64-byte blocks nothing reads, described as guessed frames."""
        if g.size < GRID:
            return
        yield self.split(
            g.start,
            g.end,
            "sprites",
            self._rows(g.size, GRID, "unknown"),
            "inferred",
            g.ids,
            [],
            self._preview(GRID, "unknown", []),
            stride=GRID,
            stride_basis="guess",
        )

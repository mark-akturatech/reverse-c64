"""What every splitter shares: the record contract, regions by kind, grids, groups and rows.

A splitter for family F writes `piece.F` records (boundary claims `resolve` cuts at when they
are derived) and `split.F` records (the rows and groups of one evidence region, which the
`layouts` pass clips to the final objects). It reads evidence only: a splitter that read
`object` would feed its own claims back to itself. The kind of every record is the kind of the
evidence it splits; a splitter never decides one.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, ClassVar

from rc64.analyze.base import Pass, StoreView
from rc64.analyze.util import hx, parse_hex, program_mask, runs
from rc64.store.records import Record, weakest

FAMILIES = ("sprites", "text", "charset", "tables", "music", "screen", "bitmap", "packed")
PIECE_TYPES = frozenset(f"piece.{f}" for f in FAMILIES)
SPLIT_TYPES = frozenset(f"split.{f}" for f in FAMILIES)
BASES = frozenset(
    {
        "pointer_entry",
        "accessor_base",
        "stream_target",
        "vic_window",
        "template",
        "run_break",
        "depacker",
    }
)
# bases whose piece is itself the evidence for its kind (the others split what a sink, copy
# or layout already gave a kind)
KIND_BASES = frozenset({"template", "depacker", "vic_window"})
FORMATS = ("hex", "decimal", "binary", "text", "sprite", "glyph", "tile", "word", "address")

Row = dict[str, Any]


def row(size: int, repeat: int = 1, fmt: str = "hex", **extra: Any) -> Row:
    """One layout row: `repeat` units of `size` bytes in one format. None extras are dropped."""
    assert size > 0 and repeat > 0 and fmt in FORMATS, (size, repeat, fmt)
    out: Row = {"bytes": size, "repeat": repeat, "format": fmt}
    out.update({k: v for k, v in extra.items() if v is not None})
    return out


def fold(rows: Iterable[Row]) -> list[Row]:
    """Consecutive rows that differ only in `repeat` become one row."""
    out: list[Row] = []
    for r in rows:
        same = out and {k: v for k, v in out[-1].items() if k != "repeat"} == {
            k: v for k, v in r.items() if k != "repeat"
        }
        if same:
            out[-1] = {**out[-1], "repeat": out[-1]["repeat"] + r["repeat"]}
        else:
            out.append(dict(r))
    return out


def size_of(rows: Iterable[Row]) -> int:
    return sum(int(r["bytes"]) * int(r["repeat"]) for r in rows)


def hex_rows(n: int, width: int = 16, **extra: Any) -> list[Row]:
    """`n` bytes as hex rows of up to `width`."""
    out = [row(width, n // width, **extra)] if n >= width else []
    if n % width:
        out.append(row(n % width, **extra))
    return out


def framed(n: int, stride: int, fmt: str, **extra: Any) -> list[Row]:
    """`n` bytes as whole units of `stride` in `fmt`, the remainder as hex rows."""
    out = [row(stride, n // stride, fmt, **extra)] if n >= stride else []
    return out + hex_rows(n % stride)


@dataclass
class Region:
    """One contiguous run of bytes of one kind, with the records that say so."""

    start: int
    end: int
    kind: str
    sources: list[Record] = field(default_factory=list)

    @property
    def authority(self) -> str:
        return weakest(*(s.authority for s in self.sources)) if self.sources else "inferred"

    @property
    def ids(self) -> list[str]:
        return sorted({s.id for s in self.sources})

    @property
    def size(self) -> int:
        return self.end - self.start

    def starts(self) -> list[int]:
        """The proven starts inside the run: where each derived source begins."""
        return sorted(
            {
                s
                for s in (span(r)[0] for r in self.sources if r.authority != "inferred")
                if self.start <= s < self.end
            }
        )


def span(r: Record) -> tuple[int, int]:
    """The byte range an evidence record claims (a copy claims its source)."""
    d = r.data
    if r.type == "copy":
        return parse_hex(d["src"]), parse_hex(d["src_end"])
    return parse_hex(d["start"]), parse_hex(d["end"])


def code_bytes(view: StoreView) -> set[int]:
    """Bytes of proven instructions (where they are stored): no data row may cover them."""
    out: set[int] = set()
    for r in view.of("ins"):
        if r.authority != "inferred":
            a = parse_hex(r.data.get("stored_at") or r.data["addr"])
            out.update(range(a, a + int(r.data["len"])))
    return out


CPU_PAGES = 0x0200  # the zero page and the stack: no detector guess starts below


def regions(
    view: StoreView, kinds: Sequence[str], cand_kinds: Sequence[str] = (), merge: bool = True
) -> list[Region]:
    """The runs of the given kinds: first from sinks (each sink is a region; touching ones of
    one kind join into a run when `merge`), then from detector candidates on the bytes no sink
    run covers, above the zero page and the stack. Runs are clipped to program bytes that are not
    proven code."""
    mask = program_mask(view)
    code = code_bytes(view)

    def clip(s: int, e: int) -> list[tuple[int, int]]:
        return list(runs(a for a in range(s, e) if mask[a] and a not in code))

    out: list[Region] = []
    taken: set[int] = set()
    for kind in kinds:
        spans = sorted(
            ((*span(r), r) for r in view.of("sink") if r.data["kind"] == kind),
            key=lambda t: (t[0], t[1], t[2].id),
        )
        cur: Region | None = None
        for s, e, r in spans:
            if cur is not None and s <= cur.end and (merge or s < cur.end):
                cur.end = max(cur.end, e)
                cur.sources.append(r)
                continue
            cur = Region(s, e, kind, [r])
            out.append(cur)
    hard: list[Region] = []
    for reg in out:
        for s, e in clip(reg.start, reg.end):
            srcs = [r for r in reg.sources if span(r)[0] < e and s < span(r)[1]]
            hard.append(Region(s, e, reg.kind, srcs))
            taken.update(range(s, e))
    soft: list[Region] = []
    for kind in cand_kinds:
        cur = None
        for r in sorted(view.of("cand"), key=lambda r: (span(r), r.id)):
            if r.data["kind"] != kind:
                continue
            s, e = span(r)
            # (a detector shape in the CPU's own pages, the zero page and the stack, is
            # chance: the CPU changes those bytes all the time)
            s = max(s, CPU_PAGES)
            for cs, ce in runs(a for a in range(s, e) if a not in taken and a not in code):
                if cur is not None and cs <= cur.end:
                    cur.end = max(cur.end, ce)
                    cur.sources.append(r)
                    continue
                cur = Region(cs, ce, kind, [r])
                soft.append(cur)
    return sorted(hard + soft, key=lambda g: (g.start, g.end, g.kind))


def record_stride(view: StoreView, acc: Record) -> int | None:
    """The record size of a table read in records: its offset-table stride, else the one step
    between the values of the pointer its reads go through, when they start at its first byte."""
    if acc.data.get("size_evidence") == "offset_table" and acc.data.get("stride"):
        return int(acc.data["stride"])
    s, e = span(acc)
    for site in acc.data.get("sites", []):
        x = view.get(f"xref:{site}")
        cells = x.data.get("pointer_cells") if x is not None else None
        p = view.get(f"pointer:{cells[0]}") if cells else None
        if p is None or not p.data.get("values_known"):
            continue
        vals = sorted(v for v in (parse_hex(t) for t in p.data["values"]) if s <= v < e)
        steps = {b - a for a, b in zip(vals, vals[1:], strict=False)}
        if len(vals) >= 2 and vals[0] == s and len(steps) == 1 and (e - s) % min(steps) == 0:
            return steps.pop()
    return None


def on_grid(a: int, start: int, stride: int) -> bool:
    return a >= start and (a - start) % stride == 0


def groups(start: int, end: int, entries: Iterable[tuple[int, str]]) -> list[dict[str, Any]]:
    """Group starts inside one run: each entry opens a group that runs to the next entry
    or to the end of the run. `entries` are (address, id of the table or record naming it)."""
    by: dict[int, set[str]] = {}
    for a, rid in entries:
        if start <= a < end:
            by.setdefault(a, set()).add(rid)
    marks = sorted(by)
    return [
        {
            "start": hx(a),
            "end": hx(marks[i + 1] if i + 1 < len(marks) else end),
            "by": sorted(by[a]),
        }
        for i, a in enumerate(marks)
    ]


def authority_of(view: StoreView, ids: Iterable[str], *more: str) -> str:
    """The weakest authority among the records a claim rests on (missing ids do not count)."""
    auths = [r.authority for r in (view.get(i) for i in ids) if r is not None]
    auths += list(more)
    return "inferred" if "inferred" in auths else "derived"


class Splitter(Pass):
    """Base of the eight splitters. `family` names the record pair; `ins` is always a feedback
    input, since every region is clipped to bytes that are not proven code."""

    family: ClassVar[str] = ""
    stage = "analysis"

    def piece(
        self,
        start: int,
        end: int,
        kind: str,
        basis: str,
        authority: str,
        supports: Iterable[str],
        **extra: Any,
    ) -> Record:
        assert basis in BASES, basis
        data = {"start": hx(start), "end": hx(end), "kind": kind, "basis": basis}
        data.update({k: v for k, v in extra.items() if v is not None})
        return self.rec(
            f"piece.{self.family}", f"piece.{self.family}:{hx(start)}", authority, data, supports
        )

    def split(
        self,
        start: int,
        end: int,
        kind: str,
        rows: list[Row],
        authority: str,
        supports: Iterable[str],
        groups: list[dict[str, Any]] | None = None,
        preview: dict[str, Any] | None = None,
        **extra: Any,
    ) -> Record:
        rows = fold(rows)
        assert size_of(rows) == end - start, (self.family, hx(start), size_of(rows), end - start)
        data: dict[str, Any] = {
            "start": hx(start),
            "end": hx(end),
            "kind": kind,
            "rows": rows,
            "groups": groups or [],
        }
        if preview:
            data["preview"] = preview
        data.update({k: v for k, v in extra.items() if v is not None})
        return self.rec(
            f"split.{self.family}", f"split.{self.family}:{hx(start)}", authority, data, supports
        )


def splitter_types(family: str) -> frozenset[str]:
    return frozenset({f"piece.{family}", f"split.{family}"})

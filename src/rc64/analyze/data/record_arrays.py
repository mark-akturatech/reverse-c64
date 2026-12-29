"""Interleaved record arrays (run-hardening 5a.1): several neighbouring bases indexed by the same
few values, all multiples of one stride (`lda $3215,x` and `lda $3218,x` with X = 0, 7, 14): one
array of `count` records of `stride` bytes, each base one field of it.

Each access range is a list of single bytes the same distance apart; bases less than a stride
apart whose accesses step the same way are the fields of one array, starting at the lowest. The
first record's bytes keep an object per field (a base names its field for every entry); the later
records are one object (`later_records`, used by `resolve`), unless something else starts an
access inside them (`whole`: false). A count that only says the index wraps at 256 is a ceiling
(`count_max`): how many records there are is then not known, and nothing is joined.
Strides under 3 are left to the word tables. Derived: the index values are.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.data.io_view import IO, IO_END
from rc64.analyze.resolve_claims import Cand
from rc64.analyze.util import hx, parse_hex
from rc64.store.records import Record

MIN_STRIDE = 3
# a record's number in a name: no field's (it is read in every record)
ENTRY = re.compile(r"(?:^|_)(?:\d|one|two|three|four|first|second|third|fourth)(?:_|$)")


def steps(ranges: list[list[str]]) -> tuple[int, int, int] | None:
    """(first byte, stride, count) of single-byte ranges one fixed distance apart."""
    if len(ranges) < 2:
        return None
    at = [parse_hex(a) for a, _e in ranges]
    if any(parse_hex(e) - a != 1 for a, (_a, e) in zip(at, ranges, strict=True)):
        return None
    gaps = {b - a for a, b in zip(at, at[1:], strict=False)}
    if len(gaps) != 1 or (s := gaps.pop()) < MIN_STRIDE:
        return None
    return at[0], s, len(at)


def n_fields(r: dict[str, Any]) -> int:
    return len(r["fields"])


def arrays(view: StoreView) -> list[dict[str, Any]]:
    """The arrays, by address: base, end, stride, count, fields (offset and sites), whole."""
    fields: dict[tuple[int, int], dict[int, list[str]]] = {}
    starts: dict[int, set[str]] = {}  # (where any access starts -> its sites)
    for x in view.of("xref"):
        d = x.data
        if not d.get("ranges"):
            continue
        starts.setdefault(parse_hex(d["ranges"][0][0]), set()).add(d["site"])
        if d.get("mode") not in ("abx", "aby") or not d.get("bounded"):
            continue
        got = steps(d["ranges"])
        if got is None or IO <= got[0] < IO_END:
            continue
        fields.setdefault(got[1:], {}).setdefault(got[0], []).append(d["site"])
    for p in view.of("pointer"):
        if p.data.get("target"):
            starts.setdefault(parse_hex(p.data["target"]), set()).add(p.id)
    out = []
    for (stride, count), by in fields.items():
        left = sorted(by)
        while left:
            lo = left[0]
            mine = [a for a in left if a < lo + stride]
            left = left[len(mine) :]
            if len(mine) < 2:
                continue
            sites = {s for a in mine for s in by[a]}
            last = lo + stride * (count - 1) + mine[-1] - lo + 1
            end = min([lo + stride * count, *(a for a in starts if a >= last)])
            ceiling = stride * (count + 1) > 0x100
            inside = [a for a, who in starts.items() if lo + stride < a < end and who - sites]
            out.append({"base": lo, "end": end, "stride": stride, "count": count,
                        "fields": [{"at": a, "offset": a - lo, "sites": sorted(by[a])}
                                   for a in mine],
                        "count_max": ceiling, "whole": not inside and not ceiling})  # fmt: skip
    out.sort(key=lambda r: (r["base"], r["stride"]))
    # (two readings of the same bytes: the one with more fields stands)
    keep: list[dict[str, Any]] = []
    for r in out:
        if keep and r["base"] < keep[-1]["end"]:
            if n_fields(r) > n_fields(keep[-1]):
                keep[-1] = r
            continue
        keep.append(r)
    return keep


def later_records(
    view: StoreView, bounds: list[int], cands: list[Cand], free: set[int]
) -> tuple[list[int], list[Cand]]:
    """The proven boundaries and the claims with every array's later records as one extent: the
    array's own accesses to their fields cut nothing and claim nothing there."""
    for r in view.of("record_array"):
        d = r.data
        s, e = parse_hex(d["base"]) + int(d["stride"]), parse_hex(d["end"])
        if not d["whole"] or not free.issuperset(range(s, e)):
            continue
        cands = [c for c in cands if not (c.tier == 2 and s <= c.start and c.end <= e)]
        cands.append(Cand(s, e, "table", "data", 2, r.id, "record_array", r.authority, 12))
        bounds = sorted({*(b for b in bounds if not s < b < e), s, e})
    return bounds, cands


class RecordArrays(Pass):
    name = "record_arrays"
    needs = frozenset({"xref"})
    uses = frozenset({"pointer"})
    produces = frozenset({"record_array"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        for r in arrays(view):
            sites = sorted({s for f in r["fields"] for s in f["sites"]})
            yield self.rec(
                "record_array",
                f"record_array:{hx(r['base'])}",
                "derived",
                {
                    "base": hx(r["base"]),
                    "end": hx(r["end"]),
                    "stride": r["stride"],
                    "count": r["count"],
                    "fields": [{**f, "at": hx(f["at"])} for f in r["fields"]],
                    **({"count_max": True} if r["count_max"] else {}),
                    "whole": r["whole"],
                },
                [f"xref:{s}" for s in sites],
            )

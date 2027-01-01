"""Where a claim of data ends before its own record says so: the arbiter (`resolve_claims`) takes
the shorter span, and the record stays what the pass that wrote it saw.

A copy to a screen ends with the image the splitter proved; a copy to the SID with the chip's last
register, when a routine follows; and a size nobody proved (a table read with an index nothing
bounds, a shape the detectors guess) where the program enters code.
"""

from __future__ import annotations

from collections.abc import Callable

from rc64.analyze.base import StoreView
from rc64.analyze.util import hx, parse_hex

# the SID: its registers show again every 32 bytes, and a program can set the first 25 of them
SID, SID_END, SID_MIRROR, SID_WRITABLE = 0xD400, 0xD800, 32, 25
SPRITE = 64  # bytes of a shape: a run of shapes ends with a whole one
ROUTINE = 3  # instructions: a call into memory that is filled later meets one or two in its bytes
CALLERS = 2  # calls that prove a routine against a table's inferred size
ENTERED = frozenset({"handler", "dispatch", "program"})  # kinds of routine something leads to
GOES_ON = frozenset({"fallthrough", "branch"})  # edges that stay in the code they come from


def copy_ends(view: StoreView) -> dict[str, int]:
    """Where the source of a copy ends that moves whole pages to a screen: with the image the
    splitter proved, not with the last page (`split_screen`)."""
    return {
        i: parse_hex(p.data["end"])
        for p in view.of("piece.screen")
        if p.authority != "inferred"
        for i in p.supports
        if i == f"copy:{p.data['start']}>{i.rpartition('>')[2]}"
    }


def chip_ends(view: StoreView) -> dict[str, int]:
    """Where the data of a copy to the SID ends that runs on past the last register a program can
    set (`$D418`) into a routine: what lands behind it does nothing, so the routine's first bytes
    are code and no part of the table. The end holds for the copy, its reads and its sink."""
    entries = {parse_hex(r.data["entry"]) for r in view.of("routine")}
    ends: dict[str, int] = {}
    spans: dict[tuple[str, str], tuple[int, set[str]]] = {}
    for c in view.of("copy"):
        s, e, d = (parse_hex(c.data[k]) for k in ("src", "src_end", "dst"))
        cut = s + SID_WRITABLE - d % SID_MIRROR
        if SID <= d < SID_END and s < cut < e and cut in entries:
            ends[c.id] = cut
            spans[c.data["src"], c.data["src_end"]] = cut, set(c.data["sites"])
    for t in ("accessor", "sink") if spans else ():
        for r in view.of(t):
            cut, sites = spans.get((r.data["start"], r.data["end"]), (0, set()))
            if cut and (set(r.data.get("sites") or []) <= sites if t == "accessor"
                        else ends.keys() & set(r.supports)):  # fmt: skip
                ends[r.id] = cut
    return ends


def entered(view: StoreView) -> list[int]:
    """Where the program enters a routine: a call or a jump to it, a vector, a table. (One the
    search for islands found by its looks alone is a guess as well, and not here.)"""
    size = {b.data["start"]: len(b.data["ins"]) for b in view.of("block")}
    kinds = {r.data["entry"]: r.data.get("kind") for r in view.of("routine")
             if sum(size.get(b, 0) for b in r.data["blocks"]) >= ROUTINE}  # fmt: skip
    got = {e for e, k in kinds.items() if k in ENTERED}
    got.update(e.data["dst"] for e in view.of("edge")
               if e.data["kind"] not in GOES_ON and e.data["dst"] in kinds)  # fmt: skip
    return sorted(parse_hex(e) for e in got)


def _past_table(view: StoreView, first: Callable[[int, int], int | None]) -> dict[str, int]:
    """A table of words as long as its index could reach, that begins with the table a dispatch
    jumps through: behind the entries that were read, it ends at the first routine."""
    sizes = {r.data["lo"]: int(r.data["count"]) for r in view.of("dispatch_table")
             if r.data.get("words")}  # fmt: skip
    ends: dict[str, int] = {}
    for r in view.of("accessor"):
        n = sizes.get(r.data["start"])
        if r.data.get("kind") == "word_table" and n is not None:
            cut = first(parse_hex(r.data["start"]) + 2 * n, parse_hex(r.data["end"]))
            if cut is not None:
                ends[r.id] = cut
    return ends


def _past_counter(view: StoreView) -> dict[str, int]:
    """A table whose inferred size is its counter's, over a routine that is called from
    `CALLERS` places or more: the count is the program's for something else."""
    calls: dict[str, set[str]] = {}
    for c in view.of("edge"):
        if c.data["kind"] == "call":
            calls.setdefault(c.data["dst"], set()).add(c.data["src"])
    starts = {hx(a) for a in entered(view)}
    called = sorted(parse_hex(a) for a, src in calls.items()
                    if len(src) >= CALLERS and a in starts)  # fmt: skip
    ends = {}
    for r in view.of("accessor"):
        if r.authority == "inferred" and r.data.get("size_evidence") == "counter":
            s, e = parse_hex(r.data["start"]), parse_hex(r.data["end"])
            cut = next((a for a in called if s < a < e), None)
            if cut is not None:
                ends[r.id] = cut
    return ends


def guess_ends(view: StoreView) -> dict[str, int]:
    """The claims whose end is a guess and that run over the start of a routine: they end there
    (at their own start: nothing is left of them)."""
    starts = entered(view)

    def first(s: int, e: int) -> int | None:
        return next((a for a in starts if s <= a < e), None)

    ends: dict[str, int] = {}
    for r in view.of("accessor"):
        if r.authority == "inferred" and r.data.get("size_evidence") == "fallback":
            s, e = parse_hex(r.data["start"]), parse_hex(r.data["end"])
            cut = first(s + 1, e)  # (what is read at its first byte is data)
            if cut is not None:
                ends[r.id] = cut
    ends |= _past_table(view, first) | _past_counter(view)
    tables = dict(ends)
    for r in view.of("sink"):
        cuts = [tables[x] for x in r.supports if x in tables]
        if r.authority == "inferred" and cuts and parse_hex(r.data["start"]) < min(cuts):
            ends[r.id] = min(*cuts, parse_hex(r.data["end"]))
    for r in view.of("cand"):
        if any((r.data.get("params") or {}).get(k) for k in ("shown", "marked")):
            continue
        s, e = parse_hex(r.data["start"]), parse_hex(r.data["end"])
        cut = first(s, e)
        if cut is not None:
            ends[r.id] = cut - (cut - s) % SPRITE if r.data["kind"] == "sprites" else cut
    return ends


def all_ends(view: StoreView) -> dict[str, int]:
    return guess_ends(view) | copy_ends(view) | chip_ends(view)

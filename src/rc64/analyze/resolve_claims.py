"""The arbiter's candidates: every claim as a weighted span, and the rules that trim them.

`resolve` chooses among these. Tier 2 is derived evidence, tier 3 inferred evidence (islands,
fallback extents, inferred code, accepted proposals), tier 4 detector guesses.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from typing import Any, Protocol

from rc64.analyze.base import StoreView
from rc64.analyze.util import hx, parse_hex, runs
from rc64.store.records import Record

# tier 2: derived evidence; 3: inferred evidence (islands, fallback extents, inferred code);
# 4: detector guesses, which never beat an accessor extent or a sink however long they are
TIER_WEIGHT = {2: 100, 3: 10, 4: 2}
# an accepted proposal (tier "3p"): above inferred code and islands, since its citations were
# checked, and below derived evidence. Provisional value; the ordering is what matters.
PROPOSAL_WEIGHT = 40
# the SID: its registers show again every 32 bytes, and a program can set the first 25 of them
SID, SID_END, SID_MIRROR, SID_WRITABLE = 0xD400, 0xD800, 32, 25
# shapes a profile run showed: above a long guess from a layout that may never hold, below a
# proposal. Provisional value.
SHOWN_WEIGHT = 30


@dataclass
class Cand:
    start: int
    end: int
    kind: str
    cls: str  # 'data' or 'code'
    tier: int
    source: str  # supporting record id
    basis: str  # size evidence or rule
    authority: str
    specificity: int = 0
    stride: int | None = None
    beat: list[dict[str, str]] = field(default_factory=list)
    proposal: bool = False  # from an accepted `proposal_claim`
    cut_by: str | None = None  # the `split` claim that cut this piece

    @property
    def weight(self) -> int:
        per = PROPOSAL_WEIGHT if self.proposal else TIER_WEIGHT[self.tier]
        if self.basis == "shown":
            per = SHOWN_WEIGHT
        return per * (self.end - self.start) + self.specificity

    def piece(self, start: int, end: int) -> Cand:
        """This candidate cut down to `start`..`end`."""
        return Cand(
            start,
            end,
            self.kind,
            self.cls,
            self.tier,
            self.source,
            self.basis,
            self.authority,
            self.specificity,
            self.stride,
            proposal=self.proposal,
        )


def copy_parts(view: StoreView) -> set[str]:
    """The accessors that are parts of one copy: every site is the copy's own and it moves more
    than they read (one of the four pages of a screen image). The copy's range is the extent."""
    by_site: dict[str, list[Record]] = {}
    for c in view.of("copy"):
        if c.authority != "inferred":
            for x in c.data["sites"]:
                by_site.setdefault(x, []).append(c)
    out: set[str] = set()
    for a in view.of("accessor"):
        sites = set(a.data.get("sites") or [])
        s, e = parse_hex(a.data["start"]), parse_hex(a.data["end"])
        for c in by_site.get(min(sites), []) if sites else []:
            cs, ce = parse_hex(c.data["src"]), parse_hex(c.data["src_end"])
            if sites <= set(c.data["sites"]) and cs <= s and e <= ce and e - s < ce - cs:
                out.add(a.id)
    return out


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


def boundaries(view: StoreView) -> list[int]:
    """Proven starts no merge may cross: entries, accessor bases, copy ranges, table
    targets. A table of words is one object: the reads of its entries do not cut it."""
    out: set[int] = set()
    inside: set[int] = set()
    for r in view.of("dispatch_table"):
        if r.data.get("words"):
            s = parse_hex(r.data["lo"])
            inside.update(range(s + 1, s + 2 * int(r.data["count"])))
    parts = copy_parts(view)
    ends = copy_ends(view) | chip_ends(view)
    for r in view.of("accessor"):
        if r.authority != "inferred" and r.id not in parts:
            out.add(parse_hex(r.data["start"]))
            out.add(ends.get(r.id, parse_hex(r.data["end"])))
    for r in view.of("copy"):
        out.add(parse_hex(r.data["src"]))
        out.add(ends.get(r.id, parse_hex(r.data["src_end"])))
    for r in view.of("dispatch_table"):
        for k in ("lo",) if r.data.get("words") else ("lo", "hi"):
            if r.data.get(k):
                out.add(parse_hex(r.data[k]))
    for r in view.of("inline_arg_bytes"):
        out.add(parse_hex(r.data["start"]))
        out.add(parse_hex(r.data["end"]))
    return sorted(out - inside)


# kinds that say the bytes are addresses (a dispatch or pointer table): no sink overrides them
ADDRESS_KINDS = frozenset({"address_table", "word_table"})


def address_bytes(view: StoreView) -> set[int]:
    """The bytes of every table of addresses a pointer is loaded from (`pointer_tables`)."""
    out: set[int] = set()
    for r in view.of("accessor"):
        if r.data.get("kind") in ADDRESS_KINDS:
            out.update(range(parse_hex(r.data["start"]), parse_hex(r.data["end"])))
    for r in view.of("dispatch_table"):
        n, words = int(r.data["count"]), bool(r.data.get("words"))
        for k in ("lo",) if words else ("lo", "hi"):
            s = parse_hex(r.data[k])
            out.update(range(s, s + n * (2 if words else 1)))
    return out


def entry_reads(view: StoreView) -> list[tuple[int, int, set[str]]]:
    """Each table of words a dispatch reads: (start, end, the sites that load its entries)."""
    out = []
    for r in view.of("dispatch_table"):
        if r.data.get("words"):
            s = parse_hex(r.data["lo"])
            out.append((s, s + 2 * int(r.data["count"]), set(r.data.get("loads") or [])))
    return out


def candidates(view: StoreView, inferred_code: list[Record]) -> list[Cand]:
    out: list[Cand] = []
    tables = entry_reads(view)
    parts = copy_parts(view)
    ends = copy_ends(view) | chip_ends(view)
    for r in view.of("accessor"):
        if r.id in parts:
            continue
        a, e = parse_hex(r.data["start"]), parse_hex(r.data["end"])
        if any(
            s <= a and e <= t and r.data.get("sites") and set(r.data["sites"]) <= loads
            for s, t, loads in tables
        ):
            continue  # (an entry of a word table read by the table's own loads: the table)
        tier = 3 if r.authority == "inferred" else 2
        out.append(
            Cand(
                a,
                ends.get(r.id, e),
                r.data.get("kind") or "table",
                "data",
                tier,
                r.id,
                r.data["size_evidence"],
                r.authority,
                5,
                r.data.get("stride"),
            )
        )
    for r in view.of("copy"):
        out.append(
            Cand(
                parse_hex(r.data["src"]),
                ends.get(r.id, parse_hex(r.data["src_end"])),
                r.data.get("kind") or "copied",
                "data",
                2,
                r.id,
                "copy",
                r.authority,
                8,
            )
        )
    for r in view.of("dispatch_table"):
        n = int(r.data["count"])
        # a table of words is one span from its low bytes (the high bytes are inside it)
        for k in ("lo",) if r.data.get("words") else ("lo", "hi"):
            if r.data.get(k):
                s = parse_hex(r.data[k])
                out.append(
                    Cand(
                        s,
                        s + n * (2 if r.data.get("words") else 1),
                        "address_table",
                        "data",
                        2,
                        r.id,
                        "pointer_table",
                        r.authority,
                        9,
                    )
                )
    for r in view.of("inline_arg_bytes"):
        out.append(
            Cand(
                parse_hex(r.data["start"]),
                parse_hex(r.data["end"]),
                "inline_args",
                "data",
                2,
                r.id,
                "inline_args",
                r.authority,
                9,
            )
        )
    addresses = address_bytes(view)
    for r in view.of("sink"):
        if r.data["evidence"] == ["flow"] and parts & set(r.supports):
            continue  # (the copy's own sink says it of the whole run)
        # the VIC reads it (screen, charset, bitmap, sprite shape) or a value from it lands
        # in a register that fixes its kind: an extent as well as a kind. Bytes the program
        # loads into a pointer or jumps through are addresses, whatever window they lie in
        vic = any(str(e).startswith(("vic:", "sprite_pointer")) for e in r.data["evidence"])
        span = range(parse_hex(r.data["start"]), ends.get(r.id, parse_hex(r.data["end"])))
        for s, e in runs(a for a in span if a not in addresses):
            out.append(
                Cand(
                    s,
                    e,
                    r.data["kind"],
                    "data",
                    3 if r.authority == "inferred" else 2,
                    r.id,
                    "vic" if vic else "sink",
                    r.authority,
                    4 if vic else 6,
                )
            )
    for r in view.of("fill"):
        if not r.data.get("in_image"):
            continue
        out.append(
            Cand(
                parse_hex(r.data["start"]),
                parse_hex(r.data["end"]),
                "buffer",
                "data",
                2,
                r.id,
                "fill",
                r.authority,
                3,
            )
        )
    for r in view.of("stream_object"):
        out.append(
            Cand(
                parse_hex(r.data["start"]),
                parse_hex(r.data["end"]),
                r.data.get("kind", "command_stream"),
                "data",
                3 if r.authority == "inferred" else 2,
                r.id,
                "grammar",
                r.authority,
                9,
                r.data.get("stride"),
            )
        )
    for r in view.of("cand"):
        # (what a run showed, or the marker the sprite editors leave on every shape)
        shown = any((r.data.get("params") or {}).get(k) for k in ("shown", "marked"))
        out.append(
            Cand(
                parse_hex(r.data["start"]),
                parse_hex(r.data["end"]),
                r.data["kind"],
                "data",
                3 if shown else 4,
                r.id,
                "shown" if shown else "detector",
                "inferred",
                int(r.data.get("score", 0)),
                r.data.get("stride"),
            )
        )
    for r in view.of("island"):
        out.append(
            Cand(
                parse_hex(r.data["start"]),
                parse_hex(r.data["end"]),
                "island",
                "code",
                3,
                r.id,
                "island",
                "inferred",
                int(r.data.get("score", 0)),
            )
        )
    spans = [
        (
            parse_hex(i.data["stored_at"] if i.data.get("stored_at") else i.data["addr"]),
            int(i.data["len"]),
            i.id,
        )
        for i in inferred_code
    ]
    for s, e in runs(a + k for a, n, _ in spans for k in range(n)):
        sid = (
            next(rid for a, _n, rid in spans if a == s)
            if any(a == s for a, _n, _r in spans)
            else spans[0][2]
        )
        out.append(Cand(s, e, "inferred_code", "code", 3, sid, "walk", "inferred", 50))
    return out


def sinks(view: StoreView, with_ids: bool = False) -> list[Any]:
    """(start, end, kind) of every sink that is more than a guess (with its id: `with_ids`)."""
    ends = chip_ends(view)
    return sorted(
        (parse_hex(r.data["start"]), ends.get(r.id, parse_hex(r.data["end"])), r.data["kind"])
        + ((r.id,) if with_ids else ())
        for r in view.of("sink")
        if r.authority != "inferred"  # a guessed sink is a candidate, it names nothing else
    )


def proposal_candidates(view: StoreView) -> list[Cand]:
    """`data` and `extent` claims as tier-3 spans with the proposal weight (`merge`, `split`
    and `kind` act on the chosen objects instead)."""
    out: list[Cand] = []
    for r in view.of("proposal_claim"):
        d = r.data
        if d["command"] not in ("data", "extent"):
            continue
        out.append(
            Cand(
                parse_hex(d["start"]),
                parse_hex(d["end"]),
                d.get("kind") or "bytes",
                "data",
                3,
                r.id,
                "proposal",
                "inferred",
                7,
                d.get("stride"),
                proposal=True,
            )
        )
    return out


def proposals_yield(cands: list[Cand]) -> tuple[list[Cand], dict[str, list[Cand]]]:
    """A proposal never beats derived evidence, however long it is: it gives up the bytes any
    tier-2 claim covers, and what is left stays a candidate. Returns the candidates and, per
    tier-2 source, the proposal candidates that yielded to it (for its `beat`)."""
    hard = [c for c in cands if c.tier == 2]
    out = [c for c in cands if not c.proposal]
    lost: dict[str, list[Cand]] = {}
    for c in cands:
        if not c.proposal:
            continue
        cover: set[int] = set()
        for h in hard:
            lo, hi = max(h.start, c.start), min(h.end, c.end)
            if lo < hi:
                cover.update(range(lo, hi))
                lost.setdefault(h.source, []).append(c)
        if not cover:
            out.append(c)
            continue
        for s, e in runs(a for a in range(c.start, c.end) if a not in cover):
            if e - s >= 2:
                out.append(c.piece(s, e))
    return out, lost


class Records(Protocol):
    def of(self, rtype: str) -> list[Record]: ...


@dataclass(frozen=True)
class VicReach:
    """What the `vic_layout` records say the VIC-II can fetch: the selected banks, the ranges of
    them where it sees no RAM, and the CPU ranges it reads in their place."""

    banks: frozenset[int]
    zones: tuple[tuple[int, int, str], ...] = ()
    mapped: tuple[tuple[int, int], ...] = ()
    # guesses at graphics kept where the VIC does not read them (the program copies them)
    stored: frozenset[str] = frozenset()

    @staticmethod
    def of(view: Records) -> VicReach:
        zones, mapped = [], []
        for z in view.of("vic_exclusion"):
            s, e = parse_hex(z.data["start"]), parse_hex(z.data["end"])
            zones.append((s, e, z.data["reason"]))
            if z.data.get("maps_to"):
                m = parse_hex(z.data["maps_to"])
                mapped.append((m, m + e - s))
        banks = frozenset(parse_hex(b.data["bank"]) for b in view.of("vic_bank"))
        stored = frozenset(
            c.id for c in view.of("cand") if (c.data.get("params") or {}).get("stored")
        )
        return VicReach(banks, tuple(zones), tuple(sorted(set(mapped))), stored)

    def why_not(self, kind: str, start: int) -> str | None:
        """Why the VIC cannot fetch `kind` at `start`, None when it can."""
        align = {"sprites": 64, "charset": 0x800, "bitmap": 0x2000}[kind]
        if start % align:
            return f"the VIC reads {kind} only at {align}-byte boundaries"
        if any(s <= start < e for s, e in self.mapped):
            return None
        for s, e, reason in self.zones:
            if s <= start < e:
                return f"the VIC sees {reason} here"
        if self.banks and (start & 0xC000) not in self.banks:
            return "not in a selected VIC bank"
        return None


def vic_impossible(c: Cand, reach: VicReach) -> str | None:
    """Only where the VIC itself would read the bytes (a detector guess, a VIC-read sink); a
    copy's source can be anywhere."""
    if c.kind not in ("sprites", "charset", "bitmap") or c.basis not in ("detector", "vic"):
        return None
    if c.source in reach.stored:
        return None
    return reach.why_not(c.kind, c.start)


def overlap_kind(sinks: list[tuple[int, int, str]], s: int, e: int) -> str | None:
    """The kind of the sink that covers most of the bytes. Where several cover as much, one that
    speaks of these bytes alone (the 120 a copy brings to the screen) goes before a longer one
    that has them in it (the 768 another copy happens to bring along); a charset does not, since
    one register value points at both a character set and a bitmap."""
    over = [
        (min(se, e) - max(ss, s), s <= ss and se <= e and k != "charset", k)
        for ss, se, k in sinks
        if ss < e and s < se
    ]
    return max(over, key=lambda t: t[:2])[2] if over else None


def padding_yields(cands: list[Cand]) -> list[Cand]:
    """A padding guess gives up the bytes any other claim covers (a text terminator, the zero
    rows of a sprite): what is left of it, run by run, stays a candidate. So does a guessed VIC
    window (`window_yields`)."""
    cands = window_yields(cands)
    others = [c for c in cands if not (c.basis == "detector" and c.kind == "padding")]
    out = others[:]
    for c in cands:
        if c in others:
            continue
        cover = {a for o in others for a in range(max(o.start, c.start), min(o.end, c.end))}
        if not cover:
            out.append(c)
            continue
        for s, e in runs(a for a in range(c.start, c.end) if a not in cover):
            if e - s >= 2:
                out.append(Cand(s, e, c.kind, c.cls, c.tier, c.source, c.basis, c.authority, e - s))
    return out


def window_yields(cands: list[Cand]) -> list[Cand]:
    """A guessed VIC window (an area some pair of register values would show) gives up the bytes
    a claim about those bytes covers: sprites a routine copies from there, shapes a run showed."""
    said = [
        c
        for c in cands
        if c.cls == "data" and (c.basis in ("sink", "shown") or c.basis.startswith("split."))
    ]
    out: list[Cand] = []
    for c in cands:
        if c.basis != "vic" or c.tier != 3:
            out.append(c)
            continue
        cover = {
            a
            for o in said
            if o.kind != c.kind
            for a in range(max(o.start, c.start), min(o.end, c.end))
        }
        out += [c.piece(s, e) for s, e in runs(a for a in range(c.start, c.end) if a not in cover)]
    return out


def schedule(cands: list[Cand]) -> list[Cand]:
    """Weighted interval scheduling: the heaviest set of non-overlapping candidates.

    Ties go to the narrower candidate at the same start, then to the earlier source id.
    """
    if not cands:
        return []
    cs = sorted(cands, key=lambda c: (c.end, c.start, -c.weight, c.end - c.start, c.source))
    ends = [c.end for c in cs]
    best = [0] * (len(cs) + 1)
    take = [False] * len(cs)
    prev = [bisect.bisect_right(ends, c.start, 0, i) for i, c in enumerate(cs)]
    for i, c in enumerate(cs):
        with_ = c.weight + best[prev[i]]
        if with_ > best[i]:
            best[i + 1], take[i] = with_, True
        else:
            best[i + 1] = best[i]
    out = []
    i = len(cs) - 1
    while i >= 0:
        if take[i]:
            out.append(cs[i])
            i = prev[i] - 1
        else:
            i -= 1
    return sorted(out, key=lambda c: c.start)


def contest(
    won: list[Cand],
    pieces: list[Cand],
    scores: dict[str, dict[str, Any]],
    lost: dict[str, dict[str, Any]],
) -> None:
    """For the provenance step (never read by a pass): each winner's weight and its heaviest
    losing rival in the segment, and each losing candidate's weight against the winners over
    it (the one overlapping most named)."""
    taken = {id(w) for w in won}
    for w in won:
        rivals = [
            p
            for p in pieces
            if id(p) not in taken and p.source != w.source and p.start < w.end and w.start < p.end
        ]
        note: dict[str, Any] = {"score": w.weight}
        if rivals:
            best = max(rivals, key=lambda p: (p.weight, p.source))
            note["runner_up"] = {"id": best.source, "score": best.weight}
        scores[f"{w.source}@{hx(w.start)}"] = note
    for p in pieces:
        if id(p) in taken or p.source in lost:
            continue
        over = [w for w in won if w.start < p.end and p.start < w.end]
        if not over:
            continue
        w = max(over, key=lambda w: (min(w.end, p.end) - max(w.start, p.start), w.weight))
        lost[p.source] = {
            "rival": w.source,
            "at": hx(w.start),
            "score": p.weight,
            "rival_score": sum(x.weight for x in over),
        }

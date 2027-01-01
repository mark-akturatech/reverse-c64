"""The `resolve` pass: the arbiter that turns every claim into one partition of the image.

Order: hard layer (pinned data, observed and proven code, BASIC chains), trim everything else at
hard bytes, cut at proven boundaries, drop hardware-impossible candidates, choose the heaviest
non-overlapping set per segment, let padding yield to its neighbours, turn leftovers into
`unknown` runs, then write the run's lineage (each changed object, first state to last). Only
this pass writes objects. Each object records, per boundary, its basis and what it beat.

Code an observed run executed (`observed` instructions, from the walk) is in the hard layer
like other proven code. A data claim over it loses as it does to any proven code, and because
the loser contradicts an observation it is also named in a `trace_conflict` open question.
A simulated run's code is `inferred`: a candidate, as an island is.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.data.io_view import IO, IO_END
from rc64.analyze.data.record_arrays import later_records
from rc64.analyze.resolve_cells import (
    WORK_END,
    leftover_code,
    leftover_variables,
    text_over,
    text_spans,
    work_claims,
    yield_work,
)
from rc64.analyze.resolve_claims import (
    ADDRESS_KINDS,
    Cand,
    VicReach,
    boundaries,
    candidates,
    contest,
    overlap_kind,
    padding_yields,
    proposal_candidates,
    proposals_yield,
    schedule,
    sinks,
    vic_impossible,
)
from rc64.analyze.split.common import KIND_BASES, PIECE_TYPES, SPLIT_TYPES
from rc64.analyze.util import hx, parse_hex, program_mask, runs
from rc64.store.records import Record, weakest


class Resolve(Pass):
    name = "resolve"
    needs = frozenset({"ins", "block", "edge", "routine", "basic_program", "pinned", "image"})
    uses = frozenset(
        {
            "accessor",
            "copy",
            "fill",
            "cand",
            "island",
            "sink",
            "dispatch_table",
            "inline_arg_bytes",
            "skipped",
            "shared_tail",
            "pointer",
            "xref",
            "stream_object",
            "proposal_claim",
            "record_array",
            "vic_bank",
            "vic_exclusion",
        }
        | PIECE_TYPES
        | SPLIT_TYPES
    )
    produces = frozenset({"object", "lineage", "contradiction", "parked"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        mask = program_mask(view)
        prog = {a for a in range(0x10000) if mask[a]}
        owner: dict[int, str] = {}  # byte -> object id of the hard layer
        objects: dict[str, dict[str, Any]] = {}
        contradictions: list[Record] = []

        # 1. hard layer: pinned data, then code, then BASIC
        for p in view.of("pinned"):
            if p.data["kind"] in ("force_data", "ignore"):
                s, e = parse_hex(p.data["start"]), parse_hex(p.data["end"])
                oid = f"d:{hx(s)}"
                forced = p.data["kind"] == "force_data"
                objects[oid] = {
                    "class": "data" if forced else "unknown",
                    "start": s,
                    "end": e,
                    "kind": p.data.get("data_kind", "bytes") if forced else "ignored",
                    "stride": p.data.get("stride"),
                    "authority": "derived",
                    "pinned": True,
                    "bounds": {
                        "start": {"basis": "directive", "by": [p.id]},
                        "end": {"basis": "directive", "by": [p.id]},
                    },
                    "supports": [p.id],
                }
                for a in range(s, e):
                    owner[a] = oid
        routine_of_block: dict[int, str] = {}
        for r in view.of("routine"):
            for b in r.data["blocks"]:
                routine_of_block[parse_hex(b)] = r.id
        routine_of_ins: dict[int, str | None] = {}
        for b in view.of("block"):
            rid = routine_of_block.get(parse_hex(b.data["start"]))
            for a in b.data["ins"]:
                routine_of_ins[parse_hex(a)] = rid
        code_bytes: dict[int, tuple[str | None, str]] = {}
        inferred_code: list[Record] = []
        ran: dict[int, str] = {}  # byte an observed run executed -> its instruction
        conflicts: dict[str, Record] = {}
        for i in view.of("ins"):
            a, n = parse_hex(i.data["addr"]), int(i.data["len"])
            if i.data.get("stored_at"):
                a = parse_hex(i.data["stored_at"])
            if i.authority == "inferred":
                inferred_code.append(i)
                continue
            for b in range(a, a + n):
                if b in owner:
                    contradictions.append(self._contra(b, owner[b], i.id, "pinned data wins"))
                    if i.authority == "observed":
                        # a directive is the user's word and stands; the run is named against it
                        by = objects[owner[b]]["supports"][0]
                        self._conflict(conflicts, b, i.id, by, "the directive stands")
                    continue
                code_bytes[b] = (routine_of_ins.get(parse_hex(i.data["addr"])), i.authority)
            if i.authority == "observed":
                ran.update((b, i.id) for b in range(a, a + n) if b not in owner)
        for bp in view.of("basic_program"):
            s, e = parse_hex(bp.data["start"]), parse_hex(bp.data["end"])
            oid = f"d:{hx(s)}"
            clash = [a for a in range(s, e) if a in code_bytes or a in owner]
            if clash:
                contradictions.append(
                    self._contra(clash[0], "code", bp.id, "code wins over the BASIC chain")
                )
                self._ran_over(conflicts, ran, clash, bp.id)
                e = clash[0] if clash[0] > s else e
            if e > s and not clash or clash[0] > s:
                objects[oid] = {
                    "class": "data",
                    "start": s,
                    "end": e,
                    "kind": bp.data["kind"],
                    "authority": bp.authority,
                    "bounds": {
                        "start": {"basis": "basic_chain", "by": [bp.id]},
                        "end": {"basis": "basic_chain", "by": [bp.id]},
                    },
                    "supports": [bp.id],
                }
                for a in range(s, e):
                    owner[a] = oid

        # code objects: contiguous code bytes with one routine owner
        cur: dict[str, Any] | None = None
        for a in sorted(code_bytes):
            rid, auth = code_bytes[a]
            if cur is not None and cur["end"] == a and cur["routine"] == rid:
                cur["end"] = a + 1
                cur["authority"] = weakest(cur["authority"], auth)
                continue
            cur = {"class": "code", "start": a, "end": a + 1, "routine": rid, "authority": auth}
            objects[f"c:{hx(a)}"] = cur
        for oid, o in objects.items():
            if o["class"] == "code":
                for a in range(o["start"], o["end"]):
                    owner[a] = oid

        # 2-5. candidates on the remaining bytes
        free = sorted(a for a in prog if a not in owner)
        # splitter pieces: a derived piece's start and end are proven boundaries (cut like an
        # accessor base, the kind on each side stays the evidence's); an inferred piece is a
        # tier-3 candidate that cuts nothing
        cut_at: dict[int, Record] = {}
        soft_pieces: list[Cand] = []
        hard_pieces: list[Cand] = []  # a template or a depacker run is itself the kind evidence
        derived_pieces: list[Record] = []
        for t in sorted(PIECE_TYPES):
            for p in view.of(t):
                ps, pe = parse_hex(p.data["start"]), parse_hex(p.data["end"])
                if p.authority == "inferred":
                    soft_pieces.append(
                        Cand(ps, pe, p.data["kind"], "data", 3, p.id, t.replace("piece", "split"),
                             "inferred", 6)
                    )  # fmt: skip
                    continue
                derived_pieces.append(p)
                cut_at.setdefault(ps, p)
                cut_at.setdefault(pe, p)
                if p.data["basis"] in KIND_BASES:
                    hard_pieces.append(
                        Cand(ps, pe, p.data["kind"], "data", 2, p.id, t.replace("piece", "split"),
                             "derived", 9)
                    )  # fmt: skip
        # the CPU work area: a cell an operand names is a variable, and the pages that hold one
        # are given up by claims that only say the VIC reads them
        direct, variables, pages, vic_ids = work_claims(view, inferred_code, set(free))
        bounds = sorted(
            {*boundaries(view), *cut_at, *(v.start for v in variables), *(v.end for v in variables)}
        )
        cands = candidates(view, inferred_code) + proposal_candidates(view) + soft_pieces
        cands += hard_pieces + variables
        cands = yield_work(cands, pages, vic_ids)
        # what an address means changes at the I/O area's edges: no guess runs across one
        edges = {
            x
            for x in (IO, IO_END)
            if mask[x - 1]
            and mask[x]
            and not any(c.start < x < c.end and (c.tier == 2 or c.cls == "code") for c in cands)
        }
        bounds = sorted({*bounds, *edges})
        bounds, cands = later_records(view, bounds, cands, set(free))
        # A derived data extent that proven code overlaps: code wins (it was reached), and the
        # data claim is parked with a contradiction. When the code was reached through that very
        # table (a dispatch entry pointing into it), the two claims support each other: a cycle
        # only a trace or a human settles.
        parked: list[Record] = []
        # relocated code's storage bytes are also its copy's source: not a conflict
        relocated: set[int] = set()
        for i in view.of("ins"):
            if i.data.get("stored_at") and i.authority != "inferred":
                a0 = parse_hex(i.data["stored_at"])
                relocated.update(range(a0, a0 + int(i.data["len"])))
        hard_code = set(code_bytes) - relocated
        for p in derived_pieces:
            hit = [
                a
                for a in range(parse_hex(p.data["start"]), parse_hex(p.data["end"]))
                if a in hard_code
            ]
            if hit:
                contradictions.append(
                    self._contra(hit[0], f"code:{hx(hit[0])}", p.id, "proven code wins")
                )
                self._ran_over(conflicts, ran, hit, p.id)
        for c in cands:
            if c.tier != 2 or c.cls != "data":
                continue
            clash = [a for a in range(c.start, c.end) if a in hard_code]
            if not clash:
                continue
            contradictions.append(
                self._contra(clash[0], f"code:{hx(clash[0])}", c.source, "proven code wins")
            )
            self._ran_over(conflicts, ran, clash, c.source)
            parked.append(
                self.rec(
                    "parked",
                    f"parked:{c.source}:{hx(c.start)}",
                    "derived",
                    {
                        "claim": c.source,
                        "start": hx(c.start),
                        "end": hx(c.end),
                        "kind": c.kind,
                        "why": f"{len(clash)} bytes of it are proven code (first {hx(clash[0])})",
                        "settle": "a trace of the code, or a directive for the range",
                    },
                    [c.source],
                )
            )
        # hardware: the VIC reads sprites, charsets and bitmaps only at aligned addresses, in a
        # bank the program selects, outside the ranges where it sees ROM (`vic_layout`)
        kept: list[Cand] = []
        reach = VicReach.of(view)
        for c in cands:
            why = vic_impossible(c, reach)
            if why:
                contradictions.append(self._contra(c.start, "hardware", c.source, why))
                continue
            kept.append(c)
        cands, yielded = proposals_yield(padding_yields(kept))
        chosen: list[Cand] = []
        scores: dict[str, dict[str, Any]] = {}  # (the contest, for provenance only)
        lost: dict[str, dict[str, Any]] = {}
        ctx.notes[self.name] = {"scores": scores, "lost": lost}
        for s, e in runs(free):
            cut = [s] + [b for b in bounds if s < b < e] + [e]
            for cs, ce in zip(cut, cut[1:], strict=False):
                pieces = []
                for c in cands:
                    ps, pe = max(c.start, cs), min(c.end, ce)
                    if pe - ps >= (1 if c.cls == "code" else 2) or (pe > ps and c.tier == 2):
                        pieces.append(c.piece(ps, pe))
                won = schedule(pieces)
                contest(won, pieces, scores, lost)
                for w in won:
                    w.beat = [
                        {"by": p.source, "kind": p.kind}
                        for p in pieces
                        if p is not w
                        and p.source != w.source
                        and p.start < w.end
                        and w.start < p.end
                        and p not in won
                    ][:8]
                chosen += won
        claims = view.of("proposal_claim")
        # `split` claims cut what a tier-3 or tier-4 claim won (and leftovers), never a proven
        # extent: over a tier-2 object the claim is recorded as beaten
        cuts = {parse_hex(k.data["at"]): k.id for k in claims if k.data["command"] == "split"}
        lost_cut: dict[int, str] = {}
        for x, kid in sorted(cuts.items()):
            for n, c in enumerate(chosen):
                if not c.start < x < c.end:
                    continue
                if c.tier == 2 or c.cls == "code":
                    lost_cut[c.start] = kid
                    break
                first, second = c.piece(c.start, x), c.piece(x, c.end)
                first.beat, second.beat = c.beat, c.beat
                first.cut_by = second.cut_by = kid
                chosen[n : n + 1] = [first, second]
                break
        sink_spans = [
            (a, b, k)
            for ss, se, k, rid in sinks(view, with_ids=True)
            for a, b in runs(
                x
                for x in range(ss, se)
                if rid not in vic_ids or x >= WORK_END or x >> 8 not in pages
            )
        ]
        # a guessed sink over exactly the bytes of a proven table says what the table holds:
        # the bounds stay proven, the kind is the guess (`kind_guess` names it)
        guessed = {
            (parse_hex(r.data["start"]), parse_hex(r.data["end"])): r
            for r in sorted(view.of("sink"), key=lambda r: r.id)
            if r.authority == "inferred"
        }
        texts = text_spans(view)
        for c in chosen:
            oid = f"{'c' if c.cls == 'code' else 'd'}:{hx(c.start)}"
            kind = c.kind
            text_id = text_over(c, texts)
            if text_id is not None:
                kind = "text"
            # bytes the program loads into a pointer are addresses, whatever window they lie in
            sk = None if c.kind in ADDRESS_KINDS else overlap_kind(sink_spans, c.start, c.end)
            guess = guessed.get((c.start, c.end)) if c.kind == "table" and not sk else None
            if c.kind == "variable":
                sk = None  # an operand names the cell: what its value is used for is no kind
            if sk and c.cls == "data":
                kind = sk
            elif guess is not None and c.cls == "data" and c.tier == 2 and text_id is None:
                kind = guess.data["kind"]
            extra = [c.cut_by] if c.cut_by else []
            objects[oid] = {
                "class": c.cls,
                "start": c.start,
                "end": c.end,
                "kind": kind,
                "authority": c.authority,
                "stride": c.stride,
                "bounds": {
                    "start": {"basis": c.basis, "by": [c.source]},
                    "end": {"basis": c.basis, "by": [c.source]},
                },
                "supports": [c.source, *extra],
                "inferred_code": c.cls == "code",
                "_tier": 2 if (sk and c.cls == "data") else c.tier,
            }
            if c.beat:
                objects[oid]["beat"] = c.beat
            if text_id is not None and objects[oid]["kind"] == "text":
                objects[oid]["supports"].append(text_id)
                objects[oid].setdefault("beat", []).append(
                    {"by": c.source, "kind": c.kind, "lost_to": text_id}
                )
            if kind != c.kind and not sk and text_id is None:
                objects[oid]["kind_guess"] = guess.id if guess else None
            for y in yielded.get(c.source, []):
                # an accepted proposal that gave these bytes up to derived evidence
                if y.start < c.end and c.start < y.end:
                    objects[oid].setdefault("beat", []).append({"by": y.source, "kind": y.kind})
            if c.start in lost_cut:
                objects[oid].setdefault("beat", []).append(
                    {"by": lost_cut[c.start], "kind": "split", "lost_to": "a proven extent"}
                )
            if sk and c.cls == "data" and sk != c.kind and c.tier >= 3:
                objects[oid]["beat"] = objects[oid].get("beat", []) + [
                    {"by": c.source, "kind": c.kind, "lost_to": f"sink {sk}"}
                ]
            for a in range(c.start, c.end):
                owner[a] = oid
            self._piece_bounds(objects[oid], cut_at)
        self._join_runs(view, objects, owner, set(bounds), set(cut_at))
        # `merge` claims join two adjacent data objects of one kind. The guards admitted the
        # claim on one record spanning both and refused any other proven start inside, so the
        # only boundary removed is the one between them; the merged object is the claim's
        for k in claims:
            if k.data["command"] != "merge":
                continue
            ma = objects.get(f"d:{k.data['start']}")
            mb = objects.get(f"d:{hx(ma['end'])}") if ma else None
            if (
                ma is None
                or mb is None
                or hx(mb["end"]) != k.data["end"]
                or ma.get("kind") != mb.get("kind")
                or ma.get("pinned")
                or mb.get("pinned")
            ):
                if ma is not None:
                    ma.setdefault("beat", []).append(
                        {"by": k.id, "kind": "merge", "lost_to": "the objects as they now are"}
                    )
                continue
            del objects[f"d:{hx(mb['start'])}"]
            ma["bounds"]["end"] = mb["bounds"]["end"]
            ma["end"] = mb["end"]
            ma["supports"] = [*dict.fromkeys([*ma["supports"], *mb["supports"], k.id])]
            ma["authority"] = "inferred"
            ma["_tier"] = max(ma.get("_tier", 2), mb.get("_tier", 2))
            if mb.get("beat"):
                ma["beat"] = [*ma.get("beat", []), *mb["beat"]][:8]
            for a in range(mb["start"], mb["end"]):
                owner[a] = f"d:{hx(ma['start'])}"
        # `kind` claims: only over a kind that came from inferred evidence or a guess (or none);
        # a kind given by a sink, an accessor or a directive stands and the claim is beaten
        for k in claims:
            if k.data["command"] != "kind":
                continue
            ko = objects.get(f"d:{k.data['start']}")
            if ko is None or ko["class"] != "data":
                continue
            if ko.get("pinned") or ko.get("_tier", 2) == 2:
                ko.setdefault("beat", []).append(
                    {"by": k.id, "kind": k.data["kind"], "lost_to": f"proven {ko.get('kind')}"}
                )
                continue
            if ko.get("kind") != k.data["kind"]:
                ko.setdefault("beat", []).append({"by": ko["supports"][0], "kind": ko.get("kind")})
            ko["kind"] = k.data["kind"]
            ko["supports"] = [*ko["supports"], k.id]
        # 7. leftovers
        left = sorted(a for a in prog if a not in owner)
        leftover_code(inferred_code, routine_of_ins, objects, owner, left)
        left = [a for a in left if a not in owner]
        var_cuts = leftover_variables(direct, objects, owner, left)
        left = [a for a in left if a not in owner]
        for s, e in runs(left):
            cut = [s] + sorted({b for b in [*bounds, *cuts, *var_cuts] if s < b < e}) + [e]
            for cs, ce in zip(cut, cut[1:], strict=False):
                objects[f"u:{hx(cs)}"] = {
                    "class": "unknown",
                    "start": cs,
                    "end": ce,
                    "authority": "inferred",
                    "kind": None,
                    "bounds": {
                        "start": {"basis": "leftover", "by": []},
                        "end": {"basis": "leftover", "by": []},
                    },
                    "supports": [],
                }
                self._piece_bounds(objects[f"u:{hx(cs)}"], cut_at)
        # 8. records and lineage. The lineage is the run's: per object id the run changed, its
        # state in the first partition that held it and its state now. The partitions made
        # before are kept here, not read back from the store, so that writing the partition
        # never makes this pass run again (it used to cost a round that only took the lineage
        # of the round before away again).
        hist: dict[str, dict[str, Any]] = view.artifacts.setdefault("resolve_lineage", {})
        for oid in sorted(objects):
            o = objects[oid]
            data = {
                k: v
                for k, v in o.items()
                if k not in ("supports", "authority", "_tier") and v is not None
            }
            data["start"], data["end"] = hx(o["start"]), hx(o["end"])
            yield self.rec("object", oid, o["authority"], data, o.get("supports", []))
            now = {k: data.get(k) for k in ("class", "end", "kind")}
            h = hist.get(oid)
            if h is None:
                hist[oid] = {"first": now, "since": ctx.round, "now": now, "round": ctx.round}
            elif h["now"] != now:
                h["now"], h["round"] = now, ctx.round
        for oid, h in hist.items():
            if oid not in objects and h["now"] is not None:
                h["now"], h["round"] = None, ctx.round
        for oid, h in sorted(hist.items()):
            if h["now"] != h["first"]:
                yield self.rec(
                    "lineage",
                    f"lineage:{oid}",
                    "derived",
                    {
                        "id": oid,
                        "before": h["first"],
                        "after": h["now"],
                        "since": h["since"],
                        "round": h["round"],
                    },
                )
        yield from parked
        yield from conflicts.values()
        seen: set[str] = set()
        for cr in contradictions:
            if cr.id not in seen:
                seen.add(cr.id)
                yield cr

    @staticmethod
    def _join_runs(
        view: StoreView,
        objects: dict[str, dict[str, Any]],
        owner: dict[int, str],
        cuts: set[int],
        piece_cuts: set[int],
    ) -> None:
        """One run, one object: adjacent data objects of the
        kind of a derived `split.*` region they lie in are joined, unless a proven boundary (an
        accessor base, a copy range, a derived piece) sits between them. Eight sprite shapes
        the VIC fetches side by side are one sprite set, not eight objects. A region its
        splitter proved `whole` (a screen image moved by several copies whose destinations
        are one screen) is one object whatever the copies' own bounds; only a piece cuts it."""
        for t in sorted(SPLIT_TYPES):
            for r in view.of(t):
                if r.authority == "inferred":
                    continue
                rs, re_ = parse_hex(r.data["start"]), parse_hex(r.data["end"])
                inside = sorted(
                    (o for o in objects.values()
                     if o["class"] == "data" and rs <= o["start"] and o["end"] <= re_
                     and o.get("kind") == r.data["kind"] and not o.get("pinned")),
                    key=lambda o: o["start"],
                )  # fmt: skip
                first: dict[str, Any] | None = None
                for o in inside:
                    stop = piece_cuts if r.data.get("whole") else cuts
                    if first is None or first["end"] != o["start"] or o["start"] in stop:
                        first = o
                        continue
                    del objects[f"d:{hx(o['start'])}"]
                    first["end"] = o["end"]
                    first["bounds"]["end"] = o["bounds"]["end"]
                    first["supports"] = [*dict.fromkeys([*first["supports"], *o["supports"], r.id])]
                    first["authority"] = weakest(first["authority"], o["authority"])
                    first["_tier"] = max(first.get("_tier", 2), o.get("_tier", 2))
                    if o.get("beat"):
                        first["beat"] = [*first.get("beat", []), *o["beat"]][:8]
                    for a in range(o["start"], o["end"]):
                        owner[a] = f"d:{hx(first['start'])}"

    @staticmethod
    def _piece_bounds(o: dict[str, Any], cut_at: dict[int, Record]) -> None:
        """A boundary that coincides with a derived splitter piece records it as its basis."""
        for side in ("start", "end"):
            p = cut_at.get(o[side])
            if p is not None:
                o["bounds"][side] = {"basis": p.type.replace("piece", "split"), "by": [p.id]}
                if o["class"] != "unknown" and p.id not in o["supports"]:
                    o["supports"] = [*o["supports"], p.id]

    def _ran_over(
        self, conflicts: dict[str, Record], ran: dict[int, str], clash: list[int], claim: str
    ) -> None:
        """A data claim over bytes an observed run executed: name both (the claim has lost)."""
        if ran:
            hit = next((a for a in clash if a in ran), None)
            if hit is not None:
                self._conflict(conflicts, hit, ran[hit], claim, "the data claim is retracted")

    def _conflict(
        self, conflicts: dict[str, Record], a: int, ins: str, claim: str, outcome: str
    ) -> None:
        u = self.unknown(
            "trace_conflict",
            f"{ins.removeprefix('ins:')}:{claim}",  # (one per instruction and claim)
            f"{claim} claims {hx(a)} as data, and a run executed it ({ins}): {outcome}",
            "nothing if the run is right: the rule (or directive) behind the data claim is "
            "what to correct; `rc64 trace --drop` the run if it is the one that is wrong",
            "observed",
            supports=[ins, claim],
            detail={"addr": hx(a), "executed": ins, "claim": claim, "outcome": outcome},
        )
        conflicts.setdefault(u.id, u)

    def _contra(self, a: int, holder: str, claim: str, why: str) -> Record:
        return self.rec(
            "contradiction",
            f"contradiction:{hx(a)}:{claim}",
            "derived",
            {"addr": hx(a), "holder": holder, "claim": claim, "resolution": why},
            [claim],
        )

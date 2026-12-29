"""Scores, thresholds, runner-ups, rejections and tries.

Read from the final records and the notes `islands` and `resolve` left on their last run.
"""

from __future__ import annotations

import bisect
from typing import Any

from rc64.analyze.code.address_tables import MIN_HITS
from rc64.analyze.code.islands import ACCEPT, MIN_INS
from rc64.analyze.data.detectors import PAD_MIN, TEXT_MIN
from rc64.analyze.prov_rules import Index
from rc64.analyze.util import hx, parse_hex
from rc64.store.records import Record

TRIED_CAP = 3  # island decodes and arbiter candidates listed per unknown range
DETECTORS = "padding, text, sprites, charset and the table samplers"


def _span(r: Record) -> tuple[int, int] | None:
    d = r.data
    if "start" in d and "end" in d:
        return parse_hex(d["start"]), parse_hex(d["end"])
    if r.type == "table_cand":
        rs = d.get("ranges") or []
        if rs:
            return parse_hex(rs[0][0]), parse_hex(rs[-1][1])
    return None


def _candidate(r: Record) -> bool:
    """A claim the arbiter weighs that, when it supports no object, was turned down."""
    if r.type in ("cand", "island", "table_cand"):
        return True
    if r.type in ("sink", "accessor"):
        return r.authority == "inferred"
    if r.type == "proposal_claim":
        return r.data.get("command") in ("data", "extent")
    return False


class Scores:
    def __init__(self, ix: Index, recs: list[Record], notes: dict[str, Any]) -> None:
        self.ix = ix
        res = notes.get("resolve") or {}
        self.weights: dict[str, dict[str, Any]] = res.get("scores", {})
        self.lost: dict[str, dict[str, Any]] = res.get("lost", {})
        isl = notes.get("islands") or {}
        self.decodes = sorted(
            isl.get("rejected", []), key=lambda t: (t["start"], t["end"], t["why"])
        )
        self.decode_starts = [t["start"] for t in self.decodes]
        self.adopted: set[str] = set()
        self.contra: dict[str, Record] = {}
        self.parked: dict[str, Record] = {}
        self.beaten: dict[str, tuple[str, dict[str, Any]]] = {}
        self.guesses: list[tuple[int, int, Record]] = []
        for r in recs:
            if r.type == "object":
                self.adopted.update(r.supports)
                for side in r.data.get("bounds", {}).values():
                    self.adopted.update(side.get("by", []))
                for b in r.data.get("beat", []):
                    if "by" in b:
                        self.beaten.setdefault(b["by"], (r.id, b))
            elif r.type == "contradiction" and "claim" in r.data:
                self.contra.setdefault(r.data["claim"], r)
            elif r.type == "parked" and "claim" in r.data:
                self.parked.setdefault(r.data["claim"], r)
            if r.type == "cand" and "kind" in r.data:
                sp = _span(r)
                if sp:
                    self.guesses.append((*sp, r))
        self.guesses.sort(key=lambda g: (g[0], g[1], g[2].id))
        self.rejections: dict[str, dict[str, Any]] = {}

    # ---- scores ----------------------------------------------------------------------------

    def score(self, r: Record, prov: dict[str, Any]) -> None:
        d = r.data
        if r.type == "island":
            prov["score"], prov["threshold"] = d["score"], ACCEPT
            best = self._best_decode(*(_span(r) or (0, 0)))
            if best is not None:
                prov["runner_up"] = {"id": f"decode:{hx(best['start'])}", "score": best["score"]}
        elif r.type == "cand":
            prov["score"] = d.get("score", 0)
            if d["kind"] == "padding":
                prov["threshold"] = PAD_MIN
            elif "text" in d["kind"]:
                prov["threshold"] = TEXT_MIN
            rival = self._rival_guess(r)
            if rival is not None:
                prov["runner_up"] = {"id": rival.id, "score": rival.data.get("score", 0)}
        elif r.type == "table_cand":
            prov["score"], prov["threshold"] = d["count"], MIN_HITS
        elif r.type == "object" and r.supports:
            w = self.weights.get(f"{r.supports[0]}@{d['start']}")
            if w is not None:
                prov["score"] = w["score"]
                if "runner_up" in w:
                    ru = dict(w["runner_up"])
                    lost = self.lost.get(ru["id"])
                    if lost is not None and lost["rival_score"] != prov["score"]:
                        # it lost to the set of winners over it, not to this one alone
                        ru["against"] = lost["rival_score"]
                    prov["runner_up"] = ru

    def _best_decode(self, s: int, e: int) -> dict[str, Any] | None:
        over = [t for t in self._decodes_over(s, e) if "score" in t]
        return max(over, key=lambda t: (t["score"], -t["start"])) if over else None

    def _decodes_over(self, s: int, e: int) -> list[dict[str, Any]]:
        i = bisect.bisect_left(self.decode_starts, s - 256)
        out = []
        while i < len(self.decodes) and self.decodes[i]["start"] < e:
            t = self.decodes[i]
            if t["end"] > s:
                out.append(t)
            i += 1
        return out

    def _rival_guess(self, r: Record) -> Record | None:
        sp = _span(r)
        if sp is None:
            return None
        s, e = sp
        best = None
        for gs, ge, g in self.guesses:
            if gs >= e:
                break
            if (
                ge > s
                and g.id != r.id
                and g.data["kind"] != r.data["kind"]
                and (best is None or g.data.get("score", 0) > best.data.get("score", 0))
            ):
                best = g
        return best

    # ---- rejections ------------------------------------------------------------------------

    def rejected(self, r: Record) -> dict[str, Any] | None:
        if not _candidate(r) or r.id in self.adopted:
            return None
        if r.type == "table_cand" and r.data.get("adopted"):
            return None  # (a dispatch table took its cells: vector tracking's records cite it)
        out = self._why(r)
        self.rejections[r.id] = out
        return out

    def _why(self, r: Record) -> dict[str, Any]:
        if r.type == "table_cand":
            return {
                "by": "vector_tracking",
                "why": "no dispatch table over these cells: no proven code reads them by index "
                "into an indirect transfer",
            }
        c = self.contra.get(r.id)
        if c is not None:
            return {"by": "resolve", "why": c.data["resolution"], "rival": c.data["holder"]}
        p = self.parked.get(r.id)
        if p is not None:
            return {"by": "resolve", "why": p.data["why"]}
        lost = self.lost.get(r.id)
        if lost is not None:
            rival = self.ix.object_at(parse_hex(lost["at"])) or lost["rival"]
            return {
                "by": "resolve",
                "why": f"lost the heaviest non-overlapping set to {lost['rival']}: weight "
                f"{lost['score']} against {lost['rival_score']} of the winners over it",
                "rival": rival,
                "score": lost["score"],
                "rival_score": lost["rival_score"],
            }
        b = self.beaten.get(r.id)
        if b is not None:
            return {"by": "resolve", "why": f"beaten by {b[1].get('lost_to', b[0])}", "rival": b[0]}
        sp = _span(r)
        held = self.ix.objects_over(*sp) if sp else []
        if held:
            return {
                "by": "resolve",
                "why": "no free bytes left: held by " + ", ".join(held[:4]),
                "rival": held[0],
            }
        return {"by": "resolve", "why": "not offered to the arbiter (outside the program)"}

    # ---- tries -----------------------------------------------------------------------------

    def tried(self, r: Record) -> list[dict[str, Any]]:
        """What was tried over an unknown object's bytes, and why each failed."""
        s, e = parse_hex(r.data["start"]), parse_hex(r.data["end"])
        out: list[dict[str, Any]] = []
        decs = sorted(
            self._decodes_over(s, e), key=lambda t: (-t.get("score", -1), t["start"], t["why"])
        )
        for t in decs[:TRIED_CAP]:
            item: dict[str, Any] = {
                "by": "islands",
                "why": f"decode {hx(t['start'])}-{hx(t['end'])}: {t['why']}",
            }
            if "score" in t:
                item["score"] = t["score"]
                item["threshold"] = ACCEPT
            out.append(item)
        if len(decs) > TRIED_CAP:
            more = len(decs) - TRIED_CAP
            out.append({"by": "islands", "why": f"{more} more decodes turned down"})
        if not decs:
            out.append(
                {
                    "by": "islands",
                    "why": "no decode starts here (islands decode from an open run's start, "
                    f"referenced addresses and earlier decodes' ends; at least {MIN_INS} "
                    "instructions)",
                }
            )
        lost = [
            (rid, why)
            for rid, why in self.rejections.items()
            if (sp := _span(self.ix.by_id[rid])) and sp[0] < e and s < sp[1]
        ]
        for rid, why in lost[:TRIED_CAP]:
            out.append({"by": "resolve", "why": f"{rid}: {why['why']}", "id": rid})
        if not any(gs < e and s < ge for gs, ge, _g in self.guesses):
            out.append({"by": "detectors", "why": f"no detector matched ({DETECTORS})"})
        return out

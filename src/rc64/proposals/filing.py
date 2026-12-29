"""Filing a proposal (`rc64 propose`), the pre-check against facts.json, and the listing.

Filing appends one entry to `_proposals` under the semantics lock; no tool edits an entry
afterwards. The pre-check runs the pass's own guards over the stored facts and only predicts:
the `proposals` pass decides, every round, against the store as it then is.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from typing import Any

from rc64.analyze.util import parse_hex
from rc64.facts import Facts
from rc64.proposals import guards
from rc64.proposals.commands import BadCommand, describe, proposal_id
from rc64.semantics import lock
from rc64.store.records import Record
from rc64.store.workspace import Workspace


class NotFiled(Exception):
    """Nothing was written. `code` is a reason code or `duplicate`/`stale`."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code, self.detail = code, detail


class FactsView:
    """`facts.json` behind the interface the guards read (no in-memory artifacts)."""

    def __init__(self, facts: Facts) -> None:
        self.facts = facts
        self._by_id = facts.by_id()

    def of(self, rtype: str) -> list[Record]:
        return self.facts.of(rtype)

    def get(self, rid: str) -> Record | None:
        return self._by_id.get(rid)

    def artifact(self, name: str, default: Any = None) -> Any:
        return default


@dataclass
class Filed:
    proposal: dict[str, Any]
    expected: str  # the pre-check line


# guards that read artifacts of a running analysis: not predicted when filing
LIVE_ONLY = {"target": "writer_contradicts"}


def precheck(p: dict[str, Any], facts: Facts, proposals: list[dict[str, Any]]) -> guards.Verdict:
    fixed = guards.supersession([*proposals, p])
    if p["id"] in fixed:
        return fixed[p["id"]]
    world = guards.World(FactsView(facts), bytearray(facts.image.mask), live=False)
    v = guards.check(p, world, None)
    if v is None:  # cannot happen with facts on disk: a written store has a partition
        return guards.Verdict("accepted", detail="not checked before analysis")
    return v


def expected_line(p: dict[str, Any], v: guards.Verdict) -> str:
    line = f"expected: {v.outcome}" + (f" {v.reason}" if v.reason else "")
    if v.detail:
        line += f" ({v.detail})"
    if v.outcome == "accepted" and p["command"] in LIVE_ONLY:
        line += f"; {LIVE_ONLY[p['command']]} not checked before analysis"
    return line


def file(
    ws: Workspace,
    body: dict[str, Any],
    evidence: list[str],
    why: str = "",
    author: str = "",
    today: str | None = None,
) -> Filed:
    """Append the proposal and return it with its pre-check line; raises `NotFiled`."""
    stale = ws.facts_stale()
    if stale:
        raise NotFiled("facts_stale", stale)
    with lock.locked(ws):
        sem = ws.semantics()
        filed: list[dict[str, Any]] = list(sem.get("_proposals", []))
        facts = Facts.load(ws)
        known = facts.by_id()
        p: dict[str, Any] = {**body, "evidence": list(evidence)}
        if p["command"] == "retract":
            if not any(q["id"] == p["ref"] for q in filed):
                raise NotFiled("bad_args", f"{p['ref']} is not a filed proposal")
        else:
            for cid in evidence:
                if cid not in known:
                    raise NotFiled("citation_unknown", cid)
        if author:
            p["author"] = author
        pid = proposal_id(p)
        if any(q["id"] == pid for q in filed):
            raise NotFiled("duplicate", f"already filed as {pid}")
        p = {"id": pid, **p}
        if why:
            p["reasoning"] = why
        p["date"] = today or datetime.date.today().isoformat()
        p["checked"] = [c for c in evidence if c in known]
        verdict = precheck(p, facts, filed)
        sem["_proposals"] = [*filed, p]
        lock.write(ws, sem)
    return Filed(p, expected_line(p, verdict))


# ---- listing -------------------------------------------------------------------------------------


def _fate(p: dict[str, Any], facts: Facts, claim: Record) -> tuple[str, str]:
    """What became of an accepted claim: (`won` | `beaten` | `promoted` | `pending`, detail)."""
    for o in facts.of("object"):
        for b in o.data.get("beat", []):
            if b.get("by") == claim.id or b.get("claim") == claim.id:
                return "beaten", f"by {(o.supports or [o.id])[0]}"
    start = claim.data.get("start") or p.get("addr") or p.get("start")
    if p["command"] == "code":
        e = next((e for e in facts.of("entry") if e.data["addr"] == p["addr"]), None)
        if e is not None and e.authority != "inferred":
            return "promoted", e.authority
    elif start and p["command"] in ("data", "kind", "extent", "split", "merge"):
        a = parse_hex(start)
        for o in facts.of("object"):
            inside = parse_hex(o.data["start"]) <= a < parse_hex(o.data["end"])
            if inside and o.authority != "inferred" and claim.id not in o.supports:
                return "promoted", o.authority
    cited = any(claim.id in r.supports for r in facts.records if r.type != "proposal_claim")
    return ("won", "") if cited else ("pending", "no record cites the claim yet")


def listing(ws: Workspace) -> list[dict[str, Any]]:
    """Every proposal in file order with its outcome (from facts.json) and, when accepted, the
    fate of its claim."""
    props = ws.proposals()
    if not props:
        return []
    facts = Facts.load(ws) if ws.facts_path.is_file() else None
    by = facts.by_id() if facts else {}
    out = []
    for p in props:
        row: dict[str, Any] = {
            "id": p["id"],
            "command": p["command"],
            "text": describe(p),
            "author": p.get("author", ""),
            "date": p.get("date", ""),
            "evidence": p.get("evidence", []),
        }
        o = by.get(f"outcome:{p['id']}")
        if o is None:
            row["outcome"] = "unchecked"
            row["detail"] = "run `rc64 analyze`"
        else:
            row["outcome"] = o.data["outcome"]
            for k in ("reason", "detail"):
                if o.data.get(k):
                    row[k] = o.data[k]
            claim = by.get(f"pclaim:{p['id']}")
            if claim is not None and facts is not None:
                row["claim"], fate_detail = _fate(p, facts, claim)
                if fate_detail:
                    row["claim_detail"] = fate_detail
        out.append(row)
    return out


def listing_lines(rows: list[dict[str, Any]]) -> list[str]:
    lines = []
    for r in rows:
        state = r["outcome"] + (f": {r['reason']}" if r.get("reason") else "")
        if r.get("claim") == "beaten":
            state += f", beaten {r['claim_detail']}"
        elif r.get("claim") == "promoted":
            state += f", promoted ({r['claim_detail']})"
        elif r.get("claim") == "pending":
            state += ", not applied yet"
        detail = f"  [{r['detail']}]" if r.get("detail") else ""
        who = f"  {r['author']}" if r["author"] else ""
        lines.append(f"{r['id']}  {r['text']:40} {state}{detail}{who}")
    return lines


__all__ = ["BadCommand", "Filed", "NotFiled", "file", "listing", "listing_lines", "precheck"]

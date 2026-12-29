"""`rc64 explain`: why a finding is what it is.

For an address, the records there (the object over it, the instruction, its block and
routines, labels, guesses and questions); for an id, that record. Per record: its provenance,
the tree of its supports and `via`, the shortest chain to a root, rivals and margins, its
journal history over the kept runs, the unknowns and contradictions about it, and the
directives that would settle it. The report is plain JSON, for the AI stage as for a person.
"""

from __future__ import annotations

import json
from collections import deque
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.store import journal
from rc64.store.records import Record
from rc64.store.workspace import Workspace

CHILDREN = 8  # children shown per tree node
VISITS = 4000  # records the chain search looks at
# record types shown for an address, in this order
AT_TYPES = ("object", "ins", "block", "routine", "label", "island", "cand", "table_cand", "entry")
# the roots a chain ends at (a leftover or unlinked record is where the chain stops, not a root)
ROOT_NAMES = frozenset({"load", "seed", "kb", "trace", "directive", "summary"})


def links(r: Record) -> list[str]:
    via = (r.prov or {}).get("via", [])
    return [*r.supports, *(v for v in via if v not in r.supports)]


class Explainer:
    def __init__(self, ws: Workspace) -> None:
        self.ws = ws
        self.facts = Facts.load(ws, moves=True)
        self.by_id = self.facts.by_id()
        self.unknowns = ws.read_unknowns()
        self.journal_text = ws.read_journal_text()

    # ---- what to explain ---------------------------------------------------------------------

    def targets(self, what: str) -> tuple[int | None, list[Record]]:
        """(address, records) for an id or an address."""
        if what in self.by_id:
            r = self.by_id[what]
            return _address(r), [r]
        try:
            a = parse_hex(what if what.startswith("$") else "$" + what.removeprefix("0x"))
        except ValueError:
            return None, []
        found: list[Record] = []
        for t in AT_TYPES:
            for r in self.facts.of(t):
                if _covers(r, a):
                    found.append(r)
        found += [r for r in self.facts.records if r.type.startswith("unknown.") and _at(r, a)]
        return a, found

    # ---- the report --------------------------------------------------------------------------

    def report(self, what: str, depth: int = 3) -> dict[str, Any]:
        a, recs = self.targets(what)
        out: dict[str, Any] = {"target": what, "address": hx(a) if a is not None else None}
        out["records"] = [self.record(r, a, depth) for r in recs]
        hdrs = journal.headers(self.journal_text)
        out["runs"] = [
            {k: h.get(k) for k in ("run", "at", "directives_changed", "same_as", "dropped")}
            for h in hdrs
        ]
        return out

    def record(self, r: Record, a: int | None, depth: int) -> dict[str, Any]:
        prov = r.prov or {}
        out: dict[str, Any] = {
            "id": r.id,
            "type": r.type,
            "authority": r.authority,
            "by": r.by,
            "data": _brief(r),
            "supports": list(r.supports),
            "prov": prov,
            "tree": self.tree(r, depth, set()),
            "chain": self.chain(r),
        }
        rivals = list(r.data.get("beat", []))
        if prov.get("runner_up"):
            rivals.append({"runner_up": prov["runner_up"], "score": prov.get("score")})
        if prov.get("rejected"):
            rivals.append({"rejected": prov["rejected"]})
        out["rivals"] = rivals
        out["journal"] = self.history(r.id)
        out["unknowns"] = self.questions(r, a)
        out["contradictions"] = [
            {"id": c.id, **c.data}
            for c in self.facts.of("contradiction")
            if c.data["claim"] == r.id or (a is not None and c.data["addr"] == hx(a))
        ]
        out["settle"] = [u["settle"] for u in out["unknowns"] if u.get("settle")] + settle(r)
        return out

    def tree(self, r: Record, depth: int, seen: set[str]) -> dict[str, Any]:
        node: dict[str, Any] = {"id": r.id, "authority": r.authority, "by": r.by}
        if r.prov and r.prov.get("root"):
            node["root"] = r.prov["root"]
        if r.id in seen:
            node["seen"] = True
            return node
        seen.add(r.id)
        ls = links(r)
        if depth <= 0:
            if ls:
                node["more"] = len(ls)
            return node
        kids = []
        for i in ls[:CHILDREN]:
            got = self.by_id.get(i)
            kids.append(self.tree(got, depth - 1, seen) if got else {"id": i, "missing": True})
        if kids:
            node["from"] = kids
        if len(ls) > CHILDREN:
            node["more"] = len(ls) - CHILDREN
        return node

    def chain(self, r: Record) -> list[dict[str, Any]]:
        """The shortest path over supports and `via` to a record with a root (breadth first)."""
        prev: dict[str, str | None] = {r.id: None}
        todo = deque([r.id])
        end = None
        while todo and len(prev) < VISITS:
            cur = todo.popleft()
            got = self.by_id.get(cur)
            if got is None:
                continue
            if cur != r.id and (got.prov or {}).get("root") in ROOT_NAMES:
                end = cur
                break
            for nxt in links(got):
                if nxt not in prev:
                    prev[nxt] = cur
                    todo.append(nxt)
        if end is None:
            return []
        path: list[str] = []
        at: str | None = end
        while at is not None:
            path.append(at)
            at = prev[at]
        return [
            {"id": i, "authority": self.by_id[i].authority, "by": self.by_id[i].by}
            | ({"root": self.by_id[i].prov["root"]} if i == end else {})  # type: ignore[index]
            for i in reversed(path)
        ]

    def history(self, rid: str) -> list[dict[str, Any]]:
        """The record's changes in every kept run, with the step's round, pass and inputs."""
        key = json.dumps(rid)
        out = []
        for h, body in journal.split_runs(self.journal_text):
            if not body or key not in body:
                continue
            steps: dict[int, dict[str, Any]] = {}
            for ln in body.splitlines():
                if '"after"' in ln:
                    st = json.loads(ln)
                    steps[st["step"]] = st
                elif key in ln:
                    e = json.loads(ln)
                    if e.get("id") != rid:
                        continue
                    st = steps.get(e.get("step", -1), {})
                    out.append(
                        {
                            "run": h.get("run", 0),
                            "round": e.get("round", st.get("round")),
                            "pass": e.get("pass", st.get("pass")),
                            "op": e["op"],
                            "cause": e.get("cause") or [],
                            "after": st.get("after", []),
                        }
                    )
        return out

    def questions(self, r: Record, a: int | None) -> list[dict[str, Any]]:
        where = {r.id, hx(a) if a is not None else ""}
        out = []
        for u in self.unknowns:
            det = u.get("detail")
            ids = set(det.get("records", [])) if isinstance(det, dict) else set()
            w = str(u.get("where", ""))
            if w in where or w.split(":")[0] in where or r.id in ids:
                out.append(u)
        return out


def _address(r: Record) -> int | None:
    for k in ("addr", "start", "entry", "site", "cell"):
        v = r.data.get(k)
        if isinstance(v, str) and v.startswith("$") and len(v) == 5:
            return parse_hex(v)
    return None


def _covers(r: Record, a: int) -> bool:
    d = r.data
    if r.type == "routine":
        return any(parse_hex(s) <= a < parse_hex(e) for s, e in d.get("ranges", []))
    if r.type == "block":
        return a in {parse_hex(x) for x in d.get("ins", [])} or (
            parse_hex(d["start"]) <= a < parse_hex(d["end"])
        )
    if r.type == "table_cand":
        return any(parse_hex(s) <= a < parse_hex(e) for s, e in d.get("ranges", []))
    if "start" in d and "end" in d:
        return parse_hex(d["start"]) <= a < parse_hex(d["end"])
    if r.type == "ins":
        return parse_hex(d["addr"]) <= a < parse_hex(d["addr"]) + int(d["len"])
    return _address(r) == a


def _at(r: Record, a: int) -> bool:
    w = str(r.data.get("where", "")).split(":")[0]
    return w == hx(a)


def _brief(r: Record) -> dict[str, Any]:
    """The record's data, without a state's cell map (`rc64 show routine` prints states)."""
    if r.type == "state":
        return {"addr": r.data["addr"], "cells": len(r.data.get("state", {}))}
    return r.data


def settle(r: Record) -> list[str]:
    """The directives (`directives.json`) that would settle the record's classification."""
    d = r.data
    span = (
        f'{{"start": "{d["start"]}", "end": "{d["end"]}"}}' if "start" in d and "end" in d else None
    )
    if r.type == "object" and span:
        if d["class"] == "unknown":
            return [
                f'force_code ["{d["start"]}"] if it is code reached by a path the analysis misses',
                f'force_data [{span[:-1]}, "kind": ...}}] if it is data of a known kind',
                f'ignore [{span[:-1]}, "reason": ...}}] if it is never used',
            ]
        if d["class"] == "code":
            out = [f"force_data [{span}] if it is not code (pinned data wins)"]
            if r.authority == "inferred":
                out.append("an `entries` directive or a trace to prove it")
            return out
        return [
            f'force_code ["{d["start"]}"] if it is code',
            f'force_data [{span[:-1]}, "kind": ...}}] to fix its kind or bounds',
        ]
    if r.type in ("ins", "edge", "block") and r.authority == "inferred":
        return [
            "no_return or inline_args at the call before it, or a flag at the branch, if the "
            "path to it is wrong; an `entries` directive or a trace if it is right"
        ]
    if r.type == "entry" and r.authority == "inferred":
        return [f'entries ["{d["addr"]}"] to pin it, or a trace that runs it']
    return []

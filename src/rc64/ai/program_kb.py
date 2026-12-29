"""The program-level KB layer: what the knowledge base says about the
whole program, summed up per subsystem, computed by rc64, never by a model.

Per subsystem (the architect's modules once written, else the overview's subsystems, and the
routines in none of them as `other`): its routines' strong technique matches (kb-patterns:
topic, strength and how many routines carry it) and the `algorithm_match` records in it. A
subsystem with neither says so. The entries the layer rests on (topics and snippets with their
grades and a hash of each entry's text, as the data packet's KB layer keys them) close it, so a
packet built on it moves only when a match or an entry's text changes.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from rc64.ai import data_kb
from rc64.facts import Facts

HEAD = (
    "## KB layer per subsystem (the KB's strong technique matches and known algorithms of each "
    "subsystem's routines, strength 0-1 computed by rc64, strong >= 0.6, never a model; cite "
    "kb:topic:<id> or the algorithm_match ids)"
)


def subsystems(
    sem: dict[str, Any], facts: Facts, by: str = "modules"
) -> list[tuple[str, list[str]]]:
    """(name, routine ids) per subsystem: with `by` modules, the architect's modules when
    written, else the overview's subsystems; with `by` overview, the overview's subsystems (the
    architect's own packet: its modules never feed back into it). Routines in none come last
    under `other`."""
    program = sem.get("_program") or {}
    arch = program.get("architecture") if isinstance(program, dict) else None
    out: list[tuple[str, list[str]]] = []
    if by == "modules" and isinstance(arch, dict) and arch.get("modules"):
        out = [(str(m["name"]), list(m.get("routines") or [])) for m in arch["modules"]]
    else:
        ov = program.get("overview") if isinstance(program, dict) else None
        sk = (ov or {}).get("sketch") or {} if isinstance(ov, dict) else {}
        out = [(str(s.get("name")), list(s.get("routines") or []))
               for s in sk.get("subsystems") or []]  # fmt: skip
    known = {r.id for r in facts.of("routine")}
    seen: set[str] = set()
    rows = []
    for name, rids in out:
        mine = [r for r in rids if r in known and r not in seen]
        seen.update(mine)
        rows.append((name, mine))
    rest = sorted(known - seen, key=lambda r: int(r.rsplit("$", 1)[-1], 16))
    if rest:
        rows.append(("other", rest))
    return rows


def summary(facts: Facts, groups: list[tuple[str, list[str]]]) -> list[dict[str, Any]]:
    """Per group: strong topics (topic, title, best strength, routines) and algorithm matches."""
    algos = defaultdict(list)
    for am in facts.of("algorithm_match"):
        algos[str(am.data.get("routine"))].append(am)
    out = []
    for name, rids in groups:
        topics: dict[str, dict[str, Any]] = {}
        found = []
        for rid in rids:
            dg = data_kb._digest(facts, rid)
            m = dg.matched if dg is not None else None
            for tq in m.topics if m is not None else []:
                if tq.grade != "strong":
                    continue
                t = topics.setdefault(tq.topic, {"topic": tq.topic, "title": tq.title,
                                                 "strength": 0.0, "routines": []})  # fmt: skip
                t["strength"] = max(t["strength"], round(float(tq.strength), 2))
                t["routines"].append(rid)
            found += [{"id": a.id, "algorithm": a.data.get("algorithm"),
                       "variant": a.data.get("variant"), "routine": rid}
                      for a in algos.get(rid, [])]  # fmt: skip
        ts = sorted(topics.values(), key=lambda t: (-t["strength"], t["topic"]))
        out.append({"name": name, "routines": len(rids), "topics": ts, "algorithms": found})
    return out


def entries(facts: Facts, groups: list[tuple[str, list[str]]]) -> dict[str, str]:
    got: dict[str, str] = {}
    for _name, rids in groups:
        for rid in rids:
            dg = data_kb._digest(facts, rid)
            m = dg.matched if dg is not None else None
            if m is not None:
                got.update({k: v for k, v in m.entries().items() if v == "strong"})
    return got


def lines(facts: Facts, sem: dict[str, Any], by: str = "modules") -> list[str]:
    """The layer as packet lines (the head, a block per subsystem, the entries line)."""
    groups = subsystems(sem, facts, by)
    out = [HEAD]
    for g in summary(facts, groups):
        out.append(f"{g['name']} ({g['routines']} routines):")
        for t in g["topics"]:
            rs = ", ".join(t["routines"])
            out.append(f"  strong {t['strength']:.2f} kb:topic:{t['topic']}: {t['title']} [{rs}]")
        for a in g["algorithms"]:
            v = f" {a['variant']}" if a.get("variant") else ""
            out.append(f"  {a['algorithm']}{v} in {a['routine']} [{a['id']}]")
        if not g["topics"] and not g["algorithms"]:
            out.append("  no strong technique match, no known algorithm")
    out.append(data_kb._entries_line(data_kb._kb(), entries(facts, groups)))
    return out

"""The dependency graph as a view over the store: nodes, edges, groups and state.

Built fresh from facts.json and semantics.json on every call; nothing is written back.
Node ids are the store's ids: `r:$XXXX` routines, `d:$XXXX` data objects, `x:$XXXX` external
ROM entries, `q:$XXXX` unresolved indirect sites.
"""

from __future__ import annotations

import bisect
import contextlib
from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.semantics import layers
from rc64.store.records import Record, weakest


@dataclass
class Node:
    id: str
    cls: str  # routine | data | external | open | block
    label: str
    ranges: list[list[str]] = field(default_factory=list)
    kind: str | None = None
    authority: str = "derived"
    group: str | None = None
    purpose: str | None = None
    entry_states: list[dict[str, Any]] = field(default_factory=list)
    summary: dict[str, str] = field(default_factory=dict)
    questions: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)

    def as_json(self) -> dict[str, Any]:
        out = {
            "id": self.id,
            "class": self.cls,
            "label": self.label,
            "ranges": self.ranges,
            "kind": self.kind,
            "authority": self.authority,
            "group": self.group,
            "purpose": self.purpose,
            "entry_states": self.entry_states,
            "summary": self.summary,
            "questions": self.questions,
        }
        out.update(self.extra)
        return out


@dataclass
class Edge:
    src: str
    dst: str
    kind: str
    authority: str = "derived"
    sites: list[str] = field(default_factory=list)
    writer: list[str] = field(default_factory=list)
    note: str | None = None

    def as_json(self) -> dict[str, Any]:
        return {
            "src": self.src,
            "dst": self.dst,
            "kind": self.kind,
            "authority": self.authority,
            "sites": self.sites,
            "writer": self.writer,
            "note": self.note,
        }


@dataclass
class Graph:
    nodes: dict[str, Node] = field(default_factory=dict)
    edges: list[Edge] = field(default_factory=list)
    groups: dict[str, list[str]] = field(default_factory=dict)
    roots: list[str] = field(default_factory=list)
    handlers: list[str] = field(default_factory=list)
    dangling: list[Edge] = field(default_factory=list)

    def as_json(self) -> dict[str, Any]:
        return {
            "nodes": [self.nodes[k].as_json() for k in sorted(self.nodes)],
            "edges": [
                e.as_json() for e in sorted(self.edges, key=lambda e: (e.src, e.dst, e.kind))
            ],
            "groups": {k: sorted(v) for k, v in sorted(self.groups.items())},
            "roots": sorted(self.roots),
            "interrupt_handlers": sorted(self.handlers),
        }


def build(facts: Facts) -> Graph:
    g = Graph()
    labels = facts.labels()
    sem = facts.semantics
    routines = facts.of("routine")
    block_owner: dict[int, str] = {}
    for r in routines:
        for b in r.data["blocks"]:
            block_owner[parse_hex(b)] = r.id
    ins_owner: dict[int, str] = {}
    for b in facts.of("block"):
        own = block_owner.get(parse_hex(b.data["start"]))
        for a in b.data["ins"]:
            if own:
                ins_owner[parse_hex(a)] = own
    shared = {parse_hex(s.data["block"]): s.data["shared_by"] for s in facts.of("shared_tail")}
    # an instruction in a shared tail acts for every routine that shares it
    ins_owners: dict[int, list[str]] = {a: [o] for a, o in ins_owner.items()}
    for b in facts.of("block"):
        sharers = shared.get(parse_hex(b.data["start"]))
        if sharers:
            for a in b.data["ins"]:
                ins_owners[parse_hex(a)] = list(sharers)
    states: dict[str, list[dict[str, Any]]] = {}
    for es in facts.of("entry_state"):
        states.setdefault(es.data["routine"], []).append(
            {"context": es.data.get("context", []), "state": es.data.get("state", {})}
        )
    summaries = {s.data["routine"]: s.data.get("cells", {}) for s in facts.of("summary")}
    unknowns_by_addr: dict[int, list[str]] = {}
    for r in facts.records if not layers.answered(sem) else ():
        if r.type.startswith("unknown.") and str(r.data.get("where", "")).startswith("$"):
            with contextlib.suppress(ValueError):
                unknowns_by_addr.setdefault(parse_hex(r.data["where"]), []).append(r.data["why"])
    for r in routines:
        e = parse_hex(r.data["entry"])
        s = sem.get(r.id, {}) if isinstance(sem.get(r.id), dict) else {}
        qs = []
        for lo, hi in ((parse_hex(a), parse_hex(b)) for a, b in r.data["ranges"]):
            for a, msgs in unknowns_by_addr.items():
                if lo <= a < hi:
                    qs += msgs
        g.nodes[r.id] = Node(
            r.id,
            "routine",
            labels.get(e, f"sub_{e:04x}"),
            r.data["ranges"],
            r.data["kind"],
            r.authority,
            s.get("group"),
            s.get("purpose"),
            states.get(r.id, []),
            summaries.get(r.id, {}),
            sorted(set(qs)),
            {"no_return": r.data.get("no_return", False), "shared_tails": r.data.get("shared", [])},
        )
        if r.data["kind"] == "program":
            g.roots.append(r.id)
        if r.data["kind"] == "handler":
            g.handlers.append(r.id)
    edges: dict[tuple[str, str, str], Edge] = {}

    def add(
        src: str,
        dst: str,
        kind: str,
        auth: str,
        site: str,
        writer: str | None = None,
        note: str | None = None,
    ) -> None:
        key = (src, dst, kind)
        ed = edges.get(key)
        if ed is None:
            ed = edges[key] = Edge(src, dst, kind, auth, [], [], note)
        if site not in ed.sites:
            ed.sites.append(site)
        if writer and writer not in ed.writer:
            ed.writer.append(writer)
        if auth == "inferred":
            ed.authority = "inferred"

    # Shared tails (blocks reachable from several entries, owned by none) are nodes of their own,
    # one per set of sharers: each sharer enters the tail, and the tail's own edges leave from it.
    blocks_at = {parse_hex(b.data["start"]): b for b in facts.of("block")}
    by_sharers: dict[frozenset[str], list[int]] = {}
    for blk, sh in shared.items():
        by_sharers.setdefault(frozenset(sh), []).append(blk)
    for sh, bs in by_sharers.items():
        first = min(bs)
        tid = f"t:{hx(first)}"
        ranges = [
            [blocks_at[b].data["start"], blocks_at[b].data["end"]]
            for b in sorted(bs)
            if b in blocks_at
        ]
        auths = [blocks_at[b].authority for b in bs if b in blocks_at]
        g.nodes[tid] = Node(
            tid,
            "routine",
            f"shared {labels.get(first, hx(first))}",
            ranges,
            kind="shared_tail",
            authority=weakest(*auths) if auths else "derived",
        )
        for b in bs:
            for a in blocks_at[b].data["ins"] if b in blocks_at else []:
                ins_owners[parse_hex(a)] = [tid]
        for owner in sorted(sh):
            if owner in g.nodes:
                add(owner, tid, "enters", "derived", hx(first))
    # Edges leave from the routine, or from the shared tail, that holds the instruction.
    for er in facts.of("edge"):
        src_a, dst_a = parse_hex(er.data["src"]), parse_hex(er.data["dst"])
        kind = er.data["kind"]
        for src in ins_owners.get(src_a, []):
            if er.data.get("external"):
                xid = f"x:{hx(dst_a)}"
                name = er.data.get("symbol") or labels.get(dst_a) or hx(dst_a)
                g.nodes.setdefault(xid, Node(xid, "external", name, kind=er.data.get("rom")))
                add(src, xid, kind if kind != "jump" else "tail_call", er.authority, er.data["src"])
            elif kind in ("call", "indirect_jump", "rts_dispatch"):
                dst = f"r:{hx(dst_a)}"
                if dst in g.nodes:
                    add(src, dst, kind, er.authority, er.data["src"], er.data.get("via"))
    for t in facts.of("tail_call"):
        add(f"r:{t.data['from']}", f"r:{t.data['to']}", "tail_call", t.authority, t.data["src"])
    # vector writers: which routine installs which target
    for v in facts.of("vector_value"):
        tgt = f"r:{v.data['target']}"
        for w in v.data.get("writers", []):
            for wr in ins_owners.get(parse_hex(w), []):
                if wr in g.nodes and tgt in g.nodes:
                    add(wr, tgt, "vector_install", v.authority, w, w, f"via {v.data['cell']}")
    # unresolved indirect sites
    resolved = {
        parse_hex(e.data["src"])
        for e in facts.of("edge")
        if e.data["kind"] in ("indirect_jump", "rts_dispatch")
    }
    ins = facts.ins()
    for a, d in sorted(ins.items()):
        if d["mn"] == "jmp" and d["mode"] == "ind" and a not in resolved and a in ins_owners:
            qid = f"q:{hx(a)}"
            g.nodes[qid] = Node(
                qid,
                "open",
                f"JMP (${d['op']:04X}) ?",
                kind="indirect_jump",
                authority="inferred",
                questions=unknowns_by_addr.get(a, ["no target found yet"]),
            )
            for own in ins_owners[a]:
                add(own, qid, "indirect_jump", "inferred", hx(a))
    # data objects used by routines
    objs = sorted(facts.of("object"), key=lambda o: parse_hex(o.data["start"]))
    starts = [parse_hex(o.data["start"]) for o in objs]
    for x in facts.of("xref"):
        for src in ins_owners.get(parse_hex(x.data["site"]), []):
            _data_edges(g, x, src, objs, starts, labels, add)
    for sid, owners in shared.items():
        for own in owners:
            if own in g.nodes:
                g.nodes[own].extra.setdefault("shares", []).append(hx(sid))
    # islands: code nothing reaches, grey, with whatever could reach them
    dead = {d.data["island"]: d.data["class"] for d in facts.of("dead_code_class")}
    for isl in facts.of("island"):
        iid = f"i:{isl.data['start']}"
        g.nodes[iid] = Node(
            iid,
            "island",
            labels.get(parse_hex(isl.data["start"]), f"island_{isl.data['start'][1:].lower()}"),
            [[isl.data["start"], isl.data["end"]]],
            dead.get(isl.id, "referenced"),
            "inferred",
            extra={"dead": isl.id in dead, "score": isl.data.get("score")},
        )
        for c in isl.data.get("calls", []):
            if f"r:{c}" in g.nodes:
                add(iid, f"r:{c}", "call", "inferred", isl.data["start"])
    for ref in facts.of("island_ref"):
        iid = f"i:{ref.data['island'].split(':', 1)[1]}"
        for c in ref.data.get("cites", []) or [ref.data["at"]]:
            for own in ins_owners.get(parse_hex(c), []):
                add(own, iid, "island_ref", "inferred", c, note=ref.data["kind"])
    # claims the arbiter parked: diamonds, so they are seen
    for pk in facts.of("parked"):
        pid = f"p:{pk.data['start']}"
        g.nodes[pid] = Node(
            pid,
            "open",
            f"parked {pk.data.get('kind') or 'claim'}",
            [[pk.data["start"], pk.data["end"]]],
            kind="parked",
            authority="inferred",
            questions=[pk.data["why"]],
        )
    # a call whose callee runs under a different banking ($01) than the program start says so
    seed_port = next((s.data.get("cells", {}).get("$0001") for s in facts.of("seed_state")), None)
    port_at: dict[tuple[str, str], str] = {}
    for es in facts.of("entry_state"):
        port = es.data.get("state", {}).get("$0001")
        for c in es.data.get("context", []):
            site = c.split("<")[0]
            if port and (seed_port is None or port != f"${int(seed_port):02X}"):
                port_at[(site, es.data["routine"])] = port
    for ed in edges.values():
        if ed.kind != "call":
            continue
        ports = sorted({port_at[(s, ed.dst)] for s in ed.sites if (s, ed.dst) in port_at})
        if ports:
            ed.note = ((ed.note or "") + " $01=" + "/".join(ports)).strip()
    # an edge whose end has no node (a routine the arbiter parked) is reported, not drawn
    g.edges = [ed for ed in edges.values() if ed.src in g.nodes and ed.dst in g.nodes]
    g.dangling = [ed for ed in edges.values() if ed.src not in g.nodes or ed.dst not in g.nodes]
    for nid, n in g.nodes.items():
        if n.group:
            g.groups.setdefault(n.group, []).append(nid)
    for scc in facts.of("scc"):
        if len(scc.data["members"]) > 1:
            names = [g.nodes[m].label if m in g.nodes else m for m in scc.data["members"]]
            g.groups.setdefault("recursive: " + ", ".join(names), []).extend(scc.data["members"])
    return g


def routine_view(facts: Facts, rid: str) -> Graph:
    """Blocks of one routine plus its callers, callees and data neighbours."""
    full = build(facts)
    g = Graph()
    if rid not in full.nodes:
        return g
    g.nodes[rid] = full.nodes[rid]
    for e in full.edges:
        if rid in (e.src, e.dst):
            g.edges.append(e)
            for n in (e.src, e.dst):
                if n in full.nodes:
                    g.nodes[n] = full.nodes[n]
    r = next(x for x in facts.of("routine") if x.id == rid)
    blocks = {b.data["start"]: b for b in facts.of("block")}
    for b in r.data["blocks"] + r.data.get("shared", []):
        blk = blocks.get(b)
        if blk is None:
            continue
        bid = f"b:{b}"
        g.nodes[bid] = Node(
            bid, "block", f"{b}-{blk.data['end']}", [[b, blk.data["end"]]], authority=blk.authority
        )
        for t, kind in blk.data["succ"]:
            if t in blocks and (t in r.data["blocks"] or t in r.data.get("shared", [])):
                g.edges.append(Edge(bid, f"b:{t}", kind, blk.authority))
    return g


def _data_edges(
    g: Graph,
    x: Record,
    src: str,
    objs: list[Record],
    starts: list[int],
    labels: dict[int, str],
    add: Any,
) -> None:
    """Edges from routine `src` to the data objects one access `x` touches."""
    for lo, _hi in ((parse_hex(a), parse_hex(b)) for a, b in x.data.get("ranges", [])):
        i = bisect.bisect_right(starts, lo) - 1
        if i < 0:
            continue
        o = objs[i]
        if o.data["class"] != "data" or not (lo < parse_hex(o.data["end"])):
            continue
        os_ = parse_hex(o.data["start"])
        if o.id not in g.nodes:
            size = parse_hex(o.data["end"]) - os_
            g.nodes[o.id] = Node(
                o.id,
                "data",
                labels.get(os_, o.id),
                [[o.data["start"], o.data["end"]]],
                o.data.get("kind"),
                o.authority,
                extra={
                    "size": size,
                    "size_evidence": o.data.get("bounds", {}).get("end", {}).get("basis"),
                },
            )
        kind = (
            "writes"
            if x.data["kind"] == "write"
            else "modifies"
            if x.data["kind"] == "modify"
            else "reads"
        )
        add(src, o.id, kind, x.authority, x.data["site"])

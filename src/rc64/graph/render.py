"""Mermaid, DOT and JSON renderings of the dependency graph (docs/DEPENDENCY_GRAPH.md,
docs/graph.dot, docs/graph.json)."""

from __future__ import annotations

import json
import re

from rc64.graph.model import Edge, Graph, Node

SPLIT = 40
_ID = re.compile(r"[^A-Za-z0-9_]")


def nid(i: str) -> str:
    return _ID.sub("_", i.replace("$", "").replace(":", "_"))


def _label(n: Node) -> str:
    # a routine or shared tail is named by its entry (the id), not its lowest range: a routine
    # can own code below its entry
    rng = n.id[2:] if n.id[:2] in ("r:", "t:", "i:") else (f"{n.ranges[0][0]}" if n.ranges else "")
    if n.cls == "data":
        size = n.extra.get("size")
        ev = n.extra.get("size_evidence")
        bits = [n.kind or "data", f"{size} bytes" if size else "", ev or ""]
        return f"{n.label}<br/>{rng} {' '.join(b for b in bits if b)}"
    if n.cls == "external":
        return f"{n.label}<br/>{n.id[2:]} {n.kind or 'ROM'}"
    if n.cls == "open":
        return f"{n.label}<br/>{n.questions[0][:60] if n.questions else ''}"
    if n.cls == "island":
        return f"{n.label}<br/>{rng or n.id[2:]} island: {n.kind}"
    tail = f"<br/>{n.purpose[:50]}" if n.purpose else ""
    return f"{n.label}<br/>{rng}{tail}"


def _shape(n: Node) -> tuple[str, str]:
    if n.cls == "data":
        return "[(", ")]"
    if n.cls == "external":
        return "[[", "]]"
    if n.cls == "open":
        return "{", "}"
    if n.cls == "island":
        return "[/", "/]"
    return "[", "]"


ARROW = {
    "call": "-->",
    "tail_call": "==>",
    "enters": "==>",
    "indirect_jump": "-.->",
    "rts_dispatch": "-.->",
    "vector_install": "-.->",
    "reads": "-->",
    "writes": "-->",
    "modifies": "-->",
    "fallthrough": "-->",
    "branch": "-->",
    "jump": "==>",
    "island_ref": "-.->",
}


def mermaid(g: Graph, title: str = "") -> str:
    lines = ["flowchart TD"]
    for k in sorted(g.nodes):
        n = g.nodes[k]
        a, b = _shape(n)
        text = _label(n).replace('"', "'")
        lines.append(f'  {nid(k)}{a}"{text}"{b}')
    for e in sorted(g.edges, key=lambda e: (e.src, e.dst, e.kind)):
        arrow = ARROW.get(e.kind, "-->")
        if e.authority == "inferred" and arrow == "-->":
            arrow = "-.->"
        label = e.kind if e.kind not in ("call", "fallthrough") else ""
        if e.note:
            label = f"{label} {e.note}".strip()
        mid = f"|{label}|" if label else ""
        lines.append(f"  {nid(e.src)} {arrow}{mid} {nid(e.dst)}")
    styles = {
        "routine": "fill:#eef,stroke:#446",
        "data": "fill:#efe,stroke:#464",
        "external": "fill:#eee,stroke:#888",
        "open": "fill:#fee,stroke:#a44",
    }
    for cls, st in styles.items():
        lines.append(f"  classDef {cls} {st}")
        members = [nid(k) for k, n in g.nodes.items() if n.cls == cls]
        if members:
            lines.append(f"  class {','.join(sorted(members))} {cls}")
    inferred = [nid(k) for k, n in g.nodes.items() if n.authority == "inferred"]
    lines.append("  classDef inferred stroke-dasharray: 4 3")
    if inferred:
        lines.append(f"  class {','.join(sorted(inferred))} inferred")
    roots = [nid(k) for k in g.roots if k in g.nodes]
    if roots:
        lines.append("  classDef root stroke-width:3px")
        lines.append(f"  class {','.join(sorted(roots))} root")
    irqs = [nid(k) for k in g.handlers if k in g.nodes]
    if irqs:
        lines.append("  classDef irq fill:#ffe,stroke:#a80,stroke-width:2px")
        lines.append(f"  class {','.join(sorted(irqs))} irq")
    dead = [nid(k) for k, n in g.nodes.items() if n.extra.get("dead") or n.cls == "island"]
    if dead:
        lines.append("  classDef dead fill:#ddd,color:#777")
        lines.append(f"  class {','.join(sorted(dead))} dead")
    return "\n".join(lines)


def program_level(g: Graph) -> Graph:
    """Groups (or SCCs) as nodes; ungrouped routines stay themselves; data and externals drop."""
    out = Graph(roots=g.roots, handlers=g.handlers)
    member: dict[str, str] = {}
    for grp, ms in g.groups.items():
        for m in ms:
            member[m] = f"g:{grp}"
        out.nodes[f"g:{grp}"] = Node(
            f"g:{grp}", "routine", grp, kind="group", extra={"members": len(ms)}
        )
    for k, n in g.nodes.items():
        if n.cls == "routine" and k not in member:
            out.nodes[k] = n
    seen = set()
    for e in g.edges:
        if e.kind not in (
            "call",
            "tail_call",
            "indirect_jump",
            "rts_dispatch",
            "vector_install",
            "enters",
        ):
            continue
        a, b = member.get(e.src, e.src), member.get(e.dst, e.dst)
        if a == b or a not in out.nodes or b not in out.nodes or (a, b, e.kind) in seen:
            continue
        seen.add((a, b, e.kind))
        out.edges.append(Edge(a, b, e.kind, e.authority))
    return out


def module_chunks(g: Graph) -> list[Graph]:
    """The module-level graph, split into chunks of at most SPLIT routines."""
    rs = sorted(k for k, n in g.nodes.items() if n.cls == "routine")
    if len(rs) <= SPLIT:
        return [g]
    out = []
    for i in range(0, len(rs), SPLIT):
        keep = set(rs[i : i + SPLIT])
        sub = Graph()
        for e in g.edges:
            if e.src in keep:
                sub.edges.append(e)
                for n in (e.src, e.dst):
                    sub.nodes[n] = g.nodes[n]
        for k in keep:
            sub.nodes[k] = g.nodes[k]
        out.append(sub)
    return out


def markdown(g: Graph, title: str) -> str:
    prog = program_level(g)
    parts = [
        f"# {title}: dependency graph",
        "",
        "Rendered by `rc64 graph` from `.rc64/facts.json` and `.rc64/semantics.json`. "
        "Regenerated on every run; do not edit.",
        "",
        "Legend: rectangles are routines (thick outline: program entry; yellow: interrupt "
        "handler), cylinders data objects, double boxes ROM entries, diamonds unresolved "
        "indirect jumps and parked claims, grey slanted boxes islands (code nothing reaches). "
        "Dashed lines and outlines are inferred; `==>` is a tail call or jump; a `$01=` label "
        "on a call is the banking the callee runs under.",
        "",
        "## Program",
        "",
        "```mermaid",
        mermaid(prog),
        "```",
        "",
    ]
    chunks = module_chunks(g)
    for i, c in enumerate(chunks):
        head = "## Routines and data" + (f" ({i + 1} of {len(chunks)})" if len(chunks) > 1 else "")
        parts += [head, "", "```mermaid", mermaid(c), "```", ""]
    open_ = [n for n in g.nodes.values() if n.questions]
    if open_:
        parts += ["## Open questions", ""]
        for n in sorted(open_, key=lambda n: n.id):
            for q in n.questions:
                parts.append(f"- **{n.label}** ({n.id}): {q}")
        parts.append("")
    return "\n".join(parts)


def dot(g: Graph) -> str:
    lines = ["digraph program {", "  rankdir=TB;", "  node [fontname=monospace fontsize=10];"]
    shape = {
        "routine": "box",
        "data": "cylinder",
        "external": "box3d",
        "open": "diamond",
        "block": "box",
        "island": "parallelogram",
    }
    for k in sorted(g.nodes):
        n = g.nodes[k]
        style = ' style="dashed"' if n.authority == "inferred" else ""
        label = _label(n).replace("<br/>", "\\n").replace('"', "'")
        lines.append(f'  {nid(k)} [shape={shape[n.cls]} label="{label}"{style}];')
    for e in sorted(g.edges, key=lambda e: (e.src, e.dst, e.kind)):
        style = (
            ' style="dashed"'
            if e.authority == "inferred"
            or e.kind in ("indirect_jump", "rts_dispatch", "vector_install")
            else ""
        )
        lines.append(f'  {nid(e.src)} -> {nid(e.dst)} [label="{e.kind}"{style}];')
    lines.append("}")
    return "\n".join(lines) + "\n"


def to_json(g: Graph) -> str:
    return json.dumps(g.as_json(), indent=1) + "\n"

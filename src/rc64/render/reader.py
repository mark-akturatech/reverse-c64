"""What a reader of the source knows the program's places by.

The generated pages name what the source names. Padding, bytes nobody uses and code nothing
calls have at most a tool's name, which the source does not print when nothing refers to it: the
pages describe them instead.
"""

from __future__ import annotations

from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.render.output import Output

NAMELESS_KINDS = ("padding", "basic_stub", "basic_program")


def tool_named(facts: Facts) -> dict[int, str]:
    return {parse_hex(r.data["addr"]): str(r.data["name"]) for t in ("label", "label_under_io")
            for r in facts.of(t) if r.data.get("tier") in ("auto", "derived")}  # fmt: skip


def names(facts: Facts, out: Output) -> dict[int, str]:
    """The names at byte positions without those only a tool gave to something the rendered
    source `out` does not name, or that has no name to a reader."""
    tools, gone = tool_named(facts), set(out.dropped)
    kinds = {parse_hex(o.data["start"]): o.data for o in facts.of("object")}
    got = {}
    for a, n in out.names.items():
        o = kinds.get(a) or {}
        nameless = o.get("class") == "unknown" or o.get("kind") in NAMELESS_KINDS
        if tools.get(a) != n or (n not in gone and not nameless):
            got[a] = n
    return got


def describe(o: Any) -> str:
    """An object with no name, in words."""
    d = o.data if hasattr(o, "data") else o
    kind = str(d.get("kind") or "").replace("_", " ")
    if kind.startswith("basic"):
        return "the BASIC start line"
    if kind == "padding":
        return "padding"
    if d.get("class") == "code":
        return "code nothing is seen to run"
    return f"unused {kind}".strip() if kind else "unused bytes"


def graph(facts: Facts, out: Output, g: Any) -> None:
    """The nodes of a dependency graph under the names a reader knows, the rest described."""
    known, tools = names(facts, out), tool_named(facts)
    back = {n: a for a, n in tools.items() if a not in known}
    by = facts.by_id()
    for n in g.nodes.values():
        a = back.get(n.label)
        if a is None:
            continue
        o = by.get(n.id)
        if n.cls == "island" or (o is not None and o.data.get("class") == "code"):
            n.label = f"code at {hx(a)}"
        else:
            n.label = f"{describe(o) if o is not None else 'cell'} at {hx(a)}"

"""The doc generators `rc64 docs` runs, in order: memory map, data formats, verification.

All three are generated from the stores with no prose; each returns the files it wrote and
notes about inputs that were absent (no layouts, no interrupt chain), which the command prints
instead of failing.
"""

from __future__ import annotations

from typing import Any

from rc64 import coverage
from rc64.render import data_formats, memory_map, reader, source, verification
from rc64.render.output import Output
from rc64.render.registry import Entry

GIVEN = frozenset({"facts", "workspace"})


def _write(ctx: dict[str, Any], name: str, text: str) -> None:
    ws = ctx["workspace"]
    ws.docs_dir.mkdir(exist_ok=True)
    (ws.docs_dir / name).write_text(text)
    ctx.setdefault("written", []).append(ws.docs_dir / name)


def _source(ctx: dict[str, Any]) -> Output:
    """The source as it is written: the pages name what it names."""
    if "source" not in ctx:
        ctx["source"] = source.Renderer(ctx["facts"]).render(ctx["title"])
    got: Output = ctx["source"]
    return got


def _memory_map(ctx: dict[str, Any]) -> None:
    facts = ctx["facts"]
    out = _source(ctx)
    cov = coverage.build(ctx["workspace"], facts)
    m = memory_map.build(facts, out.items, reader.names(facts, out), cov)
    _write(ctx, "MEMORY_MAP.md", memory_map.markdown(ctx["title"], m))
    _write(ctx, "memory_map.json", memory_map.to_json(m))
    if not facts.of("irq_chain"):
        ctx.setdefault("notes", []).append("no interrupt chain records: no raster slot table")
    if not facts.of("extent"):
        ctx.setdefault("notes", []).append("no extent records: rows carry no extent class")


def _data_formats(ctx: dict[str, Any]) -> None:
    facts = ctx["facts"]
    names = reader.names(facts, _source(ctx))
    _write(ctx, "DATA_FORMATS.md", data_formats.markdown(ctx["title"], facts, names))
    if not any(r.data.get("source") != "none" for r in facts.of("layout")):
        ctx.setdefault("notes", []).append("no layout records: every data object is still open")


def _verification(ctx: dict[str, Any]) -> None:
    ws = ctx["workspace"]
    _write(ctx, "VERIFICATION.md", verification.markdown(ctx["title"], ws, ctx["facts"]))
    if verification.gate(ws)["status"] == "not run":
        ctx.setdefault("notes", []).append("the byte gate has not run: `rc64 verify`")


GENERATORS = [
    Entry(
        "memory_map", 1, frozenset({"facts", "workspace"}), frozenset({"memory_map"}), _memory_map
    ),
    Entry("data_formats", 1, frozenset({"facts"}), frozenset({"data_formats"}), _data_formats),
    Entry(
        "verification",
        1,
        frozenset({"facts", "workspace"}),
        frozenset({"verification"}),
        _verification,
    ),
]

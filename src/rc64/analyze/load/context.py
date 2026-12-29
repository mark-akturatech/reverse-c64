"""A part's context: the program that loads it, as the part's analysis sees it (disk-parts
design, re-check R1-R5).

A part (a file another program of a disk loads and runs) is analysed in a workspace of its own
whose image holds only the part's bytes. What the loading program contributes comes from
`.rc64/context.json`, written by the container run (`rc64.parts`) from the loading program's
facts: its loaded ranges outside the part, its labels, its routines' summaries, its entries
into the part's range and the cells its states agree on there. The context is never loaded into
the image, so nothing decodes, owns or renders it: its ranges are classed `context`, a transfer
into it is an external edge naming the loading program's label, and the state after a call
into it takes the loading program's summary (the no-summary unknown when there is none).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.base import StoreView
from rc64.analyze.state.summaries import Summary, from_record
from rc64.analyze.util import parse_hex


@dataclass
class Context:
    part: dict[str, Any]  # file, index, role, load, end, loaded_by, sites, authority
    decode: bool = True  # False for a data part: its bytes are never decoded
    ranges: list[tuple[int, int]] = field(default_factory=list)  # (start, end exclusive)
    labels: dict[int, str] = field(default_factory=dict)
    summaries: dict[int, dict[str, Any]] = field(default_factory=dict)  # summary record data
    entries: list[dict[str, Any]] = field(default_factory=list)
    seed: dict[str, Any] = field(default_factory=dict)
    _parsed: dict[int, Summary] = field(default_factory=dict)

    @staticmethod
    def from_json(obj: dict[str, Any]) -> Context:
        return Context(
            part=dict(obj["part"]),
            decode=bool(obj.get("decode", True)),
            ranges=[(parse_hex(s), parse_hex(e)) for s, e in obj.get("ranges", [])],
            labels={parse_hex(k): str(v) for k, v in (obj.get("labels") or {}).items()},
            summaries={parse_hex(k): v for k, v in (obj.get("summaries") or {}).items()},
            entries=list(obj.get("entries") or []),
            seed=dict(obj.get("seed") or {}),
        )

    def covers(self, a: int) -> bool:
        return any(s <= a < e for s, e in self.ranges)

    def summary(self, a: int) -> Summary:
        """What a call to `a` does: the loading program's summary there, or the no-summary
        unknown (registers, D and I unknown, every cell it may reach written)."""
        got = self._parsed.get(a)
        if got is None:
            rec = self.summaries.get(a)
            got = from_record(rec) if rec is not None else from_record(None)
            self._parsed[a] = got
        return got


def of(view: StoreView) -> Context | None:
    c = view.artifact("context")
    return c if isinstance(c, Context) else None


def stores(view: StoreView, oracle: dict[int, Any], env: Any) -> list[tuple[int, int, Any]]:
    """(site, cell, state after) for each cell the summary of a transfer into the loading
    program writes, where the summary says what (`copies X`: the site's X): the stores a
    `ldx #<h / ldy #>h / jmp install` into a loader routine makes, for the vector passes."""
    from rc64.analyze.state.summaries import resolve_sym  # noqa: PLC0415

    part = of(view)
    if part is None:
        return []
    out: list[tuple[int, int, Any]] = []
    for x in view.of("xref"):
        if x.data["mn"] not in ("jmp", "jsr") or x.data["mode"] != "abs":
            continue
        site, t = parse_hex(x.data["site"]), parse_hex(x.data["base"])
        if x.authority == "inferred" or not part.covers(t):
            continue
        st = oracle.get(site)
        s = part.summary(t)
        if st is None or not s.cells:
            continue
        post = st.copy()
        post.mem.update({c: resolve_sym(v, st, env) for c, v in s.cells.items()})
        out += [(site, c, post) for c in sorted(s.cells)]
    return out

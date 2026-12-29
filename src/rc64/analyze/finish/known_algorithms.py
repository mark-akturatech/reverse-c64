"""The `known_algorithms` finish pass: which known algorithm a routine, or a loop in it,
implements, with its inputs and outputs.

Per routine it builds the routine view (`algorithms.view`) and runs every rule over each of the
routine's loops, innermost first, and over the whole routine. A rule matches only where its
data flow holds; the catalogue's reference shapes (KB table `algorithms`, read from KB snippets)
never make a match: a match cites the snippets whose shape the program's code contains around
the match (`references`). Matches of one algorithm that share a rule site keep the innermost.
One `algorithm_match` per match, `inferred`, at the loop header or the routine entry.

Inputs and outputs are checked against the routine's `routine_context`: an input cell the
routine does not read before writing it is marked `read_first: false`, an input it also writes
`also_written`; an output cell outside its writes is listed under `outside_writes` (a rule
fault the tests catch). No names: the AI layer names; a match is evidence for it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from rc64 import kbdata
from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.finish.algorithms import graphics, maths, shape, text
from rc64.analyze.finish.algorithms import input as inputs
from rc64.analyze.finish.algorithms.match import Ctx, Match
from rc64.analyze.finish.algorithms.view import RoutineView
from rc64.analyze.util import hx, parse_hex
from rc64.store.records import Record

Rule = Callable[[RoutineView, Any, Ctx], list[Match]]
RULES: tuple[Rule, ...] = (
    maths.multiply,
    maths.quarter_square,
    maths.divide,
    maths.prng,
    maths.bcd_add,
    maths.checksum,
    text.hex_print,
    text.decimal_print,
    inputs.joystick_decode,
    inputs.keyboard_scan,
    graphics.sprite_sort,
    graphics.line_draw,
    graphics.circle_draw,
)
FAMILY = {
    "multiply_8x8": "maths", "multiply_16": "maths", "divide": "maths", "prng": "maths",
    "bcd_add": "maths", "checksum": "maths", "hex_print": "text", "decimal_print": "text",
    "joystick_decode": "input", "keyboard_scan": "input", "sprite_sort": "graphics",
    "line_draw": "graphics", "circle_draw": "graphics",
}  # fmt: skip


def catalogue() -> list[dict[str, Any]]:
    try:
        return list(kbdata.table("algorithms")["algorithms"])
    except kbdata.KBMissing:
        return []


class KnownAlgorithms(Pass):
    name = "known_algorithms"
    stage = "finish"
    needs = frozenset(
        {"routine", "block", "ins", "loop", "xref", "routine_shape", "routine_context"}
    )
    uses = frozenset({"shape_family", "copy", "fill", "patched_ins"})
    produces = frozenset({"algorithm_match"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        blocks = {b.data["start"]: b.data for b in view.of("block")}
        ins = {i.data["addr"]: i.data for i in view.of("ins")}
        loops: dict[str, list[dict[str, Any]]] = {}
        loop_ids: dict[str, str] = {}
        for lp in view.of("loop"):
            loops.setdefault(lp.data["routine"], []).append(lp.data)
            loop_ids[lp.data["header"] + lp.data["routine"]] = lp.id
        routines = {r.id: r for r in view.of("routine")}
        views: dict[str, RoutineView | None] = {}

        def view_of(rid: str) -> RoutineView | None:
            if rid not in views:
                r = routines.get(rid)
                views[rid] = (
                    None
                    if r is None
                    else RoutineView.build(rid, r.data, blocks, ins, loops.get(rid, []))
                )
            return views[rid]

        c = Ctx(
            _xref_ranges(view),
            _reader(view),
            view_of,
            frozenset(
                parse_hex(s) for t in ("copy", "fill") for r in view.of(t) for s in r.data["sites"]
            ),
            frozenset(parse_hex(p.data["ins"]) for p in view.of("patched_ins")),
        )
        order = sorted(routines, key=lambda k: parse_hex(routines[k].data["entry"]))
        if blocks:  # program-wide facts over every block (handlers' shared code included)
            whole = {"entry": min(blocks, key=parse_hex), "blocks": sorted(blocks)}
            prog = [RoutineView.build("program", whole, blocks, ins, [])]
            c.port_cells = inputs.port_cells(prog)
            c.sprite_y = graphics.sprite_y_sources(prog)
        refs = _references(ins)
        shapes = {s.data["routine"]: s for s in view.of("routine_shape")}
        family = {m: f.id for f in view.of("shape_family") for m in f.data["members"]}
        contexts = {x.data["routine"]: x.data for x in view.of("routine_context")}
        seen_ids: set[str] = set()
        for rid in order:
            v = view_of(rid)
            if v is None or not v.ins:
                continue
            for m in _matches(v, c):
                rid_ = f"algorithm_match:{m.algorithm}:{hx(m.region.at)}"
                if rid_ in seen_ids:
                    continue
                seen_ids.add(rid_)
                where = m.region.loop
                lid = loop_ids.get(where["header"] + rid) if where else None
                ctxd = contexts.get(rid, {})
                data = {
                    "algorithm": m.algorithm,
                    "family": FAMILY[m.algorithm],
                    "variant": m.variant,
                    "routine": rid,
                    "at": hx(m.region.at),
                    "loop": lid,
                    "rules": m.rules,
                    "inputs": [_check_in(x, ctxd, c) for x in m.inputs],
                    "outputs": [_check_out(x, ctxd, c) for x in m.outputs],
                    "shape": {
                        "hash": shape.shape_hash(
                            shape.from_ins([ins[hx(i.a)] for i in m.region.ins])
                        ),
                        "references": sorted(refs.refs_at(m)),
                        "routine_shape": (shapes[rid].data["hash"] if rid in shapes else None),
                        "shape_family": family.get(rid),
                    },
                }
                if m.detail:
                    data["detail"] = m.detail
                sup = [rid, f"routine_shape:{rid}", f"routine_context:{rid}"]
                sup += [x for x in (lid, family.get(rid)) if x]
                yield self.rec("algorithm_match", rid_, "inferred", data, sup)


def _matches(v: RoutineView, c: Ctx) -> list[Match]:
    """Every rule over every region, innermost first; one match per algorithm and site."""
    out: list[Match] = []
    for region in v.regions():
        for rule in RULES:
            for m in rule(v, region, c):
                if any(o.algorithm == m.algorithm and o.core & m.core for o in out):
                    continue
                out.append(m)
    return out


def _xref_ranges(view: StoreView) -> dict[int, list[tuple[int, int]]]:
    out: dict[int, list[tuple[int, int]]] = {}
    for x in view.of("xref"):
        d = x.data
        if d.get("index") is None and d["mode"] not in ("izy", "izx"):
            continue
        if not d.get("bounded"):
            continue
        out[parse_hex(d["site"])] = [(parse_hex(a), parse_hex(b)) for a, b in d["ranges"]]
    return out


def _reader(view: StoreView) -> Callable[[int], int | None]:
    img = view.artifact("image")
    if img is None:
        return lambda a: None
    return lambda a: img.byte(a) if img.loaded(a) else None


def _cells_of(place: dict[str, Any]) -> set[int]:
    return {parse_hex(a) for a in place.get("cells", [])}


def _in(cells_: set[int], ranges: list[list[str]]) -> set[int]:
    rs = [(parse_hex(lo), parse_hex(hi)) for lo, hi in ranges]
    return {a for a in cells_ if any(lo <= a < hi for lo, hi in rs)}


def _patched(x: dict[str, Any], c: Ctx) -> dict[str, Any]:
    if any(parse_hex(s) in c.patched for s in x["sites"]):
        return {**x, "patched": True}
    return x


def _check_in(x: dict[str, Any], ctx: dict[str, Any], c: Ctx) -> dict[str, Any]:
    cs = _cells_of(x["place"])
    if not cs or not ctx:
        return _patched(x, c)
    out = {**x, "read_first": _in(cs, ctx.get("reads", [])) == cs}
    if _in(cs, ctx.get("writes", [])):
        out["also_written"] = True
    return _patched(out, c)


def _check_out(x: dict[str, Any], ctx: dict[str, Any], c: Ctx) -> dict[str, Any]:
    cs = _cells_of(x["place"])
    if not cs or not ctx:
        return _patched(x, c)
    outside = sorted(cs - _in(cs, ctx.get("writes", [])))
    if outside:
        return _patched({**x, "outside_writes": [hx(a) for a in outside]}, c)
    return _patched(x, c)


class _Refs:
    """The catalogue's snippet shapes found in the program's code, by the addresses each
    occurrence covers."""

    def __init__(self, found: list[tuple[str, set[int]]]):
        self.found = found

    def refs_at(self, m: Match) -> set[str]:
        sites = {parse_hex(s) for s in m.core}
        return {ref for ref, addrs in self.found if addrs & sites}


def _references(ins: dict[str, dict[str, Any]]) -> _Refs:
    cat = catalogue()
    if not cat:
        return _Refs([])
    seq = sorted(ins.values(), key=lambda i: parse_hex(i["addr"]))
    lines = shape.from_ins(seq)
    addr_of: list[int | None] = []
    k = 0
    for ln in lines:
        if ln == shape.BREAK:
            addr_of.append(None)
        else:
            addr_of.append(parse_hex(seq[k]["addr"]))
            k += 1
    found = []
    for a in cat:
        for s in a["snippets"]:
            for lo, hi in shape.find(s["segments"], lines):
                found.append((s["ref"], {x for x in addr_of[lo:hi] if x is not None}))
    return _Refs(found)

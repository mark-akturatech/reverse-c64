"""Facts of use gathered per cell, and the rules over them that `cell_profiles` writes: the
write class, the lifetime webs, the seven use shapes and the open questions.
Shapes describe instructions, never meaning.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64.analyze.finish import cell_webs
from rc64.analyze.finish.cell_webs import SINGLE_EXCLUDED, Flow, WebInputs
from rc64.analyze.state.sides import MAINLINE
from rc64.analyze.util import hx, parse_hex
from rc64.store.records import Record

FLAG_PAIRS = (("pair_0_1", {0, 1}), ("pair_0_ff", {0, 0xFF}), ("pair_0_80", {0, 0x80}))
# two shapes that read the cell two ways (a stepped pointer is still a pointer)
SHAPE_DOUBT = (
    ("flag", "counter"), ("flag", "enum"), ("counter", "enum"), ("flag", "pointer"),
    ("enum", "pointer"),
)  # fmt: skip


class CellUse:
    """What the scan gathers for one cell (sets of sites per key)."""

    def __init__(self) -> None:
        self.stores: dict[int, set[int]] = {}
        self.unknown: set[int] = set()
        self.ops: dict[str, set[int]] = {}
        self.steps: dict[str, set[int]] = {}
        self.compares: dict[int, set[int]] = {}
        self.masks: dict[int, set[int]] = {}
        self.tests: set[int] = set()
        self.indexes: dict[int, set[int]] = {}
        self.copied: dict[int, set[int]] = {}
        self.partner: tuple[int, str, str, set[int]] | None = None
        self.writes: set[int] = set()  # every write site (any kind)
        self.reads: set[int] = set()
        self.wide: set[int] = set()  # indexed stores of a wide reach that hold the cell
        self.ireads: set[int] = set()  # indexed reads whose range holds the cell
        self.preads: set[int] = set()  # indirect accesses through it as a pointer
        self.cites: set[str] = set()

    def op(self, kind: str, site: int) -> None:
        self.ops.setdefault(kind, set()).add(site)
        self.writes.add(site)

    def pair(self, other: int, half: str, basis: str, sites: Iterable[int]) -> None:
        if self.partner is None:
            self.partner = (other, half, basis, set(sites))
        elif self.partner[0] == other and self.partner[2] == basis:
            self.partner[3].update(sites)


def site_map(d: dict[int, set[int]], width: int = 2) -> dict[str, list[str]]:
    return {f"${k:0{width}X}": [hx(s) for s in sorted(v)] for k, v in sorted(d.items())}


def site_list(s: Iterable[int]) -> list[str]:
    return [hx(a) for a in sorted(s)]


class ShapeRules:
    """The rules, mixed into the `cell_profiles` pass (they read its scan's tables)."""

    ps: dict[int, CellUse]
    owners: dict[int, set[str]]
    blocks: dict[int, dict[str, Any]]
    ptr: dict[int, Record]
    entry_only: set[str]
    _unlisted: int
    flow: Flow
    rid: dict[int, str]
    site_sides: dict[int, frozenset[str]]

    def _write_class(
        self, p: CellUse, writers: list[str], contexts: dict[str, Record]
    ) -> dict[str, Any]:
        if not p.writes:
            return {"write_class": "never"}
        if any(not self.owners.get(s) for s in p.writes):
            site = min(s for s in p.writes if not self.owners.get(s))
            return {"write_class": "steady", "why": {"site": hx(site), "reason": "no_routine"}}
        for w in writers:
            c = contexts.get(w)
            if c is None or c.data["phase"] != "init":
                return {"write_class": "steady", "why": {"writer": w}}
        return {"write_class": "init"}

    def _webs(
        self, cell: int, p: CellUse, readers: list[str], reading: set[str]
    ) -> list[dict[str, Any]]:
        """D8: with no routine reading the cell first, each writer by a single-address operand
        is a `local` web; otherwise one web of every routine that uses it."""
        single = {s for k, v in p.ops.items() if k not in ("indexed", "copy", "fill") for s in v}
        local = sorted({r for s in single for r in self.owners.get(s, ())})
        users = sorted({*readers, *(r for s in p.writes for r in self.owners.get(s, ()))})
        if reading or p.ireads or p.preads or not local:
            # (one web of every reader and writer: `all`, not the list again)
            return [{"all": True, "local": False}]
        webs: list[dict[str, Any]] = [{"routines": [r], "local": True} for r in local]
        rest = sorted(set(users) - set(local))
        if rest:
            webs.append({"routines": rest, "local": False})
        return webs

    def _site_webs(
        self, cell: int, p: CellUse, reading: set[str], writing: set[str]
    ) -> list[dict[str, Any]]:
        """D8 at instruction level (`cell_webs`): definitions and uses joined by reaching, one
        shared web for what crosses a routine boundary; the single web of every use (`all`)
        when a write lies outside every routine or both sides of an interrupt touch the cell."""
        one: list[dict[str, Any]] = [{"all": True, "local": False}]
        kills = {s for k, v in p.ops.items() if k not in SINGLE_EXCLUDED for s in v}
        may = {s for k, v in p.ops.items() if k in SINGLE_EXCLUDED for s in v} | p.wide
        uses = p.reads | p.ireads | p.preads
        sites = kills | may | uses
        if any(not self.owners.get(s) for s in sites):
            return one
        # an interrupt can carry a value between the two sides at any instruction: a cell whose
        # access sites run on both sides (a callee both sides call included) keeps one web
        sides = {x for s in sites for x in self.site_sides.get(s, {MAINLINE})}
        irq = len(sides) > 1
        w = WebInputs(self.rid, reading, writing, irq)
        derived = {s for k, v in p.ops.items() if k not in (*SINGLE_EXCLUDED, "store") for s in v}
        return cell_webs.webs(self.flow, cell, kills, may, uses, self.owners, w, derived) or one

    def _shapes(
        self,
        cell: int,
        p: CellUse,
        reading: set[str],
        calls: dict[str, list[tuple[int, int]]],
    ) -> dict[str, Any]:
        out: dict[str, Any] = {}
        known = set(p.stores)
        store_sites = {s for v in p.stores.values() for s in v}
        if known and not p.unknown and p.tests:
            for rule, pair in FLAG_PAIRS:
                if known <= pair:
                    out["flag"] = {"rule": rule, "sites": site_list(store_sites | p.tests)}
                    break
        steps = p.steps.get("+1", set()) | p.steps.get("-1", set())
        if steps:
            out["counter"] = {"rule": "step_1", "sites": site_list(steps)}
        if len(known) >= 3:
            out["enum"] = {"rule": "stores_3", "sites": site_list(store_sites)}
        elif len(p.compares) >= 3:
            sites = {s for v in p.compares.values() for s in v}
            out["enum"] = {"rule": "compares_3", "sites": site_list(sites)}
        if p.indexes:
            sites = {s for v in p.indexes.values() for s in v}
            out["index"] = {"rule": "indexes", "sites": site_list(sites)}
        pr = self.ptr.get(cell)
        if pr is not None:
            out["pointer"] = {"rule": "pointer_lo", "pointer": pr.id, "sites": pr.data["uses"]}
        if p.copied:
            sites = {s for v in p.copied.values() for s in v}
            out["shadow"] = {"rule": "copied", "sites": site_list(sites)}
        param = self._param(cell, reading, calls)
        if param:
            out["param"] = param
        return out

    def _param(
        self, cell: int, reading: set[str], calls: dict[str, list[tuple[int, int]]]
    ) -> dict[str, Any] | None:
        """A routine reads the cell first and every call site writes it earlier in its block."""
        routines, sites = [], set()
        p = self.ps[cell]
        for rid in sorted(reading - self.entry_only):
            cs = calls.get(rid, [])
            if not cs:
                continue
            ok = True
            for site, b in cs:
                before = [parse_hex(a) for a in self.blocks[b]["ins"]]
                before = before[: before.index(site)] if site in before else []
                if not any(a in p.writes for a in before):
                    ok = False
                    break
            if ok:
                routines.append(rid)
                sites |= {s for s, _b in cs}
        if not routines:
            return None
        return {"rule": "caller_stores", "routines": routines, "sites": site_list(sites)}

    def _open(self, p: CellUse, shapes: dict[str, Any], data: dict[str, Any]) -> list[Any]:
        out: list[Any] = []
        hi = p.partner is not None and p.partner[1] == "hi"  # (the pair's low byte decides)
        doubt = sorted({s for pair in SHAPE_DOUBT if set(pair) <= set(shapes) for s in pair})
        if doubt and not hi:
            out.append({"q": "shapes", "shapes": [s for s in shapes if s in doubt]})
        known = set(p.stores)
        if p.unknown and p.tests and known and any(known <= pair for _r, pair in FLAG_PAIRS):
            out.append({"q": "unknown_store", "shape": "flag", "sites": site_list(p.unknown)})
        if data["write_class"] == "never" and self._unlisted:
            out.append({"q": "may_be_written", "stores": self._unlisted})
        return out

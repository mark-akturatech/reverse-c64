"""A rule's result and the places its roles bind to."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.finish.algorithms.view import Ins, Region, RoutineView
from rc64.analyze.util import hx, parse_hex


@dataclass
class Ctx:
    """What a rule may read besides the routine view."""

    xref_ranges: dict[int, list[tuple[int, int]]]  # site -> cells a memory access reaches
    read: Callable[[int], int | None]  # an image byte (None outside the image)
    view_of: Callable[[str], RoutineView | None]  # another routine's view, by id
    copy_fill: frozenset[int]  # the sites of `copy` and `fill` records
    patched: frozenset[int]  # sites whose operand is patched at run time
    # program-wide, from every routine (`algorithms.program`): the cells a joystick port read
    # is stored into (cell -> port), and the cells whose values a store puts into a sprite Y
    # register (cell -> the store sites)
    port_cells: dict[int, int] = field(default_factory=dict)
    sprite_y: dict[int, set[int]] = field(default_factory=dict)


@dataclass
class Match:
    algorithm: str
    variant: str
    region: Region
    rules: list[dict[str, Any]] = field(default_factory=list)
    inputs: list[dict[str, Any]] = field(default_factory=list)
    outputs: list[dict[str, Any]] = field(default_factory=list)
    detail: dict[str, Any] = field(default_factory=dict)

    def rule(self, name: str, sites: Iterable[Ins]) -> Match:
        self.rules.append({"rule": name, "sites": sorted({i.site for i in sites})})
        return self

    def role(self, side: str, role: str, place: dict[str, Any], sites: Iterable[Ins]) -> Match:
        (self.inputs if side == "in" else self.outputs).append(
            {"role": role, "place": place, "sites": sorted({i.site for i in sites})}
        )
        return self

    @property
    def core(self) -> frozenset[str]:
        return frozenset(s for r in self.rules for s in r["sites"])


def cells(addrs: Iterable[int]) -> dict[str, Any]:
    got = sorted(set(addrs))
    return {"cells": [hx(a) for a in got]} if got else {}


def reg(*names: str) -> dict[str, Any]:
    return {"registers": list(names)}


def reach(ctx: Ctx, i: Ins) -> dict[str, Any]:
    """The cells an indexed or pointer access reaches (its xref), else its base or pointer."""
    out: dict[str, Any] = {}
    if i.cls in ("(m),y", "(m,x)") and i.cell is not None:
        out["pointer"] = [hx(i.cell), hx((i.cell + 1) & 0xFF)]
    rs = ctx.xref_ranges.get(i.a)
    if rs:
        out["ranges"] = compact([[hx(lo), hx(hi - 1)] for lo, hi in rs])
    return out or {"base": hx(i.cell or 0)}


def table(ctx: Ctx, i: Ins) -> dict[str, Any]:
    """A table an indexed access reads or writes: the cells it reaches when they are few,
    else its base (an index the analysis does not bound reaches a whole page)."""
    rs = ctx.xref_ranges.get(i.a)
    if rs and sum(hi - lo for lo, hi in rs) <= TABLE_MAX:
        return reach(ctx, i)
    return {"base": hx(i.cell or 0)}


TABLE_MAX = 64  # cells a table place lists before it gives its base instead
MAX_RANGES = 6  # more cell ranges than this print as the span that holds them


def compact(ranges: list[list[str]]) -> list[list[str]]:
    """Inclusive ranges merged where they touch; past `MAX_RANGES`, their whole span."""
    rs = sorted((parse_hex(a), parse_hex(b)) for a, b in ranges)
    out: list[list[int]] = []
    for lo, hi in rs:
        if out and lo <= out[-1][1] + 1:
            out[-1][1] = max(out[-1][1], hi)
        else:
            out.append([lo, hi])
    if len(out) > MAX_RANGES:
        out = [[out[0][0], max(h for _l, h in out)]]
    return [[hx(lo), hx(hi)] for lo, hi in out]


def merge(places: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Several places as one: lists joined, ranges compacted."""
    out: dict[str, Any] = {}
    for p in places:
        for k, val in p.items():
            have = out.setdefault(k, [])
            for x in val if isinstance(val, list) else [val]:
                if x not in have:
                    have.append(x)
    if "ranges" in out:
        out["ranges"] = compact(out["ranges"])
    if "cells" in out:
        out["cells"] = sorted(out["cells"], key=parse_hex)
    return out


def calls(addrs: Iterable[int]) -> dict[str, Any]:
    got = sorted(set(addrs))
    return {"calls": [hx(a) for a in got]} if got else {}


def kernal(addr: int, name: str) -> dict[str, Any]:
    return {"kernal": name, "addr": hx(addr)}


def chip(addr: int) -> dict[str, Any]:
    return {"chip": hx(addr)}


def is_io(a: int) -> bool:
    return 0xD000 <= a <= 0xDFFF

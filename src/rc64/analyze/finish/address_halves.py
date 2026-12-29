"""Immediates that are half of an address a routine is given or puts together,
beyond the pairs `pointers` finds stored side by side:

- both halves passed in registers to a routine that stores them in a vector or a pointer
  (`lda #<handler / ldx #>handler / jsr set_next_raster_irq`);
- a page number added to an offset on its way into a pointer's high byte
  (`lda #>screen / clc / adc offset_hi / sta ptr_hi`), when the page is the colour RAM or starts
  an object the program holds.

`address_half` records (`site`, `half`, `target`, `how`); the renderer writes `#<` and `#>` of the
name at the target, and the number when nothing has one."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64.analyze.base import StoreView
from rc64.analyze.finish.index_flow import Event, Flow
from rc64.analyze.util import hx, parse_hex

VECTORS = frozenset({0x0314, 0x0316, 0x0318, 0xFFFA, 0xFFFC, 0xFFFE})
COLOUR_RAM = 0xD800

Half = tuple[int, dict[str, Any], list[str]]


def find(view: StoreView, flow: Flow, events: dict[int, list[Event]]) -> Iterable[Half]:
    taken = {parse_hex(r.data["site"]) for r in view.of("imm_link")}
    pointers = {
        parse_hex(p.data["lo"]): p.id
        for p in view.of("pointer")
        if parse_hex(p.data["hi"]) == parse_hex(p.data["lo"]) + 1
    }
    starts = {parse_hex(o.data["start"]) for o in view.of("object")}
    out: dict[int, Half] = {}
    clash: set[int] = set()

    def put(site: int, half: str, target: int, how: str, cites: list[str]) -> None:
        data = {"site": hx(site), "half": half, "target": hx(target), "how": how}
        if site in out and out[site][1]["target"] != data["target"]:
            clash.add(site)
        out.setdefault(site, (site, data, [f"ins:{hx(site)}", *cites]))

    params = _stored_params(events)
    calls: dict[tuple[int, int], dict[str, tuple[int, int]]] = {}
    for evs in events.values():
        for ev in evs:
            if ev.kind == "call" and len(ev.terms) == 1:
                (t,) = ev.terms
                if t is not None and t.src[0] == "imm" and t.scale == 1 and not t.off:
                    calls.setdefault((ev.site, ev.at), {})[ev.reg] = (t.src[1], t.src[2])
    for (_site, callee), regs in sorted(calls.items()):
        for lo, (at_lo, v_lo) in regs.items():
            for hi, (at_hi, v_hi) in regs.items():
                for cell in params.get((callee, lo), set()):
                    if cell + 1 not in params.get((callee, hi), set()) or at_lo == at_hi:
                        continue
                    target = v_hi << 8 | v_lo
                    good = target in flow.ins if cell in VECTORS else (
                        cell in pointers and (target in starts or target in flow.ins))  # fmt: skip
                    if good:
                        put(at_lo, "lo", target, "parameter", [f"r:{hx(callee)}"])
                        put(at_hi, "hi", target, "parameter", [f"r:{hx(callee)}"])
    for site, page, cell in _pages(flow):
        if cell - 1 in pointers and (page == COLOUR_RAM or page in starts):
            put(site, "hi", page, "page", [pointers[cell - 1]])
    return [h for s, h in sorted(out.items()) if s not in clash and s not in taken]


def _stored_params(events: dict[int, list[Event]]) -> dict[tuple[int, str], set[int]]:
    """(routine, register) -> the cells the routine stores that register in, as given."""
    out: dict[tuple[int, str], set[int]] = {}
    for entry, evs in events.items():
        for ev in evs:
            if ev.kind == "store" and len(ev.terms) == 1:
                (t,) = ev.terms
                if t is not None and t.src[0] == "in" and t.scale == 1 and not t.off:
                    out.setdefault((entry, t.src[1]), set()).add(ev.at)
    return out


def _pages(flow: Flow) -> Iterable[tuple[int, int, int]]:
    """(site, page address, cell) of `lda #page / clc / adc cell / sta cell`."""
    for b in flow.blocks.values():
        seq = [parse_hex(a) for a in b["ins"]]
        for i, a in enumerate(seq):
            d = flow.ins.get(a, {})
            if d.get("mn") != "lda" or d.get("mode") != "imm":
                continue
            k = i + 1
            while k < len(seq) and flow.ins[seq[k]]["mn"] == "clc":
                k += 1
            if k + 1 >= len(seq) or k == i + 1:
                continue
            add, put = flow.ins[seq[k]], flow.ins[seq[k + 1]]
            adds = add["mn"] == "adc" and add["mode"] != "imm"
            if adds and put["mn"] == "sta" and put["mode"] in ("zp", "abs"):
                yield a, int(d["op"]) << 8, int(put["op"])

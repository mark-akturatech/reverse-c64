"""The `copy_fill` pass: copies and fills with exact source and destination ranges.

A copy is a load whose value reaches a store unchanged (same register, no write to it in
between, same block), where both accesses have exact ranges of the same size: indexed or pointer
accesses inside a loop with a simulated counter, or small oracle-known index sets. A loop that
moves whole pages through two pointers is found by its shape (`paged_copy`). The copies of one
loop body that move one image in parts (four pages to a screen) are one copy. Straight-line
runs of at least `UNROLLED_MIN` `LDA abs / STA abs` pairs with both addresses stepping by one are
unrolled copies. A fill is a store of a known constant over an exact range, or a straight-line
run of stores of one constant to consecutive addresses; it marks its destination
runtime-initialised.

When a copy's destination holds the target of a transfer the walker rejected because nothing is
loaded there, the copy is relocated code: an `address_region` tells the walker to decode the
source bytes at the destination address (rendered with `.pseudopc`).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.data.paged_copy import paged_copies
from rc64.analyze.util import decoder, hx, parse_hex, program_mask
from rc64.cpu.state import AState
from rc64.store.records import Record, weakest

UNROLLED_MIN = 4
REG_OF_LOAD = {"lda": "a", "ldx": "x", "ldy": "y", "lax": "a"}
REG_OF_STORE = {"sta": "a", "stx": "x", "sty": "y"}
WRITES = {
    "a": {
        "lda",
        "txa",
        "tya",
        "pla",
        "adc",
        "sbc",
        "and",
        "ora",
        "eor",
        "asl",
        "lsr",
        "rol",
        "ror",
        "lax",
        "las",
        "jsr",
    },
    "x": {"ldx", "tax", "tsx", "inx", "dex", "lax", "las", "sbx", "jsr"},
    "y": {"ldy", "tay", "iny", "dey", "jsr"},
}


def _span(ranges: list[list[str]]) -> list[int]:
    out: list[int] = []
    for lo, hi in ranges:
        out.extend(range(parse_hex(lo), parse_hex(hi)))
    return out


def _part(c: dict[str, Any], whole: dict[str, Any]) -> bool:
    at = c["src"] - whole["src"]
    return (
        set(c["sites"]) <= set(whole["sites"])
        and c["dst"] - whole["dst"] == at
        and 0 <= at <= whole["len"] - c["len"]
    )


def joined(copies: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The copies of one loop body, those that move neighbouring stretches by one distance as the
    one copy they are: `LDA image,X / STA screen,X / LDA image+250,X / STA screen+250,X` moves
    one image, whether its parts end to end or overlap. A move onto itself (a scroll) is left
    as it is, since there the parts' order matters."""
    out: list[dict[str, Any]] = []
    for c in sorted(copies, key=lambda c: (c["dst"] - c["src"], c["src"], c["sites"])):
        last = out[-1] if out else None
        if last is not None and last["dst"] - last["src"] == c["dst"] - c["src"]:
            end = max(last["src"] + last["len"], c["src"] + c["len"])
            apart = abs(c["dst"] - c["src"]) >= end - last["src"]
            if c["src"] <= last["src"] + last["len"] and apart:
                last["len"] = end - last["src"]
                last["sites"] = sorted({*last["sites"], *c["sites"]})
                last["form"] = "parallel"
                continue
        out.append(dict(c))
    return sorted(out, key=lambda c: c["sites"])


class CopyFill(Pass):
    name = "copy_fill"
    needs = frozenset({"loop", "pointer", "xref", "block"})
    uses = frozenset({"rejected_target", "index_range", "ins"})
    produces = frozenset({"copy", "fill", "address_region"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        dec = decoder(view)
        mask = program_mask(view)
        oracle: dict[int, AState] = view.artifact("oracle") or {}
        xref = {parse_hex(x.data["site"]): x for x in view.of("xref")}
        auth = {parse_hex(r.data["addr"]): r.authority for r in view.of("ins")}
        copies: list[dict[str, Any]] = []
        fills: list[dict[str, Any]] = []
        for b in view.of("block"):
            before = len(copies)
            seq = [parse_hex(a) for a in b.data["ins"]]
            last_load: dict[str, int] = {}  # register -> load site still holding its value
            last_imm: dict[str, tuple[int, int]] = {}  # register -> (site, value)
            run: list[tuple[int, int, int, int]] = []  # unrolled pairs (load, store, src, dst)
            frun: list[tuple[int, int, int]] = []  # unrolled fill stores (site, dst, value)
            for a in seq:
                ins = dec.at(a)
                mn = ins.mnemonic
                if mn in REG_OF_STORE:
                    reg = REG_OF_STORE[mn]
                    w = xref.get(a)
                    if w is not None and reg in last_load:
                        r_site = last_load[reg]
                        r = xref.get(r_site)
                        if r is not None:
                            c = self._pair(r, w)
                            if c is not None:
                                copies.append(c)
                            ri, wi = dec.at(r_site), ins
                            if ri.mode == "abs" and wi.mode == "abs":
                                run.append((r_site, a, ri.operand or 0, wi.operand or 0))
                    if w is not None and reg in last_imm:
                        isite, val = last_imm[reg]
                        f = self._fill(w, val, isite)
                        if f is not None:
                            fills.append(f)
                        if ins.mode == "abs":
                            frun.append((a, ins.operand or 0, val))
                    elif w is not None and ins.mode != "abs":
                        st = oracle.get(a)
                        v = getattr(st, reg).const if st is not None else None
                        if v is not None:
                            f = self._fill(w, v, None)
                            if f is not None:
                                fills.append(f)
                    continue
                for reg, mns in WRITES.items():
                    if mn in mns:
                        last_load.pop(reg, None)
                        last_imm.pop(reg, None)
                if mn in REG_OF_LOAD and ins.mode != "imm" and a in xref:
                    last_load[REG_OF_LOAD[mn]] = a
                if mn in REG_OF_LOAD and ins.mode == "imm":
                    last_imm[REG_OF_LOAD[mn]] = (a, int(ins.operand or 0))
            copies[before:] = joined(copies[before:])
            copies += self._unrolled_copies(run)
            fills += self._unrolled_fills(frun)
        paged = paged_copies(view, dec)
        # (the last part of a paged copy is a loop of its own: the same move, not a second one)
        copies = [c for c in copies if not any(_part(c, p) for p in paged)] + paged
        # executed destinations: transfers the walker rejected (nothing loaded there yet), and
        # instructions it already decodes there through the region (so the region stays)
        rejected = sorted(
            {parse_hex(r.data["addr"]) for r in view.of("rejected_target")}
            | {parse_hex(r.data["addr"]) for r in view.of("ins") if r.data.get("stored_at")}
        )
        seen: set[str] = set()
        for c in copies:
            rid = f"copy:{hx(c['src'])}>{hx(c['dst'])}"
            if rid in seen:
                continue
            seen.add(rid)
            sites = c["sites"]
            n = c["len"]
            data = {
                "src": hx(c["src"]),
                "src_end": hx(c["src"] + n),
                "dst": hx(c["dst"]),
                "dst_end": hx(c["dst"] + n),
                "len": n,
                "form": c["form"],
                "sites": [hx(s) for s in sites],
                "src_in_image": all(mask[a] for a in range(c["src"], c["src"] + n)),
            }
            au = weakest("derived", *(auth.get(s, "derived") for s in sites))
            sup = [f"xref:{hx(s)}" for s in sites if s in xref]
            yield self.rec("copy", rid, au, data, sup)
            runs_code = [t for t in rejected if c["dst"] <= t < c["dst"] + n]
            if runs_code and data["src_in_image"]:
                yield self.rec(
                    "address_region",
                    f"address_region:{hx(c['src'])}>{hx(c['dst'])}",
                    au,
                    {
                        "src": hx(c["src"]),
                        "dst": hx(c["dst"]),
                        "len": n,
                        "copy": rid,
                        "executed": [hx(t) for t in runs_code],
                    },
                    [rid]
                    + [
                        f"rejected_target:{hx(t)}"
                        for t in runs_code
                        if f"rejected_target:{hx(t)}" in view.map("rejected_target")
                    ],
                )
        fseen: set[str] = set()
        for f in fills:
            rid = f"fill:{hx(f['start'])}:{hx(f['end'])}"
            if rid in fseen:
                continue
            fseen.add(rid)
            sites = f["sites"]
            yield self.rec(
                "fill",
                rid,
                weakest("derived", *(auth.get(s, "derived") for s in sites)),
                {
                    "start": hx(f["start"]),
                    "end": hx(f["end"]),
                    "value": f["value"],
                    "form": f["form"],
                    "sites": [hx(s) for s in sites],
                    "in_image": any(mask[a] for a in range(f["start"], f["end"])),
                },
                [f"xref:{hx(s)}" for s in sites if s in xref],
            )

    # ---- forms --------------------------------------------------------------------------------

    @staticmethod
    def _exact(x: Record) -> bool:
        d = x.data
        if not d["bounded"]:
            return False
        if d["mode"] in ("abs", "zp"):
            return True
        return bool(d.get("loop_index")) or d.get("index_value", "?") not in ("?", None)

    def _pair(self, r: Record, w: Record) -> dict[str, Any] | None:
        if r.data["kind"] != "read" or w.data["kind"] != "write":
            return None
        if r.data["mode"] in ("abs", "zp") or w.data["mode"] in ("abs", "zp"):
            return None  # one byte: the unrolled form collects these
        if not (self._exact(r) and self._exact(w)):
            return None
        if r.data.get("index") != w.data.get("index"):
            return None
        src, dst = _span(r.data["ranges"]), _span(w.data["ranges"])
        if len(src) != len(dst) or not src or len(r.data["ranges"]) != 1:
            return None
        if len(w.data["ranges"]) != 1:
            return None
        return {
            "src": src[0],
            "dst": dst[0],
            "len": len(src),
            "form": "pointer" if r.data["mode"] == "izy" else "indexed",
            "sites": [parse_hex(r.data["site"]), parse_hex(w.data["site"])],
        }

    def _fill(self, w: Record, value: int, isite: int | None) -> dict[str, Any] | None:
        if w.data["mode"] in ("abs", "zp") or not self._exact(w):
            return None
        span = _span(w.data["ranges"])
        if len(span) < 2 or len(w.data["ranges"]) != 1:
            return None
        sites = [parse_hex(w.data["site"])] + ([isite] if isite is not None else [])
        return {
            "start": span[0],
            "end": span[-1] + 1,
            "value": value,
            "form": "indexed",
            "sites": sites,
        }

    @staticmethod
    def _unrolled_copies(run: list[tuple[int, int, int, int]]) -> list[dict[str, Any]]:
        out = []
        i = 0
        while i < len(run):
            j = i
            while (
                j + 1 < len(run)
                and run[j + 1][2] == run[j][2] + 1
                and run[j + 1][3] == run[j][3] + 1
            ):
                j += 1
            if j - i + 1 >= UNROLLED_MIN:
                out.append(
                    {
                        "src": run[i][2],
                        "dst": run[i][3],
                        "len": j - i + 1,
                        "form": "unrolled",
                        "sites": [s for p in run[i : j + 1] for s in p[:2]],
                    }
                )
            i = j + 1
        return out

    @staticmethod
    def _unrolled_fills(run: list[tuple[int, int, int]]) -> list[dict[str, Any]]:
        out = []
        i = 0
        while i < len(run):
            j = i
            while (
                j + 1 < len(run) and run[j + 1][1] == run[j][1] + 1 and run[j + 1][2] == run[i][2]
            ):
                j += 1
            if j - i + 1 >= UNROLLED_MIN:
                out.append(
                    {
                        "start": run[i][1],
                        "end": run[j][1] + 1,
                        "value": run[i][2],
                        "form": "unrolled",
                        "sites": [p[0] for p in run[i : j + 1]],
                    }
                )
            i = j + 1
        return out

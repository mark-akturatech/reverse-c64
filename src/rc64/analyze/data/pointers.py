"""The `pointers` pass: cell pairs used as addresses, their values, their writers and walks.

A pair is a pointer only because of how it is used: `(zp),Y`, `(zp,X)` with a known X, the cell
of a `JMP (abs)`, a hardware or KERNAL vector cell, or the operand bytes of a patched instruction.
Two cells that are merely loaded next to each other are not a pointer. Values come from the
oracle at each use. Writers that store an immediate to the low and the high cell in one block are
linked to the full target (`imm_link`), so the source can say `#<label / #>label` whatever the
register and order. Where both immediates of such a pair are themselves patched as a pair (the
stores of two immediates in one block of proven code), the words the patch writers install are
`patched_writers`, and the patch writers' immediates are linked to them. A walk is recorded when
the loop around a use advances the pointer: `INC p+1` (page walk) or `ADC #n / STA p` (stride n).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.data.io_view import in_io
from rc64.analyze.util import decoder, hx, parse_hex
from rc64.cpu.decode import Instruction
from rc64.cpu.state import AState, Env
from rc64.store.records import Record, weakest

SOURCE_REG = {"sta": "a", "stx": "x", "sty": "y"}
LOADS = {"a": "lda", "x": "ldx", "y": "ldy"}
WRITES_REG = {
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
ZERO_PAGE = {"indirect_y", "indirect_x"}
HW_VECTORS = (0x0314, 0x0316, 0x0318, 0xFFFA, 0xFFFC, 0xFFFE)
NOWHERE = ((0x0100, 0x0200), (0x0300, 0x0314))  # the stack, BASIC's vectors and SYS registers
MAX_VALUES = 64
PATCH_DEPTH = 4  # patch writers whose own immediates are patched, followed this deep


class Pointers(Pass):
    name = "pointers"
    needs = frozenset({"xref", "state", "block"})
    uses = frozenset({"patched_ins", "vector_cell", "loop"})
    produces = frozenset({"pointer", "imm_link"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        self.dec = decoder(view)
        oracle: dict[int, AState] = view.artifact("oracle") or {}
        env: Env = view.artifact("oracle_env") or Env()
        auth = {parse_hex(r.data["addr"]): r.authority for r in view.of("ins")}
        # pairs: lo cell -> {hi, kind, uses}
        pairs: dict[int, dict[str, Any]] = {}

        def pair(lo: int, hi: int, kind: str, site: int | None) -> None:
            p = pairs.setdefault(lo, {"hi": hi, "kinds": set(), "uses": set()})
            p["kinds"].add(kind)
            if site is not None:
                p["uses"].add(site)

        for x in view.of("xref"):
            d = x.data
            site, base = parse_hex(d["site"]), parse_hex(d["base"])
            if d["mode"] == "izy":
                pair(base, (base + 1) & 0xFF, "indirect_y", site)
            elif d["mode"] == "izx":
                st = oracle.get(site)
                xs = st.x.members(4) if st is not None else None
                for xv in sorted(xs or ()):
                    lo = (base + xv) & 0xFF
                    pair(lo, (lo + 1) & 0xFF, "indirect_x", site)
            elif d["mn"] == "jmp" and d["mode"] == "ind":
                pair(base, (base & 0xFF00) | ((base + 1) & 0xFF), "jump_vector", site)
        for c in HW_VECTORS:
            pair(c, c + 1, "hardware_vector", None)
        for v in view.of("vector_cell"):
            c = parse_hex(v.data["cell"]) if "cell" in v.data else parse_hex(v.id.split(":", 1)[1])
            pair(c, c + 1, "vector_cell", None)
        patched: dict[int, dict[str, int]] = {}
        for pr in view.of("patched_ins"):
            if pr.data["role"] in ("operand_lo", "operand_hi"):
                patched.setdefault(parse_hex(pr.data["ins"]), {})[pr.data["role"]] = parse_hex(
                    pr.data["cell"]
                )
        for ins_at, roles in patched.items():
            if "operand_lo" in roles and "operand_hi" in roles:
                pair(roles["operand_lo"], roles["operand_hi"], "patched_operand", ins_at)

        block_of: dict[int, list[int]] = {}
        self._blocks_cache: dict[str, list[int]] = {}
        for b in view.of("block"):
            seq = [parse_hex(a) for a in b.data["ins"]]
            self._blocks_cache[b.data["start"]] = seq
            for a in seq:
                block_of[a] = seq
        # immediate stores: cell -> [(store site, imm site, value)]
        imm_stores: dict[int, list[tuple[int, int, int]]] = {}
        for x in view.of("xref"):
            d = x.data
            reg = SOURCE_REG.get(d["mn"])
            if reg is None or d["mode"] not in ("zp", "abs") or d["kind"] != "write":
                continue
            site = parse_hex(d["site"])
            src = self._imm_source(site, reg, block_of.get(site, []))
            if src is not None:
                imm_stores.setdefault(parse_hex(d["base"]), []).append((site, *src))
        # pointers some use of which reads or writes the RAM under I/O (`io_view`)
        under = {
            parse_hex(x.data["base"])
            for x in view.of("xref")
            if x.data["mode"] == "izy" and x.data.get("io") == "no"
        }
        loops = list(view.of("loop"))
        links: dict[int, list[tuple[str, int, int]]] = {}  # imm site -> (half, target, ptr)
        for lo, p in sorted(pairs.items()):
            hi = p["hi"]
            values: set[int] = set()
            unknown = False
            for site in sorted(p["uses"]):
                st = oracle.get(site)
                if st is None:
                    unknown = True
                    continue
                lv = st.cell(lo, env).members(MAX_VALUES)
                hv = st.cell(hi, env).members(MAX_VALUES)
                if lv is None or hv is None or len(lv) * len(hv) > MAX_VALUES:
                    unknown = True
                    continue
                values |= {h << 8 | lo_ for lo_ in lv for h in hv}
            writes: list[dict[str, str]] = []
            pwrites: list[dict[str, Any]] = []
            for ls, li, lval in imm_stores.get(lo, []):
                for hs, hi_site, hval in imm_stores.get(hi, []):
                    if block_of.get(ls) is not block_of.get(hs) or not block_of.get(ls):
                        continue
                    target = hval << 8 | lval
                    if p["kinds"] <= ZERO_PAGE and any(s <= target < e for s, e in NOWHERE):
                        continue  # (two small numbers, in cells that are a pointer elsewhere)
                    writes.append({"lo_store": hx(ls), "hi_store": hx(hs), "target": hx(target)})
                    links.setdefault(li, []).append(("lo", target, lo))
                    links.setdefault(hi_site, []).append(("hi", target, lo))
                    for pw in self._patched_writers(
                        (ls, hs, li, hi_site), imm_stores, block_of, patched, auth
                    ):
                        if pw not in pwrites:
                            pwrites.append(pw)
                            tgt = parse_hex(pw["target"])
                            links.setdefault(parse_hex(pw["lo_imm"]), []).append(("lo", tgt, lo))
                            links.setdefault(parse_hex(pw["hi_imm"]), []).append(("hi", tgt, lo))
            if not p["uses"] and not writes:
                continue  # a vector cell nobody installs and nobody reads
            walk = self._walk(lo, hi, p["uses"], loops)
            if walk:
                # a walked pointer's values are where it starts: a value one step on from
                # another is the same object further in, not the start of the next one
                by = 0x100 if walk["kind"] == "page" else int(walk["stride"])
                values = {v for v in values if v - by not in values}
            sites = sorted(p["uses"])
            yield self.rec(
                "pointer",
                f"pointer:{hx(lo)}",
                weakest("derived", *(auth.get(s, "derived") for s in sites)),
                {
                    "lo": hx(lo),
                    "hi": hx(hi),
                    "kinds": sorted(p["kinds"]),
                    "uses": [hx(s) for s in sites],
                    "values": [hx(v) for v in sorted(values)] if not unknown else [],
                    "values_known": not unknown and bool(values),
                    "writers": writes,
                    **({"patched_writers": pwrites} if pwrites else {}),
                    **({"walk": walk} if walk else {}),
                },
                [f"xref:{hx(s)}" for s in sites if f"xref:{hx(s)}" in view.map("xref")],
            )
        for site, lst in sorted(links.items()):
            targets = {(h, t) for h, t, _p in lst}
            if len(targets) != 1:
                continue  # one immediate feeding two different targets: not one label
            half, target = next(iter(targets))
            ptr = sorted({p for _h, _t, p in lst})[0]
            yield self.rec(
                "imm_link",
                f"imm_link:{hx(site)}",
                weakest("derived", auth.get(site, "derived")),
                {
                    "site": hx(site),
                    "half": half,
                    "target": hx(target),
                    "pointer": hx(ptr),
                    # (the address of a chip register or of colour RAM, not of the bytes there)
                    **({"io": True} if in_io(target) and ptr not in under else {}),
                },
                [f"ins:{hx(site)}", f"pointer:{hx(ptr)}"],
            )

    @staticmethod
    def _patched_writers(
        outer: tuple[int, int, int, int],
        imm_stores: dict[int, list[tuple[int, int, int]]],
        block_of: dict[int, list[int]],
        patched: dict[int, dict[str, int]],
        auth: dict[int, str],
    ) -> list[dict[str, Any]]:
        """The words a writer pair stores once its two immediates are patched as a pair: the
        stores of immediates to both operands in one block (patch writers in guessed code are
        not used), and again for patch writers whose own immediates are patched (depth four)."""
        out: list[dict[str, Any]] = []
        todo = [(outer[2], outer[3], 0)]
        seen: set[tuple[int, int]] = set()
        while todo:
            li, hi_site, depth = todo.pop(0)
            if (li, hi_site) in seen or depth >= PATCH_DEPTH:
                continue
            seen.add((li, hi_site))
            lo_cell, hi_cell = li + 1, hi_site + 1
            if patched.get(li, {}).get("operand_lo") != lo_cell:
                continue
            if patched.get(hi_site, {}).get("operand_lo") != hi_cell:
                continue
            for ls, pli, lval in imm_stores.get(lo_cell, []):
                for hs, phi, hval in imm_stores.get(hi_cell, []):
                    if block_of.get(ls) is not block_of.get(hs) or not block_of.get(ls):
                        continue
                    rest = [auth.get(a, "inferred") for a in (ls, hs, pli, phi)]
                    if "inferred" in rest:
                        continue  # a guess may not promote its own entry
                    under = [auth.get(a, "inferred") for a in outer]
                    out.append(
                        {
                            "lo_store": hx(ls),
                            "hi_store": hx(hs),
                            "lo_imm": hx(pli),
                            "hi_imm": hx(phi),
                            "target": hx(hval << 8 | lval),
                            "via": [hx(li), hx(hi_site)],
                            "authority": weakest("derived", *rest, *under),
                        }
                    )
                    todo.append((pli, phi, depth + 1))
        return out

    def _imm_source(self, site: int, reg: str, seq: list[int]) -> tuple[int, int] | None:
        """(immediate site, value) that put `reg` in place for the store at `site`, when the last
        write to `reg` before it in the same block is `LD<reg> #n`."""
        if site not in seq:
            return None
        for a in reversed(seq[: seq.index(site)]):
            ins: Instruction = self.dec.at(a)
            if ins.mnemonic in WRITES_REG[reg]:
                if ins.mnemonic == LOADS[reg] and ins.mode == "imm":
                    return a, int(ins.operand or 0)
                return None
        return None

    def _walk(self, lo: int, hi: int, uses: set[int], loops: list[Record]) -> dict[str, Any] | None:
        for lp in loops:
            ins_in = self._loop_ins(lp)
            if not any(u in ins_in for u in uses):
                continue
            for a in sorted(ins_in):
                ins = self.dec.at(a)
                if ins.mnemonic == "inc" and ins.operand == hi and ins.mode in ("zp", "abs"):
                    return {"kind": "page", "loop": lp.id, "site": hx(a)}
                if ins.mnemonic == "adc" and ins.mode == "imm":
                    nxt = self.dec.at(ins.next)
                    if nxt.mnemonic == "sta" and nxt.operand == lo:
                        return {
                            "kind": "stride",
                            "stride": ins.operand,
                            "loop": lp.id,
                            "site": hx(a),
                        }
        return None

    def _loop_ins(self, lp: Record) -> set[int]:
        out: set[int] = set()
        cache = getattr(self, "_blocks_cache", None)
        if cache is None:
            return out
        for b in lp.data["blocks"]:
            out.update(cache.get(b, []))
        return out

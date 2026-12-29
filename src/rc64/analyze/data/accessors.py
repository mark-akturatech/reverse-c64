"""The `accessors` pass: extents of data objects, from the code that reads or writes them.

A single reference is a start, never an extent. An extent needs one of these, recorded as
`size_evidence`:
- `counter`: the index has an exact range (a simulated loop counter from `loops`, or a small set
  from the oracle), so the access touches exactly those bytes;
- `terminator`: a loop steps the index by one and leaves when the byte just loaded is the
  terminator (`BEQ` on zero, `CMP #n / BEQ`, `BMI` on bit 7); the object runs from the first byte
  read up to and including the terminator in the image;
- `pointer_next`: reads through a pointer whose value set is known; each value starts an object
  that ends at the next value of the same pointer;
- `fallback`: an index nothing bounds; the object runs from the base to the next accessed base or
  proven code, at most 256 bytes, and is `inferred`.
Parallel tables read with one register in one loop share the shortest fallback length. Writes
into the image are `buffer` extents by the same rules.
"""

from __future__ import annotations

import bisect
from collections.abc import Iterable
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.data import pointer_tables
from rc64.analyze.data.io_view import IO, IO_END, chip_site, in_io, program_cells
from rc64.analyze.data.offset_tables import OffsetTables, term_name
from rc64.analyze.data.pointer_stores import pointer_stores
from rc64.analyze.util import decoder, hx, image, parse_hex, program_mask, runs
from rc64.cpu.decode import Instruction
from rc64.store.records import Record, weakest

FALLBACK_MAX = 256
SCAN_MAX = 256
SCAN_MAX_PAGES = 4096
LOAD_FLAGS = {"lda", "ldx", "ldy", "lax"}
ZERO_EXIT = {"beq": True, "bne": False}  # branch -> does the taken arm mean "byte matched"?
SIGN_EXIT = {"bmi": True, "bpl": False}


class Accessors(Pass):
    name = "accessors"
    needs = frozenset({"xref", "pointer", "loop", "block", "state"})
    uses = frozenset({"index_range"})
    produces = frozenset({"accessor", "pointer_store", "pointer_read"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        self.view = view
        self.dec = decoder(view)
        self.img = image(view)
        self.mask = program_mask(view)
        self.ins_auth = {parse_hex(r.data["addr"]): r.authority for r in view.of("ins")}
        proven = sorted(a for a, au in self.ins_auth.items() if au != "inferred")
        self.code_starts = proven
        self.code_bytes: set[int] = set()
        for r in view.of("ins"):
            if r.authority != "inferred":
                a = parse_hex(r.data.get("stored_at") or r.data["addr"])
                self.code_bytes.update(range(a, a + int(r.data["len"])))
        xrefs = view.of("xref")
        self.bases = sorted(
            {
                a
                for x in xrefs
                for a in program_cells(x.data, [parse_hex(x.data["base"])])
                if self.mask[a]
            }
        )
        self.block_of: dict[int, list[int]] = {}
        block_seq: dict[str, list[int]] = {}
        for b in view.of("block"):
            seq = [parse_hex(a) for a in b.data["ins"]]
            block_seq[b.data["start"]] = seq
            for a in seq:
                self.block_of[a] = seq
        # innermost loop per instruction, and its counters
        self.loop_of: dict[int, Record] = {}
        for lrec in sorted(view.of("loop"), key=lambda r: -len(r.data["blocks"])):
            for b in lrec.data["blocks"]:
                for a in block_seq.get(b, []):
                    self.loop_of[a] = lrec
        pointers = {parse_hex(p.data["lo"]): p for p in view.of("pointer")}
        out: dict[str, dict[str, Any]] = {}
        fallbacks: dict[tuple[str, str], list[str]] = {}
        for x in xrefs:
            d = x.data
            if d["mode"] in ("abs", "zp") or d["mn"] in ("jmp", "jsr"):
                continue
            site = parse_hex(d["site"])
            role = "buffer" if d["kind"] == "write" else "table"
            sup = [x.id]
            # a widened index bounds the table only when its top bit is known clear (`AND #$1F`
            # gives 0-31); "any even number" (`%xxxxxxx0`) spans the page and bounds nothing
            iv = d.get("index_value", "?")
            known_index = d.get("loop_index") or (
                iv not in ("?", None) and (not iv.startswith("%") or iv[1] == "0")
            )
            if (
                d["bounded"]
                and known_index
                and d["mode"] != "izy"
                or (d["mode"] == "izy" and d["bounded"] and d.get("loop_index"))
            ):
                if d.get("loop_index"):
                    sup.append(d["loop_index"])
                for lo, hi in d["ranges"]:
                    for s, e in self._clip(parse_hex(lo), parse_hex(hi), chip_site(d)):
                        self._put(out, site, s, e, role, "counter", x.authority, sup)
                continue
            # (a register is no table of the program, whatever bytes the image holds there)
            starts = program_cells(d, self._starts(d, site, pointers))
            if not starts:
                continue
            term = self._terminator(site) if d["kind"] != "write" else None
            lp = self.loop_of.get(site)
            counter = self._counter(lp, d.get("index")) if lp is not None else None
            if term is not None and counter is not None and counter["step"] == 1:
                for start in starts:
                    for i0 in counter["init"]:
                        stop = self._scan(start + i0, term, d["mode"] == "izy")
                        if stop is not None:
                            key = self._put(
                                out,
                                site,
                                start + i0,
                                stop,
                                "table",
                                "terminator",
                                x.authority,
                                sup + [lp.id] if lp else sup,
                            )
                            if key:
                                out[key].setdefault("extra", {})["terminator"] = term_name(term)
                continue
            ptr = pointers.get(parse_hex(d["base"])) if d["mode"] == "izy" else None
            values = (
                sorted(parse_hex(v) for v in ptr.data["values"])
                if ptr is not None and ptr.data.get("values_known")
                else []
            )
            for start in starts:
                if not self.mask[start] or start in self.code_bytes:
                    continue
                nxt = [v for v in values if v > start]
                end, basis = self._fallback_end(start)
                if nxt and nxt[0] <= end:
                    self._put(
                        out,
                        site,
                        start,
                        nxt[0],
                        role,
                        "pointer_next",
                        x.authority,
                        sup + [ptr.id] if ptr else sup,
                    )
                    continue
                key = self._put(out, site, start, end, role, basis, "inferred", sup)
                if lp is not None and d.get("index") and key:
                    fallbacks.setdefault((lp.id, d["index"]), []).append(key)
        # parallel tables: one loop, one register, one length
        for keys in fallbacks.values():
            if len(keys) < 2:
                continue
            n = min(out[k]["end"] - out[k]["start"] for k in keys)
            for k in keys:
                out[k]["end"] = out[k]["start"] + n
                out[k]["parallel"] = sorted(keys)
        tables = OffsetTables(self, out)
        tables.run()
        for rid, auth, data, sup in pointer_tables.reads(tables, pointer_tables.loads(tables)):
            yield self.rec("pointer_read", rid, auth, data, sup)
        yield from {u.id: u for u in tables.unknowns}.values()
        for rid, auth, data, sup in pointer_stores(tables):
            yield self.rec("pointer_store", rid, auth, data, sup)
        final: dict[str, dict[str, Any]] = {}
        for key in sorted(out):
            o = out[key]
            rid = f"acc:{hx(o['start'])}:{o['evidence']}:{hx(o['end'])}"
            if rid in final:
                final[rid]["sites"] |= o["sites"]
                final[rid]["supports"] += o["supports"]
                continue
            final[rid] = o
        rename = {k: f"acc:{hx(o['start'])}:{o['evidence']}:{hx(o['end'])}" for k, o in out.items()}
        for rid in sorted(final):
            o = final[rid]
            if o.get("parallel"):
                o["parallel"] = sorted({rename[k] for k in o["parallel"] if k in rename})
            yield self.rec(
                "accessor",
                rid,
                o["authority"],
                {
                    "start": hx(o["start"]),
                    "end": hx(o["end"]),
                    "kind": o["kind"],
                    "size_evidence": o["evidence"],
                    "sites": sorted(o["sites"]),
                    **({"parallel": o["parallel"]} if o.get("parallel") else {}),
                    **o.get("extra", {}),
                },
                sorted(set(o["supports"])),
            )

    # ---- helpers ------------------------------------------------------------------------------

    def _put(
        self,
        out: dict[str, dict[str, Any]],
        site: int,
        s: int,
        e: int,
        kind: str,
        evidence: str,
        authority: str,
        supports: list[str],
    ) -> str | None:
        if e <= s:
            return None
        key = f"acc:{hx(s)}:{evidence}:{hx(e)}"
        o = out.setdefault(
            key,
            {
                "start": s,
                "end": e,
                "kind": kind,
                "evidence": evidence,
                "authority": weakest(authority, *(self.ins_auth.get(site, "derived"),)),
                "sites": set(),
                "supports": [],
            },
        )
        o["sites"].add(hx(site))
        o["supports"] += supports
        if kind == "table":
            o["kind"] = "table"
        return key

    def _clip(self, lo: int, hi: int, chips: bool = False) -> list[tuple[int, int]]:
        """The program's bytes in a range; without the I/O area where the access reaches the
        chips."""
        return list(
            runs(
                a for a in range(lo, min(hi, 0x10000)) if self.mask[a] and not (chips and in_io(a))
            )
        )

    def _starts(self, d: dict[str, Any], site: int, pointers: dict[int, Record]) -> list[int]:
        base = parse_hex(d["base"])
        if d["mode"] in ("abx", "aby", "zpx", "zpy"):
            return [base]
        if d["mode"] == "izy":
            p = pointers.get(base)
            if p is not None and p.data.get("values_known"):
                return sorted(parse_hex(v) for v in p.data["values"])
        return []

    def _counter(self, lp: Record, reg: str | None) -> dict[str, Any] | None:
        for c in lp.data.get("induction", []):
            if c["reg"] == reg:
                return c  # type: ignore[no-any-return]
        return None

    def _terminator(self, site: int) -> tuple[str, int] | None:
        """('eq', n) or ('sign', 1) when the byte loaded at `site` decides a loop exit."""
        seq = self.block_of.get(site, [])
        if site not in seq:
            return None
        ld: Instruction = self.dec.at(site)
        if ld.mnemonic not in LOAD_FLAGS:
            return None
        lp = self.loop_of.get(site)
        if lp is None:
            return None
        cmp_value = 0
        for a in seq[seq.index(site) + 1 :]:
            ins = self.dec.at(a)
            mn = ins.mnemonic
            if mn in ZERO_EXIT or mn in SIGN_EXIT:
                t = ins.branch_target
                taken_leaves = t is not None and hx(t) not in lp.data["blocks"]
                matched_on_taken = ZERO_EXIT.get(mn, SIGN_EXIT.get(mn))
                # the loop must leave exactly when the byte matched
                if taken_leaves != bool(matched_on_taken):
                    return None
                return ("eq", cmp_value) if mn in ZERO_EXIT else ("sign", 1)
            if mn == "cmp" and ins.mode == "imm" and ld.mnemonic in ("lda", "lax"):
                cmp_value = int(ins.operand or 0)
                continue
            if ins.info.flags and set(ins.info.flags.lower()) & {"n", "z"}:
                return None
            if mn in ("sta", "stx", "sty", "nop", "php", "pha", "sec", "clc", "sei", "cli"):
                continue
            return None
        return None

    def _scan(self, start: int, term: tuple[str, int], pages: bool) -> int | None:
        limit = SCAN_MAX_PAGES if pages else SCAN_MAX
        a = start
        for _ in range(limit):
            if a > 0xFFFF or not self.mask[a] or a in self.code_bytes:
                return None
            b = self.img.read(a)
            if (term[0] == "eq" and b == term[1]) or (term[0] == "sign" and b & 0x80):
                return a + 1
            a += 1
        return None

    def _fallback_end(self, start: int) -> tuple[int, str]:
        # (a guessed extent ends where the banking changes what an address is)
        edge = next((x for x in (IO, IO_END) if start < x), 0x10000)
        cap = min(start + FALLBACK_MAX, edge)
        i = bisect.bisect_right(self.bases, start)
        nb = self.bases[i] if i < len(self.bases) else cap
        j = bisect.bisect_right(self.code_starts, start)
        nc = self.code_starts[j] if j < len(self.code_starts) else cap
        end = min(cap, nb, nc)
        a = start
        while a < end and self.mask[a] and a not in self.code_bytes:
            a += 1
        return a, "fallback"

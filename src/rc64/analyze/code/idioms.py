"""The `idioms` pass: program-level shapes recognised without a model.

State machines come in two forms. `table`: code that loads the two bytes of a word from a
table pair with one index register and stores them into a cell some `JMP (cell)` or patched
`JMP`/`JSR` operand uses, wherever that jump is. `compare_chain`: one variable compared with
constants, each compare followed by a branch to a handler. Interpreter loops and their command
tables are found by `interpreters`, player and decruncher shapes by `shapes`; this module runs
all three. Every record carries the weakest authority of what it rests on.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.code import table_stops
from rc64.analyze.code.interpreters import Interpreters
from rc64.analyze.code.shapes import Shapes
from rc64.analyze.util import Decoder, decoder, hx, image, parse_hex, program_mask
from rc64.cpu.state import AState
from rc64.store.records import Record, weakest

MAX_STATES = 128
A_WRITERS = {
    "lda", "txa", "tya", "pla", "adc", "sbc", "and", "ora", "eor", "asl", "lsr", "rol", "ror",
    "lax", "las", "jsr",
}  # fmt: skip
CLOB = {
    "x": {"ldx", "tax", "tsx", "inx", "dex", "lax", "las", "sbx", "jsr"},
    "y": {"ldy", "tay", "iny", "dey", "jsr"},
}
DERIVED_BASES = ("writer_set", "loop_counter", "index_values")
Cells = dict[int, tuple[int, list[int]]]  # low cell -> (high cell, jump sites)
Stored = dict[int, tuple[int, int, str, int]]  # cell -> (load site, table, register, store site)
Spans = list[tuple[int, int]]


@dataclass(frozen=True)
class Origin:
    """Where an index register's value comes from, read backwards in its block."""

    kind: str  # "var" (a memory cell), "reg" (a register at block entry) or "unknown"
    name: str = ""  # the cell address ($XXXX) or the register
    scale: int = 1
    masked: bool = False


def origin(dec: Decoder, seq: list[int], pos: int, reg: str) -> Origin:
    """The source of `reg` just before `seq[pos]`: through `TAX/TAY`, `ASL`, `AND #m` and a
    load of a cell. `INC cell` between the load and the use does not change the value used."""
    want = reg  # the register (or "a") whose origin is still open
    scale, masked = 1, False
    for a in reversed(seq[:pos]):
        ins = dec.at(a)
        mn, mode = ins.mnemonic, ins.mode
        if want in ("x", "y"):
            if mn == ("tax" if want == "x" else "tay"):
                want = "a"
            elif mn == ("ldx" if want == "x" else "ldy"):
                if mode in ("zp", "abs"):
                    return Origin("var", hx(int(ins.operand or 0)), scale, masked)
                return Origin("unknown")
            elif mn in CLOB[want]:
                return Origin("unknown")
            continue
        if mn == "asl" and mode == "acc":
            scale *= 2
        elif mn == "and" and mode == "imm":
            masked = True
        elif mn == "lda" and mode in ("zp", "abs"):
            return Origin("var", hx(int(ins.operand or 0)), scale, masked)
        elif mn in ("txa", "tya"):
            want = "x" if mn == "txa" else "y"
        elif mn in ("clc", "sec") or mn not in A_WRITERS:
            continue
        else:
            return Origin("unknown")
    if want in ("x", "y"):
        return Origin("reg", want, scale, masked)
    return Origin("unknown")


class Idioms(Pass):
    name = "idioms"
    needs = frozenset(
        {"block", "edge", "state", "routine", "summary", "xref", "compare", "pointer", "accessor"}
    )
    uses = frozenset(
        {
            "signature_match",
            "vector_cell",
            "patched_ins",
            "sink",
            "object",
            "loop",
            "ins",
            "vector_value",
        }  # fmt: skip
    )
    produces = frozenset({"state_machine", "command_table", "idiom_match"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        self.view = view
        self.dec = decoder(view)
        self.img = image(view)
        self.mask = program_mask(view)
        self.oracle: dict[int, AState] = view.artifact("oracle") or {}
        self.stores: dict[int, list[Any]] = view.artifact("stores") or {}
        self.auth = {parse_hex(r.data["addr"]): r.authority for r in view.of("ins")}
        self.proven_inside: set[int] = set()
        for r in view.of("ins"):
            if r.authority != "inferred":
                a = parse_hex(r.data["addr"])
                self.proven_inside.update(range(a + 1, a + int(r.data["len"])))
        self.proven_code = {a for a, au in self.auth.items() if au != "inferred"}
        self.blocks = {parse_hex(b.data["start"]): b for b in view.of("block")}
        self.idx_bases = table_stops.index_bases(view)
        self.entered = table_stops.entered(view)
        yield from self._tables()
        yield from self._chains()
        yield from self._interpreters()
        for rid, data, supports in Shapes(self.view, self.dec, self.blocks).matches():
            yield self.rec("idiom_match", rid, "inferred", data, supports)

    # ---- interpreter loops ---------------------------------------------------------------------

    def _interpreters(self) -> Iterable[Record]:
        it = Interpreters(
            self.dec,
            self.view.of("routine"),
            self.blocks,
            self.view.of("vector_value"),
            {parse_hex(x.data["site"]): x for x in self.view.of("xref")},
            self.auth,
        )
        for entry, f in sorted(it.fetches.items()):
            data: dict[str, Any] = {
                "family": "fetch",
                "routine": f"r:{hx(entry)}",
                "pointers": [hx(p) for p in f.pointers],
                "step": f.step,
                "rules": ["reads one byte through the pointer", "advances it on every path"],
            }
            if f.via is not None:
                data["via"] = hx(f.via)
                data["rules"] = ["every target of the indirect jump is a fetch"]
            auth = weakest(*(self.auth.get(s, "inferred") for s in f.sites))
            if f.mixed:
                auth = "inferred"
                data["rules"] = ["every entry of one of the cell's tables is a fetch"]
            yield self.rec(
                "idiom_match",
                f"idiom_match:fetch:{hx(entry)}",
                auth,
                data,
                [f"ins:{hx(s)}" for s in f.sites],
            )
        for t in it.tables(self._chain):
            f = t["fetch"]
            cid = hx(t["site"])
            sites = [t["site"], *t["compares"]]
            auth = weakest(*(self.auth.get(s, "inferred") for s in sites))
            if f.mixed:
                auth = "inferred"
            commands = []
            for c in t["commands"]:
                commands.append(c)
                if c["args"] is None:
                    yield self.unknown(
                        "command_args",
                        f"{cid}:{c['handler']}",
                        f"the handler at {c['handler']} of the command table at {cid} fetches a "
                        "different number of bytes on different paths",
                        "`rc64 propose format` with the argument count",
                        "inferred",
                    )
            yield self.rec(
                "command_table",
                f"command_table:{cid}",
                auth,
                {
                    "site": cid,
                    "top": hx(t["top"]),
                    "fetch": {
                        "routine": f"r:{hx(f.routine)}",
                        "pointers": [hx(p) for p in f.pointers],
                        "step": f.step,
                        **({"via": hx(f.via)} if f.via is not None else {}),
                    },
                    "commands": commands,
                    "compares": [hx(s) for s in t["compares"]],
                    **({"sink": t["sink"]} if t["sink"] else {}),
                    "lists": [
                        {"pointer": hx(q), "fills": [hx(p) for p in ps]}
                        for q, ps in sorted(t["lists"].items())
                    ],
                },
                [f"ins:{hx(s)}" for s in sites],
            )

    # ---- table-backed state machines -----------------------------------------------------------

    def _cells(self) -> Cells:
        """Tracked vector cells: low cell -> (high cell, jump sites)."""
        cells: Cells = {}
        for x in self.view.of("xref"):
            if x.data["mn"] == "jmp" and x.data["mode"] == "ind":
                c = parse_hex(x.data["base"])
                hi = (c & 0xFF00) | ((c + 1) & 0xFF)  # the NMOS `JMP ($xxFF)` wrap
                cells.setdefault(c, (hi, []))[1].append(parse_hex(x.data["site"]))
        for p in self.view.of("patched_ins"):
            if p.data.get("vector") and p.data["role"] == "operand_lo":
                c = parse_hex(p.data["cell"])
                cells.setdefault(c, (c + 1, []))[1].append(parse_hex(p.data["ins"]))
        return cells

    def _tables(self) -> Iterable[Record]:
        cells = self._cells()
        if not cells:
            return
        found: dict[tuple[int, int, int], dict[str, Any]] = {}
        for bstart in sorted(self.blocks):
            seq = [parse_hex(a) for a in self.blocks[bstart].data["ins"]]
            held: tuple[int, int, str] | None = None  # A <- (load site, table, index register)
            stored: Stored = {}
            for a in seq:
                ins = self.dec.at(a)
                mn, mode = ins.mnemonic, ins.mode
                if mn == "lda" and mode in ("abx", "aby"):
                    held = (a, int(ins.operand or 0), "x" if mode == "abx" else "y")
                    continue
                if mn == "sta" and mode in ("zp", "abs"):
                    c = int(ins.operand or 0)
                    if held is not None:
                        stored[c] = (*held, a)
                    else:
                        stored.pop(c, None)
                    continue
                if mn in A_WRITERS:
                    held = None
                for reg, mns in CLOB.items():
                    if mn in mns:
                        if held is not None and held[2] == reg:
                            held = None
                        # a pair is complete only when both loads used the same register value
                        for k in [k for k, v in stored.items() if v[2] == reg]:
                            if not self._paired(k, stored, cells):
                                del stored[k]
            for c, (hi, sites) in sorted(cells.items()):
                if c in stored and hi in stored and stored[c][2] == stored[hi][2]:
                    lo_s, hi_s = stored[c], stored[hi]
                    key = (c, lo_s[1], hi_s[1])
                    sm = found.setdefault(
                        key,
                        {"cell": c, "hi_cell": hi, "sites": sorted(set(sites)), "writers": []},
                    )
                    sm["writers"].append(
                        {"seq": seq, "lo": lo_s, "hi": hi_s, "pos": seq.index(lo_s[0])}
                    )
        for (c, lo_t, hi_t), sm in sorted(found.items()):
            yield from self._table_machine(c, lo_t, hi_t, sm)

    @staticmethod
    def _paired(
        k: int,
        stored: dict[int, tuple[int, int, str, int]],
        cells: dict[int, tuple[int, list[int]]],
    ) -> bool:
        return any(k in (c, hi) and c in stored and hi in stored for c, (hi, _) in cells.items())

    def _bound(
        self, w: dict[str, Any], lo_t: int, hi_t: int, words: bool
    ) -> tuple[list[int] | None, str, str, list[str], dict[str, Any]]:
        """(index register values, basis, authority, supports, index description) for one
        writer; indices None when nothing bounds the index."""
        lo = w["lo"]
        reg = lo[2]
        org = origin(self.dec, w["seq"], w["pos"], reg)
        desc: dict[str, Any] = {"register": reg, "scale": org.scale}
        if org.kind == "var":
            desc["variable"] = org.name
        if org.masked:
            desc["masked"] = True
        # 1. every writer of the index variable stores a constant
        if org.kind == "var" and not org.masked:
            var = parse_hex(org.name)
            vals: set[int] = set()
            sites: list[int] = []
            ok = True
            for site, lst in self.stores.items():
                for addr, v, _post in lst:
                    m = addr.members(256)
                    if m is None:
                        continue  # a store to an unknown address: not this cell's writer set
                    if var not in m:
                        continue
                    vm = v.members(64)
                    if len(m) != 1 or vm is None:
                        ok = False
                    else:
                        vals |= set(vm)
                        sites.append(site)
            if ok and vals:
                idx = sorted({(v * org.scale) & 0xFF for v in vals})
                auth = weakest(*(self.auth.get(s, "inferred") for s in sites))
                return idx, "writer_set", auth, [f"ins:{hx(s)}" for s in sorted(sites)], desc
        # 2. a loop counter: an index range at the load, or the loop's induction register scaled
        for r in self.view.of("index_range"):
            if parse_hex(r.data["site"]) == lo[0] and r.data.get("reg") == reg:
                idx = [v for a, b in r.data["values"] for v in range(a, b + 1)]
                return idx, "loop_counter", r.authority, [r.id], desc
        if org.kind == "reg" and not org.masked:
            block = hx(w["seq"][0])
            for lp in self.view.of("loop"):
                if block not in lp.data.get("blocks", []):
                    continue
                for ind in lp.data.get("induction", []):
                    if ind.get("reg") == org.name and ind.get("header_values"):
                        idx = sorted(
                            {
                                (v * org.scale) & 0xFF
                                for a, b in ind["header_values"]
                                for v in range(a, b + 1)
                            }
                        )
                        return idx, "loop_counter", lp.authority, [lp.id], desc
        # 3. a value set from the oracle at the load (a mask alone is not a bound)
        st = self.oracle.get(lo[0])
        iv = getattr(st, reg) if st is not None else None
        if iv is not None and iv.kind == "set" and not org.masked:
            m = iv.members(256)
            if m is not None:
                auth = self.auth.get(lo[0], "inferred")
                return sorted(m), "index_values", auth, [f"state:{hx(lo[0])}"], desc
        return None, "", "inferred", [], desc

    def _plausible(
        self, t: int, lo_t: int, table_end: int, data_spans: list[tuple[int, int]]
    ) -> bool:
        if not self.mask[t] or t in self.proven_inside:
            return False
        if lo_t <= t < table_end:
            return False
        return not any(s <= t < e for s, e in data_spans)

    def _table_machine(self, c: int, lo_t: int, hi_t: int, sm: dict[str, Any]) -> Iterable[Record]:
        words = hi_t == lo_t + 1
        step = 2 if words else 1
        best: tuple[list[int] | None, str, str, list[str], dict[str, Any]] | None = None
        rank = {"writer_set": 0, "loop_counter": 1, "index_values": 2, "": 3}
        union: set[int] = set()
        sups: list[str] = []
        all_bounded = True
        for w in sm["writers"]:
            b = self._bound(w, lo_t, hi_t, words)
            if b[0] is None:
                all_bounded = False
            else:
                union |= set(b[0])
                sups += b[3]
            if best is None or rank[b[1]] < rank[best[1]]:
                best = b
        assert best is not None
        loads = sorted({hx(w[k][0]) for w in sm["writers"] for k in ("lo", "hi")})
        store_sites = sorted({hx(w[k][3]) for w in sm["writers"] for k in ("lo", "hi")})
        load_auth = weakest(*(self.auth.get(parse_hex(s), "inferred") for s in loads))
        cell_id = f"{hx(c)}:{hx(lo_t)}"
        if all_bounded:
            idx = sorted(union)
            basis, auth = best[1], weakest(best[2], load_auth)
            # the weakest basis of the writers names the record
            for w in sm["writers"]:
                b = self._bound(w, lo_t, hi_t, words)
                if rank[b[1]] > rank[basis]:
                    basis = b[1]
                auth = weakest(auth, b[2])
        else:
            # unbounded (or only masked): the table's own extent, cut to the plausible prefix
            ext = None
            ext_rec = None
            for acc in self.view.of("accessor"):
                if parse_hex(acc.data["start"]) == lo_t:
                    e = parse_hex(acc.data["end"])
                    if ext is None or e > ext:
                        ext, ext_rec = e, acc
            limit = MAX_STATES * step
            firm = (
                ext_rec is not None
                and ext_rec.data.get("size_evidence") not in ("fallback", None)
                and not best[4].get("masked")
            )
            if ext is not None and firm:
                limit = min(limit, ext - lo_t)
            data_spans = [
                (parse_hex(o.data["start"]), parse_hex(o.data["end"]))
                for o in self.view.of("object")
                if o.data["class"] == "data"
                and o.authority != "inferred"
                and not parse_hex(o.data["start"]) <= lo_t < parse_hex(o.data["end"])
                and not parse_hex(o.data["start"]) <= hi_t < parse_hex(o.data["end"])
            ]
            idx = []
            cut = False
            # a table the same code indexes beside this one (`parallel`) starts where this one
            # ends: the prefix stops there rather than running on into its words
            stop = table_stops.parallel_start(self.view, lo_t, hi_t)
            # nor into a table the code indexes from its own base (two tables side by side)
            nxt = [
                table_stops.next_base(self.idx_bases, a, b) for a, b in ((lo_t, hi_t), (hi_t, lo_t))
            ]
            nxt.append(0x10000)  # (and before the lowest target above it, once one is accepted)
            table_end = lo_t  # grows with every accepted entry
            for i in range(0, limit, step):
                la, ha = lo_t + i, hi_t + i
                if stop is not None and max(la, ha) >= stop:
                    cut = True
                    break
                if la >= nxt[0] or ha >= nxt[1]:
                    cut = True
                    break
                if max(la, ha) >= nxt[2]:  # (into code its own entries jump to)
                    cut = True
                    break
                if not (self.mask[la] and self.mask[ha]) or la in self.proven_code:
                    cut = True
                    break
                if any(table_stops.entered_by_other(self.entered, a, lo_t) for a in (la, ha)):
                    cut = True  # (onto code another jump enters)
                    break
                t = self.img.read(la) | self.img.read(ha) << 8
                if not self._plausible(t, lo_t, max(table_end, la + step), data_spans):
                    cut = True
                    break
                idx.append(i)
                table_end = la + step
                if t > max(lo_t, hi_t):
                    nxt[2] = min(nxt[2], t)
            basis = "table_extent" if firm and not cut else "plausible_prefix"
            if stop is not None and len(idx) * step == stop - lo_t:
                basis = "parallel_table"
            auth = "inferred"
            if ext_rec is not None:
                sups.append(ext_rec.id)
            if not idx:
                yield self.unknown(
                    "state_machine",
                    cell_id,
                    f"the cell {hx(c)} is filled from the table at {hx(lo_t)}, whose first entry "
                    "is not a plausible code address and whose index nothing bounds",
                    "a bound on the index, a directive, or `rc64 propose target`",
                    "inferred",
                )
                return
        states = []
        for i in idx:
            la, ha = lo_t + i, hi_t + i
            if not (self.mask[la] and self.mask[ha]):
                continue
            states.append({"index": i, "target": hx(self.img.read(la) | self.img.read(ha) << 8)})
        if not states:
            return
        data = {
            "form": "table",
            "cell": hx(c),
            "table": hx(lo_t),
            "hi_table": hx(hi_t),
            "stride": step,
            "index": best[4],
            "bound": {"basis": basis, "count": len(states)},
            "states": states,
            "sites": [hx(s) for s in sm["sites"]],
            "loads": loads,
            "stores": store_sites,
        }
        sup = [f"ins:{s}" for s in loads] + sorted(set(sups))
        yield self.rec("state_machine", f"state_machine:{cell_id}", auth, data, sup)

    # ---- comparison chains ---------------------------------------------------------------------

    def _chains(self) -> Iterable[Record]:
        writers: dict[int, tuple[dict[int, list[int]], bool]] = {}

        def writers_of(var: int) -> tuple[dict[int, list[int]], bool]:
            """value -> store sites, and whether some writer stores a value nobody can list."""
            if var not in writers:
                by: dict[int, list[int]] = {}
                open_ = False
                for site, lst in self.stores.items():
                    for addr, v, _post in lst:
                        m, vm = addr.members(4), v.members(16)
                        if m is None or var not in m:
                            continue
                        if vm is None:
                            open_ = True
                            continue
                        for val in vm:
                            by.setdefault(val, []).append(site)
                writers[var] = (by, open_)
            return writers[var]

        cmp_for = {"lda": "cmp", "ldx": "cpx", "ldy": "cpy"}
        seen: set[int] = set()
        for bstart in sorted(self.blocks):
            seq = [parse_hex(a) for a in self.blocks[bstart].data["ins"]]
            for n, a in enumerate(seq):
                ins = self.dec.at(a)
                if ins.mnemonic not in cmp_for or ins.mode not in ("zp", "abs") or a in seen:
                    continue
                var = int(ins.operand or 0)
                states, default, sites = self._chain(seq[n + 1 :], cmp_for[ins.mnemonic])
                if len(states) < 2:
                    continue
                seen.add(a)
                by, open_writers = writers_of(var)
                out = []
                for value, handler in states:
                    ws = sorted(set(by.get(value, [])))
                    st: dict[str, Any] = {
                        "value": value,
                        "handler": hx(handler),
                        "writers": [hx(s) for s in ws],
                    }
                    if not ws and not open_writers:
                        st["unwritten"] = True  # no walked writer stores this value
                    out.append(st)
                auth = weakest(*(self.auth.get(s, "inferred") for s in [a, *sites]))
                yield self.rec(
                    "state_machine",
                    f"state_machine:chain:{hx(a)}",
                    auth,
                    {
                        "form": "compare_chain",
                        "variable": hx(var),
                        "load": hx(a),
                        "states": out,
                        "default": hx(default) if default is not None else None,
                        **({"open_writers": True} if open_writers else {}),
                        "compares": [hx(s) for s in sites],
                    },
                    [f"ins:{hx(a)}"] + [f"ins:{hx(s)}" for s in sites],
                )

    def _chain(
        self, rest: list[int], cmp_mn: str
    ) -> tuple[list[tuple[int, int]], int | None, list[int]]:
        """Follow `CMP #n / BEQ h` (and `CMP #n / BNE s / JMP h`) from the instructions after
        the load: (value, handler) pairs, the address the chain falls out at, the compare
        sites."""
        states: list[tuple[int, int]] = []
        sites: list[int] = []
        seq = list(rest)
        pos = 0
        default: int | None = None
        for _ in range(64):
            if pos + 1 >= len(seq):
                break
            c, br = self.dec.at(seq[pos]), self.dec.at(seq[pos + 1])
            if c.mnemonic != cmp_mn or c.mode != "imm" or br.mnemonic not in ("beq", "bne"):
                break
            target = (br.addr + 2 + ((br.operand or 0) ^ 0x80) - 0x80) & 0xFFFF
            after = br.addr + 2
            if br.mnemonic == "beq":
                states.append((int(c.operand or 0), target))
                nxt = after
            else:
                # `BNE next` over the handler: a `JMP h`, or the handler itself inline
                j = self.dec.at(after) if after in self.auth else None
                if j is None:
                    break
                inline = j.mnemonic != "jmp" or j.mode != "abs"
                states.append((int(c.operand or 0), after if inline else int(j.operand or 0)))
                nxt = target
            sites.append(c.addr)
            default = nxt
            # the chain goes on in the block that starts at `nxt`
            b = self.blocks.get(nxt)
            if b is None:
                break
            seq = [parse_hex(x) for x in b.data["ins"]]
            pos = 0
        if default is not None and states:
            d = self.dec.at(default) if default in self.auth else None
            if d is not None and d.mnemonic == "jmp" and d.mode == "abs":
                default = int(d.operand or 0)
        return states, default, sites

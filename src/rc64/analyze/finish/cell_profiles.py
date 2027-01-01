"""The `cell_profiles` pass: how the code uses each variable cell (cell-profiles spec, PLAN F1).

One `cell_profile` per `cell_class` cell. Every field is a fact about instructions:
- values come from the block first (immediates, transfers, steps), then from the `state` record
  at the site;
- tests, masks, compares, indexes and copies to chip registers follow a register loaded from the
  cell through its block until the register is written again;
- the write class reads plan 6's `routine_context` phases, and the webs its read sets;
- the shapes are rules over those facts, each with its sites, and where the rules leave a
  cell undecided, `open` says so instead of guessing.

No names, purposes or meaning: those come from the AI stage.
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Iterable
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.finish.cell_shapes import CellUse, ShapeRules, site_list, site_map
from rc64.analyze.finish.cell_webs import Flow
from rc64.analyze.finish.routine_context import INDIRECT, INTRA, is_cell
from rc64.analyze.state.sides import MAINLINE, ins_sides
from rc64.analyze.util import hx, parse_hex
from rc64.store.records import Record, weakest

CHIPS = ((0xD000, 0xD400), (0xD400, 0xD800), (0xDC00, 0xDE00))  # VIC, SID, CIA 1 and 2
INDEXED = {"abx", "aby", "zpx", "zpy", "izx", "izy"}
INDEX_REG = {"abx": "x", "zpx": "x", "izx": "x", "aby": "y", "zpy": "y", "izy": "y"}
# instructions that leave A, X and Y alone (anything else not handled below forgets them)
KEEP_REGS = {
    "sta", "stx", "sty", "sax", "clc", "sec", "cli", "sei", "cld", "sed", "clv", "nop",
    "pha", "php", "txs", "bit", "cmp", "cpx", "cpy", "jmp", "inc", "dec", "brk",
    "bpl", "bmi", "bvc", "bvs", "bcc", "bcs", "bne", "beq",
}  # fmt: skip
# instructions that leave N and Z alone
KEEP_NZ = {
    "sta", "stx", "sty", "sax", "clc", "sec", "cli", "sei", "cld", "sed", "clv", "nop",
    "pha", "php", "txs", "jmp",
}  # fmt: skip
CARRY_KEEP = KEEP_NZ | {"lda", "ldx", "ldy", "tax", "tay", "txa", "tya", "tsx", "inc", "dec",
                        "inx", "dex", "iny", "dey", "and", "ora", "eor", "bit", "pla"}  # fmt: skip
WRITE_OP = {
    "inc": "inc", "dec": "dec", "asl": "shift", "lsr": "shift", "rol": "rotate", "ror": "rotate",
    "slo": "rmw_logic", "rla": "rmw_logic", "sre": "rmw_logic", "rra": "add", "dcp": "dec",
    "isc": "inc",
}  # fmt: skip
UNDOCUMENTED = {"slo", "rla", "sre", "rra", "dcp", "isc", "lax", "sax"}  # through a pointer
LOADS_A = {"lda", "txa", "tya", "pla", "lax"}
NARROW = 16  # an indexed store reaching more cells than this is counted, not listed
STEP = {"inc": "+1", "isc": "+1", "dec": "-1", "dcp": "-1"}
Regs = dict[str, Any]


def _values(text: str | None) -> frozenset[int] | None:
    """A printed abstract value as a set of bytes, or None when it is not a small known set."""
    if not text:
        return None
    if text.startswith("$"):
        return frozenset({int(text[1:], 16)})
    if text.startswith("{"):
        return frozenset(int(x.strip().lstrip("$"), 16) for x in text.strip("{}").split(","))
    return None


def _chip(a: int) -> bool:
    return any(s <= a < e for s, e in CHIPS)


class CellProfiles(ShapeRules, Pass):
    name = "cell_profiles"
    stage = "finish"
    needs = frozenset({"cell_class", "routine", "block", "ins", "xref", "routine_context"})
    uses = frozenset(
        {"state", "pointer", "copy", "fill", "handler_root", "edge", "vector_value",
         "dispatch_table", "trace_transfer"}
    )  # fmt: skip
    produces = frozenset({"cell_profile"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        classes = {parse_hex(c.data["cell"]): c for c in view.of("cell_class")}
        if not classes:
            return
        self.cells = sorted(classes)
        self.ps = {c: CellUse() for c in self.cells}
        self.blocks = {parse_hex(b.data["start"]): b.data for b in view.of("block")}
        self.ins = {parse_hex(r.data["addr"]): r.data for r in view.of("ins")}
        self.chance = {parse_hex(r.data["addr"]) for r in view.of("ins") if self.guessed(r)}
        self.states = view.map("state")
        self.xref: dict[int, dict[str, Any]] = {}
        for x in view.of("xref"):
            self.xref[parse_hex(x.data["site"])] = x.data
        routines = view.of("routine")
        self.rid = {parse_hex(r.data["entry"]): r.id for r in routines}
        self.rauth = {r.id: r.authority for r in routines}
        self.entry_only = {r.id for r in routines if r.data["kind"] in ("program", "handler")}
        self._cite_auth = {
            r.id: r.authority for t in ("pointer", "copy", "fill") for r in view.of(t)
        }
        self.owners: dict[int, set[str]] = {}  # instruction -> routine ids holding it
        for r in routines:
            for b in r.data["blocks"] + r.data["shared"]:
                bd = self.blocks.get(parse_hex(b))
                for a in bd["ins"] if bd else ():
                    self.owners.setdefault(parse_hex(a), set()).add(r.id)
        for b in sorted(self.blocks):
            self._scan(b)
        self._carry_pairs()
        self._unlisted = self._wide_writes(view)
        self._pointers(view)
        contexts = {c.data["routine"]: c for c in view.of("routine_context")}
        self.site_sides = {
            a: frozenset(MAINLINE if n == MAINLINE else "irq" for n in names)
            for a, names in ins_sides(view).items()
        }
        self.flow = Flow(self.blocks, self.ins, set(self.rid))
        readers = self._read_sets(contexts)
        self.writing = self._read_sets(contexts, "writes")
        calls = self._call_sites()
        for cell in self.cells:
            p = self.ps[cell]
            yield self._record(cell, p, classes[cell], contexts, readers, calls)

    @staticmethod
    def guessed(ins: Record) -> bool:
        """An undocumented instruction that nothing is proven to run."""
        return ins.authority == "inferred" and ins.data["mn"] in UNDOCUMENTED

    # ---- the block scan ---------------------------------------------------------------------

    def _cell(self, site: int) -> int | None:
        x = self.xref.get(site)
        if x is None or not is_cell(x):
            return None
        c = parse_hex(x["base"])
        return c if c in self.ps else None

    def _state(self, site: int, name: str) -> frozenset[int] | None:
        s = self.states.get(f"state:{hx(site)}")
        return _values(s.data["state"].get(name)) if s is not None else None

    def _scan(self, b: int) -> None:
        """Follow A, X and Y through one block: their known values (`val`), the cell each still
        holds unchanged (`src`), what set N and Z (`nz`), the carry, and a pending
        read-modify-write of a cell through A (`rmw`)."""
        val: Regs = {"a": None, "x": None, "y": None}
        src: Regs = {"a": None, "x": None, "y": None}
        nz: tuple[str, int, int] | None = None  # (how, cell, mask or -1)
        carry: int | None = None
        rmw: tuple[str, int, str | None] | None = None  # (kind, cell, step)
        added: int | None = None  # the cell an ADC/SBC result went to, carry still from it
        a_add = False  # A holds an ADC/SBC result
        fresh = False  # A was loaded since `added` was stored
        prev: dict[str, Any] | None = None
        for a in self.blocks[b]["ins"]:
            site = parse_hex(a)
            i = self.ins.get(site)
            if i is None:
                val = dict.fromkeys(val)
                src = dict.fromkeys(src)
                nz, carry, rmw, added = None, None, None, None
                continue
            mn, mode = i["mn"], i["mode"]
            op: int = i.get("op") or 0
            cell = self._cell(site)
            p = self.ps[cell] if cell is not None else None
            x = self.xref.get(site)
            if p is not None and x is not None and x["kind"] in ("read", "modify"):
                p.reads.add(site)
            if mode in INDEXED:
                r = INDEX_REG[mode]
                if src[r] is not None and x is not None:
                    self.ps[src[r]].indexes.setdefault(parse_hex(x["base"]), set()).add(site)
            nz_was = nz
            if mn not in KEEP_NZ:
                nz = None
            if mn in ("lda", "ldx", "ldy", "lax"):
                rs = ("a", "x") if mn == "lax" else (mn[2],)
                for r in rs:
                    val[r] = frozenset({op}) if mode == "imm" else None
                    src[r] = cell
                if cell is not None:
                    nz = ("load", cell, -1)
                rmw = None
            elif mn in ("tax", "tay", "txa", "tya"):
                f, t = mn[1], mn[2]
                val[t], src[t] = val[f], src[f]
                if t == "a":
                    rmw = None
                if src[t] is not None:
                    nz = ("load", src[t], -1)
            elif mn in ("inx", "dex", "iny", "dey"):
                r, d = mn[2], (1 if mn[0] == "i" else -1)
                val[r] = None if val[r] is None else frozenset((v + d) & 0xFF for v in val[r])
                src[r] = None
            elif mn in ("cmp", "cpx", "cpy"):
                r = "a" if mn == "cmp" else mn[2]
                if mode == "imm" and src[r] is not None:
                    self.ps[src[r]].compares.setdefault(op, set()).add(site)
            elif mn in ("and", "ora", "eor"):
                if mode == "imm":
                    if mn == "and" and src["a"] is not None:
                        nz = ("mask", src["a"], op)
                    if src["a"] is not None:
                        rmw = ("rmw_logic", src["a"], None)
                    elif rmw is not None and rmw[0] != "rmw_logic":
                        rmw = None
                    if val["a"] is not None:
                        f = {"and": int.__and__, "ora": int.__or__, "eor": int.__xor__}[mn]
                        val["a"] = frozenset(f(v, op) for v in val["a"])
                else:
                    val["a"], rmw = None, None
                src["a"] = None
            elif mn in ("adc", "sbc"):
                c = carry
                if c is None:
                    cs = self._state(site, "C")
                    c = next(iter(cs)) if cs is not None and len(cs) == 1 else None
                step = None
                if mode == "imm" and c is not None:
                    n = op + c if mn == "adc" else -(op + 1 - c)
                    step = f"{n:+d}"
                rmw = ("add", src["a"], step or "?") if src["a"] is not None else None
                val["a"], src["a"] = None, None
            elif mn == "bit" and cell is not None:
                nz = ("bit", cell, -1)
            elif mn in ("bne", "beq", "bmi", "bpl", "bvs", "bvc") and nz_was is not None:
                self._branch(mn, site, nz_was, val, prev)
            elif mn in ("sta", "stx", "sty"):
                r = mn[2]
                if p is not None:
                    self._store(p, site, r, val[r], rmw if r == "a" else None)
                elif mode in ("abs", "zp") and src[r] is not None and _chip(op):
                    self.ps[src[r]].copied.setdefault(op, set()).add(site)
                if mn == "sta" and cell is not None and a_add:
                    if added is not None and cell == added + 1 and fresh:
                        self._pair(added, cell, "add_carry", [site])
                    added, fresh = cell, False
            elif p is not None and mn in WRITE_OP and mode in ("abs", "zp"):
                p.op(WRITE_OP[mn], site)
                if mn in STEP:
                    p.steps.setdefault(STEP[mn], set()).add(site)
            elif p is not None and x is not None and x["kind"] != "read":
                p.op("store", site)
                p.unknown.add(site)
            # registers and carry after the instruction
            if mn == "jsr" or (mn not in KEEP_REGS and mn not in _HANDLED):
                val = dict.fromkeys(val)
                src = dict.fromkeys(src)
                rmw = None
            if mn in ("asl", "lsr", "rol", "ror") and mode == "acc":
                val["a"], src["a"], rmw = None, None, None
            if mn == "clc":
                carry = 0
            elif mn == "sec":
                carry = 1
            elif mn not in CARRY_KEEP:
                carry = None
            if mn not in CARRY_KEEP and mn not in ("adc", "sbc") or mn in ("clc", "sec"):
                added = None
            # (a sum stored twice, or added to again, is two values and no low and high half)
            fresh = fresh or mn in LOADS_A
            a_add = mn in ("adc", "sbc") or (a_add and mn in KEEP_REGS)
            prev = i | {"site": site}

    def _branch(
        self, mn: str, site: int, nz: tuple[str, int, int], val: Regs, prev: dict[str, Any] | None
    ) -> None:
        how, cell, mask = nz
        p = self.ps[cell]
        if how == "load" and mn in ("bne", "beq", "bmi", "bpl"):
            p.tests.add(site)
        elif how == "mask" and mn in ("bne", "beq", "bmi", "bpl"):
            p.masks.setdefault(mask, set()).add(site)
        elif how == "bit":
            p.tests.add(site)
            if mn in ("bmi", "bpl"):
                p.masks.setdefault(0x80, set()).add(site)
            elif mn in ("bvs", "bvc"):
                p.masks.setdefault(0x40, set()).add(site)
            else:
                bit = prev["site"] if prev is not None and prev["mn"] == "bit" else None
                a = val["a"] if val["a"] is not None or bit is None else self._state(bit, "A")
                if a is not None and len(a) == 1:
                    p.masks.setdefault(next(iter(a)), set()).add(site)

    def _store(
        self,
        p: CellUse,
        site: int,
        r: str,
        known: frozenset[int] | None,
        rmw: tuple[str, int, str | None] | None,
    ) -> None:
        cell = parse_hex(self.xref[site]["base"])
        if rmw is not None and rmw[1] == cell:
            p.op(rmw[0], site)
            if rmw[0] == "add":
                p.steps.setdefault(rmw[2] or "?", set()).add(site)
            return  # (a computed value, not a stored constant)
        p.op("store", site)
        vals = known if known is not None else self._state(site, r.upper())
        if vals is None:
            p.unknown.add(site)
        else:
            for v in vals:
                p.stores.setdefault(v, set()).add(site)

    def _pair(self, lo: int, hi: int, basis: str, sites: list[int]) -> None:
        if lo in self.ps:
            self.ps[lo].pair(hi, "lo", basis, sites)
        if hi in self.ps:
            self.ps[hi].pair(lo, "hi", basis, sites)

    def _carry_pairs(self) -> None:
        """`INC lo / BNE` (or a stored `ADC` / `BCC`) over a block that starts `INC lo+1`."""
        for bd in self.blocks.values():
            ins = [parse_hex(a) for a in bd["ins"]]
            if len(ins) < 2:
                continue
            last, before = self.ins.get(ins[-1]), self.ins.get(ins[-2])
            if last is None or before is None or last["mn"] not in ("bne", "bcc"):
                continue
            lo = self._cell(ins[-2])
            if lo is None:
                continue
            if last["mn"] == "bne" and before["mn"] != "inc":
                continue
            if last["mn"] == "bcc" and ins[-2] not in self.ps[lo].ops.get("add", ()):
                continue
            nxt = [parse_hex(d) for d, k in bd["succ"] if k == "fallthrough"]
            if not nxt or nxt[0] not in self.blocks:
                continue
            first = parse_hex(self.blocks[nxt[0]]["ins"][0])
            i = self.ins.get(first)
            if i is not None and i["mn"] == "inc" and self._cell(first) == lo + 1:
                self._pair(lo, lo + 1, "inc_carry", [ins[-2], first])

    def _wide_writes(self, view: StoreView) -> int:
        """Indexed stores whose range holds a cell, and copies and fills; the count of stores
        whose reach is not listed."""
        unlisted = 0
        for site, x in self.xref.items():
            if x["mode"] in ("izy", "izx", "ind"):
                base = parse_hex(x["base"])
                for c in x.get("pointer_cells") or [hx(base), hx((base + 1) & 0xFFFF)]:
                    if parse_hex(c) in self.ps:
                        self.ps[parse_hex(c)].preads.add(site)
            if x["mode"] not in INDEXED:
                continue
            if not x["bounded"]:
                unlisted += x["kind"] != "read"
                continue
            spans = [(parse_hex(s), parse_hex(e)) for s, e in x["ranges"]]
            narrow = sum(e - s for s, e in spans) <= NARROW
            for s, e in spans:
                for c in self._within(s, e):
                    if x["kind"] != "write":
                        self.ps[c].ireads.add(site)
                    if x["kind"] != "read" and narrow:
                        self.ps[c].op("indexed", site)
                    elif x["kind"] != "read":
                        self.ps[c].wide.add(site)
                        self.ps[c].writes.add(site)
        for t, lo, hi in (("copy", "dst", "dst_end"), ("fill", "start", "end")):
            for r in view.of(t):
                cs = self._within(parse_hex(r.data[lo]), parse_hex(r.data[hi]))
                for c in cs:
                    for s in r.data["sites"]:
                        xr = self.xref.get(parse_hex(s))
                        if xr is None or xr["kind"] != "read":
                            self.ps[c].op(t, parse_hex(s))
                    self.ps[c].cites.add(r.id)
        return unlisted

    def _within(self, s: int, e: int) -> list[int]:
        i = bisect_left(self.cells, s)
        out = []
        while i < len(self.cells) and self.cells[i] < e:
            out.append(self.cells[i])
            i += 1
        return out

    def _pointers(self, view: StoreView) -> None:
        self.ptr: dict[int, Record] = {}
        for pr in view.of("pointer"):
            lo, hi = parse_hex(pr.data["lo"]), parse_hex(pr.data["hi"])
            at = {parse_hex(u) for u in pr.data.get("uses", [])}
            if at and at <= self.chance and not pr.data.get("writers"):
                # (a picture or a table that reads as an instruction points nowhere)
                continue
            if lo in self.ps and pr.data.get("uses"):
                self.ptr[lo] = pr
                self.ps[lo].cites.add(pr.id)
            uses = [parse_hex(u) for u in pr.data.get("uses", [])]
            self._pair(lo, hi, "pointer", uses)
            for c in (lo, hi):
                if c in self.ps:
                    self.ps[c].cites.add(pr.id)

    # ---- routines: read sets and call sites -------------------------------------------------

    def _read_sets(self, contexts: dict[str, Record], key: str = "reads") -> dict[int, set[str]]:
        out: dict[int, set[str]] = {}
        for rid, c in contexts.items():
            for s, e in c.data[key]:
                for cell in self._within(parse_hex(s), parse_hex(e)):
                    out.setdefault(cell, set()).add(rid)
        return out

    def _call_sites(self) -> dict[str, list[tuple[int, int]]]:
        """Routine id -> (site, block) of each call, tail call or indirect jump into it."""
        out: dict[str, list[tuple[int, int]]] = {}
        for b, bd in self.blocks.items():
            for a in bd["ins"]:
                i = self.ins.get(parse_hex(a))
                if (
                    i is not None
                    and i["mn"] == "jsr"
                    and i["mode"] == "abs"
                    and i["op"] in self.rid
                ):
                    out.setdefault(self.rid[i["op"]], []).append((parse_hex(a), b))
            last = parse_hex(bd["ins"][-1])
            for dst, kind in bd["succ"]:
                t = parse_hex(dst)
                if t not in self.rid or not (kind in INDIRECT or kind in INTRA):
                    continue
                if kind in INTRA and self.rid[t] in self.owners.get(last, set()):
                    continue  # (a branch inside the routine itself)
                out.setdefault(self.rid[t], []).append((last, b))
        return out

    # ---- the record ---------------------------------------------------------------------------

    def _record(
        self,
        cell: int,
        p: CellUse,
        cls: Record,
        contexts: dict[str, Record],
        readers_ctx: dict[int, set[str]],
        calls: dict[str, list[tuple[int, int]]],
    ) -> Record:
        def own(sites: Iterable[int]) -> list[str]:
            return sorted({r for s in sites for r in self.owners.get(s, ())})

        writers, readers = own(p.writes), own(p.reads | p.ireads | p.preads)
        data: dict[str, Any] = {"cell": hx(cell)}
        if p.stores:
            data["stores"] = site_map(p.stores)
        if p.unknown:
            data["unknown_stores"] = site_list(p.unknown)
        if p.wide:
            data["wide_writes"] = len(p.wide)
        for key, d in (("ops", p.ops), ("steps", p.steps)):
            if d:
                data[key] = {k: site_list(v) for k, v in sorted(d.items())}
        for key, m, w in (("compares", p.compares, 2), ("masks", p.masks, 2)):
            if m:
                data[key] = site_map(m, w)
        if p.tests:
            data["tests"] = site_list(p.tests)
        for key, m in (("indexes", p.indexes), ("copied_to", p.copied)):
            if m:
                data[key] = site_map(m, 4)
        if p.partner is not None:
            other, half, basis, sites = p.partner
            data["partner"] = {"cell": hx(other), "half": half, "basis": basis}
            data["partner"]["sites"] = site_list(sites)
        data["readers"], data["writers"] = readers, writers
        data |= self._write_class(p, writers, contexts)
        webs = self._webs(cell, p, readers, readers_ctx.get(cell, set()))
        data["web_count"], data["webs"] = len(webs), webs
        # (the routine-level webs above feed the routine packets; the variable pass names the
        # instruction-level ones)
        sw = self._site_webs(cell, p, readers_ctx.get(cell, set()), self.writing.get(cell, set()))
        data["site_web_count"], data["site_webs"] = len(sw), sw
        shapes = self._shapes(cell, p, readers_ctx.get(cell, set()), calls)
        if shapes:
            data["shapes"] = shapes
        open_ = self._open(p, shapes, data)
        if open_:
            data["open"] = open_
        sup = {cls.id, *writers, *readers, *p.cites}
        auth = weakest(cls.authority, *(self.rauth.get(r, "derived") for r in {*writers, *readers}))
        for c in p.cites:
            a = self._cite_auth.get(c)
            if a is not None:
                auth = weakest(auth, a)
        return self.rec("cell_profile", f"cell_profile:{hx(cell)}", auth, data, sorted(sup))


_HANDLED = {
    "lda", "ldx", "ldy", "lax", "tax", "tay", "txa", "tya", "inx", "dex", "iny", "dey",
    "and", "ora", "eor", "adc", "sbc", "asl", "lsr", "rol", "ror",
}  # fmt: skip

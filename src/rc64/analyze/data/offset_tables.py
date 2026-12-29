"""Offset-table extents: a rule of `accessors`.

A pointer whose two cells are stored in one block from word terms (a table word, a constant, a
cell or cell array that every writer fills from a table word), or from the sum of two, takes
each sum as a value. Read through `(p),Y` under a loop of known length, each value bounds one
extent: sprite frames at `base + frame * 54`, rows of a map, records of a file. Terms are
followed one level; anything deeper keeps the evidence it had.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import permutations
from typing import TYPE_CHECKING, Any

from rc64.analyze.data import frame_grids
from rc64.analyze.data.io_view import chip_site, in_io
from rc64.analyze.util import hx, parse_hex
from rc64.store.records import Record, weakest

if TYPE_CHECKING:
    from rc64.analyze.data.accessors import Accessors

MAX_VALUES = 2048
# instructions that leave A, and the index registers a term was read with, as they were
KEEPS_A = frozenset(
    {"sta", "stx", "sty", "clc", "cld", "cmp", "cpx", "cpy", "bit", "nop", "pha", "php"}
    | {"sei", "cli", "inc", "dec", "ldx", "ldy", "inx", "iny", "dex", "dey", "tax", "tay"}
)
SETS = dict.fromkeys(("ldx", "inx", "dex", "tax"), "x") | dict.fromkeys(
    ("ldy", "iny", "dey", "tay"), "y"
)
INDEXED = {"abx": "x", "zpx": "x", "aby": "y", "zpy": "y"}


@dataclass(frozen=True)
class Opnd:
    mode: str  # imm, cell, idx
    base: int
    reg: str | None
    ver: int  # the index register's version when it was used
    site: int


@dataclass
class Term:
    values: list[int]
    bounded: bool = True
    authority: str = "derived"
    tables: list[str] = field(default_factory=list)
    origin: dict[int, str] = field(default_factory=dict)  # value -> "table $T index N"
    supports: list[str] = field(default_factory=list)
    index: dict[int, int] = field(default_factory=dict)  # value -> its first table index
    words: list[tuple[Opnd, Opnd, list[int], str, list[str]]] = field(default_factory=list)
    cols: list[tuple[int, int, int]] = field(default_factory=list)  # low column, high, count


Store = tuple[int, Opnd, tuple[Opnd, ...]]  # site, target, the terms summed into A


def term_name(term: tuple[str, int]) -> str:
    """How an accessor record names its terminator: the byte, or `bit7` for a set top bit."""
    return f"${term[1]:02X}" if term[0] == "eq" else "bit7"


class OffsetTables:
    def __init__(self, acc: Accessors, out: dict[str, dict[str, Any]]) -> None:
        self.acc = acc
        self.out = out
        self.view = acc.view
        self.unknowns: list[Record] = []
        self.xref = {parse_hex(x.data["site"]): x for x in self.view.of("xref")}
        self.writes: dict[int, list[int]] = {}  # base operand -> writing sites
        for site, x in self.xref.items():
            if x.data["kind"] in ("write", "modify") and x.data["mn"] not in ("jmp", "jsr"):
                self.writes.setdefault(parse_hex(x.data["base"]), []).append(site)
        self.blocks = {parse_hex(b.data["start"]): b for b in self.view.of("block")}
        self.block_at: dict[int, int] = {}
        self.preds: dict[int, list[int]] = {}
        for start, b in self.blocks.items():
            for a in b.data["ins"]:
                self.block_at[parse_hex(a)] = start
            for d, kind in b.data.get("succ", []):
                if kind in ("fallthrough", "branch", "jump"):
                    self.preds.setdefault(parse_hex(d), []).append(start)
        self._stores: dict[int, list[Store]] = {}
        self.dropped: list[tuple[Term, int, int]] = []
        self.oracle = self.view.artifact("oracle") or {}
        self.env = self.view.artifact("oracle_env")

    # ---- what a block stores -------------------------------------------------------------------

    def _opnd(self, a: int, ver: dict[str, int]) -> Opnd | None:
        ins = self.acc.dec.at(a)
        op = int(ins.operand or 0)
        if ins.mode == "imm":
            return Opnd("imm", op, None, 0, a)
        if ins.mode in ("abs", "zp"):
            return Opnd("cell", op, None, 0, a)
        if ins.mode in INDEXED:
            r = INDEXED[ins.mode]
            return Opnd("idx", op, r, ver[r], a)
        return None

    def stores(self, block: int) -> list[Store]:
        if block in self._stores:
            return self._stores[block]
        out: list[Store] = []
        acc: list[Opnd] | None = None
        ver = {"x": 0, "y": 0}
        for a in (parse_hex(x) for x in self.blocks[block].data["ins"]):
            ins = self.acc.dec.at(a)
            mn = ins.mnemonic
            if mn == "lda":
                o = self._opnd(a, ver)
                acc = [o] if o else None
            elif mn == "adc":
                o = self._opnd(a, ver)
                acc = [*acc, o] if acc and o and len(acc) < 2 else None
            elif mn == "sta":
                o = self._opnd(a, ver)
                if acc and o and o.mode != "imm":
                    out.append((a, o, tuple(acc)))
            elif mn not in KEEPS_A and not ins.branch_target:
                acc = None
            if mn in SETS:
                ver[SETS[mn]] += 1
        self._stores[block] = out
        return out

    def _pair(self, block: int, lo: int, hi: int, mode: str) -> tuple[Store, Store] | None:
        """The last stores of this block into the cells (or arrays) at `lo` and `hi`."""
        got: dict[int, Store] = {}
        for s in self.stores(block):
            if s[1].mode == mode and s[1].base in (lo, hi):
                got[s[1].base] = s
        if lo in got and hi in got:
            a, b = got[lo], got[hi]
            if (a[1].reg, a[1].ver) == (b[1].reg, b[1].ver):
                return a, b
        return None

    # ---- terms ---------------------------------------------------------------------------------

    def _words(self, lo: tuple[Opnd, ...], hi: tuple[Opnd, ...]) -> list[tuple[Opnd, Opnd]] | None:
        if len(lo) != len(hi):
            return None
        best: tuple[int, list[tuple[Opnd, Opnd]]] | None = None
        for perm in permutations(hi):
            pairs = list(zip(lo, perm, strict=True))
            if not all((a.mode, a.reg, a.ver) == (b.mode, b.reg, b.ver) for a, b in pairs):
                continue
            score = sum(1 for a, b in pairs if b.base == a.base + 1)
            if best is None or score > best[0]:
                best = (score, pairs)
        return best[1] if best else None

    def _indices(self, o: Opnd) -> tuple[list[int], bool, str, list[str]] | None:
        """The index values a table read uses: from its bounded xref, else none known."""
        if o.mode == "cell":
            return [0], True, "derived", []
        x = self.xref.get(o.site)
        if x is None or not x.data["bounded"] or not x.data["ranges"]:
            return None
        # "any even number" spans the page and bounds nothing (as in `accessors`)
        iv = x.data.get("index_value", "?")
        if not x.data.get("loop_index") and (
            iv in ("?", None) or (iv.startswith("%") and iv[1] != "0")
        ):
            return None
        idx = sorted(
            a - o.base for lo, hi in x.data["ranges"] for a in range(parse_hex(lo), parse_hex(hi))
        )
        return idx, True, x.authority, [x.id]

    def _term(self, lo: Opnd, hi: Opnd, depth: int = 0) -> Term | None:
        if lo.mode == "imm":
            return Term([lo.base | hi.base << 8])
        # (two parallel arrays are also written through operands inside them: `STA lo+2,X`)
        ks = range(hi.base - lo.base) if lo.mode == "idx" and hi.base > lo.base else (0,)
        writers = sorted(
            {(w, k) for k in ks for b in (lo.base, hi.base) for w in self.writes.get(b + k, [])}
        )
        if writers:
            if depth:
                return None  # one level only
            out = Term([])
            done: set[int] = set()
            for w, k in writers:
                if w in done:
                    continue
                pair = self._pair(self.block_at.get(w, -1), lo.base + k, hi.base + k, lo.mode)
                if pair is None or w not in (pair[0][0], pair[1][0]):
                    return None  # a writer that does not store a table word
                words = self._words(pair[0][2], pair[1][2])
                if words is None or len(words) != 1:
                    return None
                t = self._term(*words[0], depth=1)
                if t is None:
                    return None
                done |= {pair[0][0], pair[1][0]}
                out.values += [v for v in t.values if v not in out.values]
                out.bounded = out.bounded and t.bounded
                out.authority = weakest(out.authority, t.authority)
                out.words += t.words
                out.cols += t.cols
                out.origin.update(t.origin)
                for v, i in t.index.items():
                    out.index.setdefault(v, i)
                out.supports += t.supports
            return out
        mask = self.acc.mask
        if not mask[lo.base] or not mask[hi.base]:
            return None
        lx = self.xref.get(lo.site)
        if in_io(lo.base) and lx is not None and chip_site(lx.data):
            return None  # chip registers, not a table
        got = self._indices(lo)
        inter = hi.base == lo.base + 1 and lo.mode == "idx"
        bounded, auth = True, "derived"
        sup: list[str] = []
        if got is not None:
            idx, bounded, auth, sup = got
        else:
            # no bound on the index: the count is what the high bytes' fallback extent holds
            end, _ = self.acc._fallback_end(hi.base)
            n = end - lo.base if inter else min(end - hi.base, abs(hi.base - lo.base))
            idx = list(range(0, max(n - 1, 0), 2)) if inter else list(range(max(n, 0)))
            bounded, auth = False, "inferred"
        top = 0x10000 - max(lo.base, hi.base)
        idx = [i for i in idx if 0 <= i < top and mask[lo.base + i] and mask[hi.base + i]]
        if not idx or len(idx) > MAX_VALUES:
            return None
        t = Term([], bounded, auth, [], {}, list(sup))
        for i in idx:
            v = self.acc.img.read(lo.base + i) | self.acc.img.read(hi.base + i) << 8
            if v not in t.values:
                t.values.append(v)
                t.origin[v] = f"table {hx(lo.base)} index {i}"
                t.index[v] = i
        if inter:
            t.words = [(lo, hi, idx, auth, list(sup))]
        elif lo.mode == hi.mode == "idx" and idx == list(range(idx[0], idx[0] + len(idx))):
            t.cols = [(lo.base + idx[0], hi.base + idx[0], len(idx))]
        return t

    def _table(self, lo: Opnd, hi: Opnd, idx: list[int], auth: str, sup: list[str]) -> str:
        """One accessor for a table of words, in place of one per byte column."""
        start, end = lo.base + min(idx), lo.base + max(idx) + 2
        mine = {hx(lo.site), hx(hi.site)}
        for key in [
            k for k, o in self.out.items()
            if o["evidence"] in ("counter", "fallback") and o["kind"] == "table"
            and (o["sites"] <= mine or (start <= o["start"] and o["end"] <= end))
        ]:  # fmt: skip
            del self.out[key]
        sup = sup or [f"xref:{hx(lo.site)}"]
        made = self.acc._put(self.out, lo.site, start, end, "word_table", "word_table", auth, sup)
        assert made is not None
        o = self.out[made]
        o["sites"].add(hx(hi.site))
        o["extra"] = {"stride": 2, "count": len(idx)}
        return f"acc:{hx(start)}:word_table:{hx(end)}"

    # ---- pointers ------------------------------------------------------------------------------

    def _reaching(self, site: int, p: int) -> list[tuple[Store, Store]] | None:
        """The store pairs that set `p` on every path to `site`, or None when one path has
        another writer or none."""
        cells = (p, p + 1)
        start = self.block_at.get(site)
        if start is None:
            return None
        found: list[tuple[Store, Store]] = []
        seen: set[int] = set()
        todo = [(start, site)]
        while todo:
            b, before = todo.pop()
            if b in seen:
                continue
            seen.add(b)
            pair = self._pair(b, p, p + 1, "cell")
            ws = [
                w for c in cells for w in self.writes.get(c, [])
                if self.block_at.get(w) == b and w < before
            ]  # fmt: skip
            if ws:
                if pair is None or set(ws) != {pair[0][0], pair[1][0]}:
                    return None
                found.append(pair)
                continue
            preds = self.preds.get(b, [])
            if not preds or len(seen) > 64:
                return None  # the routine's entry: the caller set the pointer
            todo += [(q, 0x10000) for q in preds]
        return found

    def _length(self, site: int) -> tuple[list[int], str, list[str]] | None:
        lp = self.acc.loop_of.get(site)
        if lp is None:
            return None
        ind = self.acc._counter(lp, "y")
        if ind is None:
            # no induction record (the loop has inner loops or several ways in): an `INY` loop
            # that leaves on `CPY` still reads that many bytes at most, counted from zero
            mns = {
                self.acc.dec.at(parse_hex(x)).mnemonic
                for b in lp.data["blocks"]
                for x in self.blocks[parse_hex(b)].data["ins"]
            }
            if "iny" not in mns or mns & {"dey", "tay", "ldy"}:
                return None
            ind = {"step": 1, "init": [0], "weak": True}
        if ind["step"] == 1 and min(ind["init"], default=1) == 0:
            for b in lp.data["blocks"]:
                for a in (parse_hex(x) for x in self.blocks[parse_hex(b)].data["ins"]):
                    ins = self.acc.dec.at(a)
                    if ins.mnemonic != "cpy":
                        continue
                    weak = ["weak"] if ind.get("weak") else []
                    if ins.mode == "imm":
                        return [int(ins.operand or 0)], "cpy_immediate", [lp.id, *weak]
                    st = self.oracle.get(a)
                    if ins.mode in ("abs", "zp") and st is not None:
                        m = st.cell(int(ins.operand or 0), self.env).members(16)
                        if m:
                            return sorted(m), "cell_values", [lp.id, f"state:{hx(a)}", *weak]
                    if ins.mode in ("abs", "zp"):
                        consts = self._constants(int(ins.operand or 0))
                        if consts:
                            return consts, "cell_values", [lp.id, "weak"]
            return None
        if ind["step"] == -1 and ind["init"]:
            return [max(ind["init"]) + 1], "loop", [lp.id]
        return None

    def _constants(self, cell: int) -> list[int]:
        """The values of a cell whose every writer stores an immediate (the state at the read
        does not know them, so the result is flow-insensitive and only inferred)."""
        out: set[int] = set()
        sites = self.writes.get(cell, [])
        for w in sites:
            b = self.block_at.get(w)
            got = [s for s in self.stores(b) if s[0] == w] if b is not None else []
            if len(got) != 1 or len(got[0][2]) != 1 or got[0][2][0].mode != "imm":
                return []
            out.add(got[0][2][0].base)
        return sorted(v for v in out if v)

    def run(self) -> None:
        for site, x in sorted(self.xref.items()):
            d = x.data
            if d["mode"] != "izy" or d["kind"] != "read":
                continue
            if d["bounded"] and d.get("loop_index"):  # already exact (a `counter` extent)
                continue
            p = parse_hex(d["base"])
            pairs = self._reaching(site, p)
            length = self._length(site)
            if not pairs:
                continue
            term = self.acc._terminator(site) if length is None else None
            for lo, hi in pairs:
                if length is not None:
                    self._extents(site, x, lo, hi, length)
                elif term is not None:
                    self._strings(site, x, lo, hi, term)

    def _sums(self, site: int, lo: Store, hi: Store) -> tuple[list[Term], Term, Term] | None:
        """The terms summed into a pointer, as (all, offsets, bases), less the values that give
        a pointer outside loaded data (each an open question)."""
        words = self._words(lo[2], hi[2])
        if words is None:
            return None
        terms = [self._term(a, b) for a, b in words]
        if any(t is None for t in terms):
            return None
        ts = sorted((t for t in terms if t is not None), key=lambda t: max(t.values))
        offs, bases = (ts[0], ts[1]) if len(ts) == 2 else (Term([0]), ts[0])
        if len(offs.values) * len(bases.values) > MAX_VALUES:
            return None
        self.dropped = []
        for t, other in ((bases, offs), (offs, bases)):
            self._cut(t, other, self.dropped)
        for t, v, total in self.dropped:
            self.unknowns.append(
                self.acc.unknown(
                    "offset_entry",
                    f"{hx(site)}:{hx(total)}",
                    f"{t.origin.get(v, 'a constant')} gives the pointer at {hx(site)} the value "
                    f"{hx(total)}, which is not loaded data",
                    "the table's real length (a directive or `rc64 propose extent`)",
                    "inferred",
                )
            )
        if not bases.values or not offs.values:
            return None
        return ts, offs, bases

    def _first_y(self, site: int) -> int | None:
        """The Y a `(p),Y` loop starts with: its induction record, else the `LDY #n` that ends
        the one block leading into the loop."""
        lp = self.acc.loop_of[site]
        ind = self.acc._counter(lp, "y")
        if ind is not None:
            return min(ind["init"]) if ind["step"] == 1 and len(ind["init"]) == 1 else None
        inside = {parse_hex(b) for b in lp.data["blocks"]}
        outer = [q for q in self.preds.get(parse_hex(lp.data["header"]), []) if q not in inside]
        if len(outer) != 1:
            return None
        y: int | None = None
        for a in (parse_hex(t) for t in self.blocks[outer[0]].data["ins"]):
            ins = self.acc.dec.at(a)
            if ins.mnemonic == "ldy" and ins.mode == "imm":
                y = int(ins.operand or 0)
            elif ins.mnemonic in ("ldy", "iny", "dey", "tay", "jsr"):
                y = None
        return y

    def _strings(self, site: int, x: Record, lo: Store, hi: Store, term: tuple[str, int]) -> None:
        """A pointer set from a table and read up to a terminator: every table entry is the
        start of one string (the messages of a print routine)."""
        y0 = self._first_y(site)
        got = self._sums(site, lo, hi)
        if got is None:
            return
        ts, offs, bases = got
        auth = weakest(x.authority, *(t.authority for t in ts))
        if y0 is None or not all(t.bounded for t in ts):
            auth = "inferred"
        sup = [x.id, f"ins:{hx(lo[0])}", f"ins:{hx(hi[0])}", self.acc.loop_of[site].id]
        tables: list[str] = []
        for t in ts:
            sup += t.supports
            for wlo, whi, idx, wauth, wsup in t.words:
                tables.append(self._table(wlo, whi, idx, wauth, wsup))
        made = False
        for v in sorted({(b + o + (y0 or 0)) & 0xFFFF for b in bases.values for o in offs.values}):
            stop = self.acc._scan(v, term, True)
            key = stop and self.acc._put(self.out, site, v, stop, "table", "terminator", auth, sup)
            if key:
                extra = self.out[key].setdefault("extra", {})
                extra.update(tables=sorted(tables), terminator=term_name(term))
                self._columns(extra, ts)
                made = True
        if made:
            self._drop_fallback(site)

    @staticmethod
    def _columns(extra: dict[str, Any], ts: list[Term]) -> None:
        """Name the low and high byte columns the pointer's words were read from."""
        cols = sorted({*map(tuple, extra.get("columns", [])), *(
            (hx(lo), hx(hi), n) for t in ts for lo, hi, n in t.cols
        )})  # fmt: skip
        if cols:
            extra["columns"] = [list(c) for c in cols]

    def _drop_fallback(self, site: int) -> None:
        """A real length replaces the guess this read had for the same start."""
        for key in [
            k for k, o in self.out.items()
            if o["evidence"] == "fallback" and o["sites"] == {hx(site)}
        ]:  # fmt: skip
            del self.out[key]

    def _extents(
        self, site: int, x: Record, lo: Store, hi: Store, length: tuple[list[int], str, list[str]]
    ) -> None:
        got = self._sums(site, lo, hi)
        if got is None:
            return
        ts, offs, bases = got
        dropped = self.dropped
        lens, basis, lsup = length
        weak = "weak" in lsup
        lsup = [x for x in lsup if x != "weak"]
        n = max(lens)
        auth = weakest(x.authority, *(t.authority for t in ts))
        if weak or len(lens) > 1 or not all(t.bounded for t in ts):
            auth = "inferred"
        sup = [x.id, f"ins:{hx(lo[0])}", f"ins:{hx(hi[0])}", *lsup]
        tables: list[str] = []
        for t in ts:
            sup += t.supports
            for wlo, whi, idx, wauth, wsup in t.words:
                tables.append(self._table(wlo, whi, idx, wauth, wsup))
        bad = {(t.values and v, total) for t, v, total in dropped}
        grid = frame_grids.grid(sorted(offs.values), lens)
        if grid is not None:
            # frames on one grid: each frame is one stride long, and the offsets off the grid
            # (another table's frames read through the same code) do not size this one
            n, basis, auth = grid, "grid", "inferred"
        on_grid = [o for o in sorted(offs.values) if grid is None or o % grid == 0]
        per_base: list[list[tuple[int, int]]] = []
        own: set[int] = set()  # bases that are the frames of another set (`close_bases`)
        for group, step in frame_grids.close_bases(bases.values, max(on_grid) + n, n):
            frames = [(b, b + step) for b in group]
            if all(self._data(a) for b, e in frames for a in range(b, e)):
                own.update(group)
                self._emit(site, frames, "base_spacing", "inferred", sup, tables, [group[0]])
        for b in sorted(set(bases.values) - own):
            spans: list[tuple[int, int]] = []
            for o in on_grid:
                v = (b + o) & 0xFFFF
                end = v
                while end < min(v + n, 0x10000) and self._data(end):
                    end += 1
                if end > v and (b, v) not in bad and (o, v) not in bad:
                    spans.append((v, end))
            run: list[tuple[int, int]] = []
            for sp in [*spans, None]:
                if sp is not None and (not run or sp[0] <= run[-1][1]):
                    run.append(sp)
                    continue
                if run:
                    per_base.append(run)
                run = [sp] if sp is not None else []
        # the runs of several table entries that sit end to end on one stride grid are one
        # extent with a group per entry, not one object per entry
        merged: list[tuple[list[tuple[int, int]], list[int]]] = []
        for run in sorted(per_base):
            if merged:
                prev, starts = merged[-1]
                both = sorted({*prev, *run})
                steps = {y[0] - x[0] for x, y in zip(both, both[1:], strict=False)}
                if run[0][0] <= max(e for _, e in prev) and len(steps) == 1:
                    merged[-1] = (both, [*starts, run[0][0]])
                    continue
            merged.append((run, [run[0][0]]))
        for run, starts in merged:
            key = self._emit(site, run, basis, auth, sup, tables, starts)
            if key:
                self._columns(self.out[key]["extra"], ts)
        self._drop_fallback(site)

    def _cut(self, t: Term, other: Term, dropped: list[tuple[Term, int, int]]) -> None:
        """Drop the values of `t` that give a pointer outside loaded data. A table whose index
        has no bound ends at the first such entry, and before the data its own entries name."""
        single = len(t.words) == 1 and not t.bounded
        keep: list[int] = []
        floor = 0x10000
        for v in sorted(t.values, key=lambda v: t.index.get(v, 0)):
            sums = [(v + u) & 0xFFFF for u in other.values]
            if single:
                at = t.words[0][0].base + t.index.get(v, 0)
                if at + 1 >= floor:
                    break  # the table has run into what it points at
            bad = [x for x in sums if not self._data(x)]
            if bad:
                dropped.append((t, v, bad[0]))
                if single:
                    break
                continue
            keep.append(v)
            if single:
                floor = min([floor, *(x for x in sums if x > t.words[0][0].base)])
        if single:
            lo, hi, idx, auth, sup = t.words[0]
            last = max((t.index.get(v, 0) for v in keep), default=-1)
            t.words = [(lo, hi, [i for i in idx if i <= last], auth, sup)] if keep else []
        t.values = keep

    def _data(self, a: int) -> bool:
        return 0 <= a <= 0xFFFF and bool(self.acc.mask[a]) and a not in self.acc.code_bytes

    def _emit(
        self,
        site: int,
        run: list[tuple[int, int]],
        basis: str,
        auth: str,
        sup: list[str],
        tables: list[str],
        starts: list[int],
    ) -> str | None:
        start, end = run[0][0], max(e for _, e in run)
        key = self.acc._put(self.out, site, start, end, "table", "offset_table", auth, sup)
        if key is None:
            return None
        steps = {b[0] - a[0] for a, b in zip(run, run[1:], strict=False)}
        extra = self.out[key].setdefault("extra", {})
        extra.update(count=len(run), tables=sorted(tables), length_basis=basis)
        extra["stride"] = steps.pop() if len(steps) == 1 else run[0][1] - run[0][0]
        # where each table entry's frames begin (one entry: nothing to group)
        extra["entries"] = sorted({*extra.get("entries", []), *(hx(a) for a in starts)})
        return key

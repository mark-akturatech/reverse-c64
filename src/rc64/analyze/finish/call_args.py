"""The `call_args` pass: per call site, what it passes and what that selects in the callee.

For every call site with an `entry_state` context, the callee is walked once per context with
the oracle's own step (`call_walk.py`). The record gives the callee's input registers and the
known cells of its read set at the site (`inputs`, the oracle's values: `derived`), each
indexed or indirect read of the callee with the addresses the walk gives it (`selects`), the
words read through a word-table accessor or a pointer (`words`) and the objects and strings
those reach (`reaches`). A register only an interrupt handler that does not hand it back makes
unknown is given as the site's block leaves it (`written`, under `assumes`: `inferred`); the
callee is then walked under that assumption (rule 10: the AI decides whether the handler can
come between). Contexts of one site are joined: the union of their values. For the AI stage
only: no load or analysis pass reads these records.
"""

from __future__ import annotations

import bisect
from collections.abc import Iterable
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.finish.call_walk import INDEXED, MAX_ADDRS, CallWalker, Walk
from rc64.analyze.finish.text_values import decode_text
from rc64.analyze.util import hx, image, parse_hex
from rc64.cpu import domain_abstract as d
from rc64.cpu.domain_abstract import AV
from rc64.cpu.state import AState
from rc64.store.records import Record, weakest

REGS = ("a", "x", "y")
WIDE = 4096  # a wide read's addresses are counted up to this many


def _join(vs: list[AV]) -> AV:
    out = vs[0]
    for v in vs[1:]:
        out = d.join(out, v)
    return out


def _known(v: AV) -> bool:
    return v.members(d.MAX_SET) is not None


class CallArgs(Pass):
    name = "call_args"
    stage = "finish"
    needs = frozenset({"routine", "entry_state", "ins", "summary", "object", "block"})
    uses = frozenset({"accessor", "text_value", "routine_context", "irq_handler"})
    produces = frozenset({"call_arg"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        w = CallWalker(view)
        if not w.ok:
            return
        self.w, self.view, self.img = w, view, image(view)
        self.routines = {parse_hex(r.data["entry"]): r for r in view.of("routine")}
        self.es: dict[tuple[int, str], Record] = {}
        for r in view.of("entry_state"):
            e = parse_hex(r.data["routine"][2:])
            for c in r.data["context"]:
                self.es[(e, c)] = r
        self.block_of: dict[int, list[int]] = {}
        for b in view.of("block"):
            seq = [parse_hex(a) for a in b.data["ins"]]
            for a in seq:
                self.block_of[a] = seq
        self.reads: dict[str, list[int]] = {}
        for rc in view.of("routine_context"):
            cells = [c for lo, hi in rc.data["reads"] for c in range(parse_hex(lo), parse_hex(hi))]
            self.reads[rc.data["routine"]] = cells
        objs = [o for o in view.of("object") if o.data.get("class") in ("data", "code")]
        objs.sort(key=lambda o: parse_hex(o.data["start"]))
        self.objs = objs
        self.starts = [parse_hex(o.data["start"]) for o in objs]
        self.texts = {t.data["object"]: t for t in view.of("text_value")}
        self.word_acc: dict[int, Record] = {}
        for acc in view.of("accessor"):
            if acc.data.get("kind") == "word_table":
                for at in acc.data["sites"]:
                    self.word_acc[parse_hex(at)] = acc
        self.lost: dict[str, list[str]] = {}  # register -> handlers that do not hand it back
        for h in view.of("irq_handler"):
            for reg in "AXY":
                if not h.data["preserves"].get(reg):
                    self.lost.setdefault(reg.lower(), []).append(h.id)
        self.memo: dict[tuple[Any, ...], Walk] = {}
        self.has_reads = {
            e: any(w.ins_at(a).mode in INDEXED for a in m) for e, m in w.members.items()
        }
        sites: dict[tuple[int, int], list[tuple[tuple[int, ...], AState]]] = {}
        for e, ctxs in w.contexts.items():
            if e not in self.routines:
                continue
            for key, st in ctxs.items():
                if key:
                    sites.setdefault((key[0], e), []).append((key, st))
        callees: dict[int, int] = {}
        for site, _e in sites:
            callees[site] = callees.get(site, 0) + 1
        for (site, e), cs in sorted(sites.items()):
            rid = f"call_arg:{hx(site)}" if callees[site] == 1 else f"call_arg:{hx(site)}:{hx(e)}"
            yield self._record(rid, site, e, sorted(cs, key=lambda c: c[0]))

    # ---- one site -----------------------------------------------------------------------------

    def _walk(self, e: int, st: AState, written: dict[str, AV] | None = None) -> Walk:
        """The walk of `e` from context state `st` (kept alive by the oracle's artifact, so
        its id names it), with the interrupt rule, or without it and `written` in the
        registers."""
        tag = tuple(sorted((x, str(v)) for x, v in written.items())) if written else None
        key = (e, id(st), tag)
        got = self.memo.get(key)
        if got is None:
            start = st
            if written:
                start = st.copy()
                for x, v in written.items():
                    setattr(start, x, v)
            got = self.memo[key] = self.w.walk(e, start, interrupts=not written)
        return got

    def _record(
        self, rid: str, site: int, e: int, cs: list[tuple[tuple[int, ...], AState]]
    ) -> Record:
        w, r = self.w, self.routines[e]
        names = ["<".join(hx(s) for s in key) for key, _st in cs]
        es = sorted({self.es[(e, n)].id for n in names if (e, n) in self.es})
        supports = [f"ins:{hx(site)}", r.id, *es]
        assumed = False
        regs = [x for x in r.data.get("inputs", []) if x in REGS]
        inputs: dict[str, str] = {}
        joined = {x: _join([getattr(st, x) for _k, st in cs]) for x in regs}
        for x in regs:
            inputs[x.upper()] = str(joined[x]) if _known(joined[x]) else "unknown"
        for c in self.reads.get(r.id, []):
            v = _join([w.read_at(st, site, c) for _k, st in cs])
            if _known(v):
                inputs[hx(c)] = str(v)
        data: dict[str, Any] = {"site": hx(site), "callee": r.id, "contexts": names}
        if inputs:
            data["inputs"] = inputs
        walks: list[Walk] = []
        if self.has_reads.get(e):
            written = self._written(site, regs, joined)
            if written:
                data["written"] = {x.upper(): str(v) for x, v in written.items()}
                handlers = sorted({h for x in written for h in self.lost.get(x, [])})
                data["assumes"] = {"interrupts_keep": sorted(x.upper() for x in written)}
                data["assumes"]["handlers"] = handlers
                supports += handlers
                assumed = True
            walks = [self._walk(e, st, written) for _k, st in cs]
        if walks:
            data["visits"] = sum(wk.visits for wk in walks)
            capped = any(wk.capped for wk in walks)
            partial = next((wk.partial for wk in walks if wk.partial), None)
            if capped:
                data["capped"] = True
            if partial:
                data["partial"] = partial
            if not capped and not partial:
                assumed = self._selects(walks, data, supports) or assumed
        cited = sorted(set(supports))
        got = [x.authority for i in cited if (x := self.view.get(i)) is not None]
        auth = "inferred" if assumed else weakest("derived", *got)
        return self.rec("call_arg", rid, auth, data, cited)

    def _written(self, site: int, regs: list[str], joined: dict[str, AV]) -> dict[str, AV]:
        """The input registers unknown at the site only through an interrupt handler that does
        not hand them back, as the site's block leaves them."""
        want = [x for x in regs if not _known(joined[x]) and x in self.lost]
        if not want:
            return {}
        st = self.w.block_regs(self.block_of.get(site, []), site)
        if st is None:
            return {}
        return {x: getattr(st, x) for x in want if _known(getattr(st, x))}

    # ---- selects, words and reaches -----------------------------------------------------------

    def _selects(self, walks: list[Walk], data: dict[str, Any], supports: list[str]) -> bool:
        """Fill `selects`, `words` and `reaches`; True when a word rests on bytes as loaded."""
        w = self.w
        loaded: set[int] = set()
        unknown = 0
        addrs: dict[int, set[int] | None] = {}
        counts: dict[int, int | None] = {}
        words: dict[int, set[str]] = {}
        for wk in walks:
            for a, st in wk.states.items():
                ins = w.ins_at(a)
                if ins.mode not in INDEXED or ins.info.access not in ("read", "modify"):
                    continue
                ea, ptr = w.address(st, ins)
                got = ea.members(MAX_ADDRS)
                if got is None or addrs.get(a, set()) is None:
                    wide = ea.members(WIDE)
                    addrs[a] = None
                    counts[a] = None if wide is None else max(len(wide), counts.get(a) or 0)
                else:
                    addrs.setdefault(a, set()).update(got)  # type: ignore[union-attr]
                if ptr is not None and (pw := ptr.members(MAX_ADDRS)) is not None:
                    for v in pw:
                        words.setdefault(v, set()).add(f"pointer {hx(a)}")
            for word, by, cells in self._table_words(wk):
                if word is None:
                    unknown += 1
                    continue
                words.setdefault(word, set()).add(by)
                supports.append(by.split()[0])
                loaded.update(cells)
        sel = []
        for a in sorted(addrs):
            ins = w.ins_at(a)
            item: dict[str, Any] = {"site": hx(a), "mode": ins.mode, "base": hx(ins.operand or 0)}
            listed = addrs[a]
            if listed is not None and len(listed) > MAX_ADDRS:  # (the contexts' union)
                counts[a], listed = len(listed), None
            if listed is None:
                item["count"] = counts[a] if counts.get(a) is not None else "many"
            else:
                item["addresses"] = [hx(x) for x in sorted(listed)]
            sel.append(item)
        if sel:
            data["selects"] = sel
        if words:
            data["words"] = [{"value": hx(v), "by": sorted(b)} for v, b in sorted(words.items())]
            reaches = [self._reach(v, supports) for v in sorted(words)]
            if any(reaches):
                data["reaches"] = [x for x in reaches if x is not None]
        if unknown:
            data["words_unknown"] = unknown
        if loaded:
            data.setdefault("assumes", {})["as_loaded"] = [hx(x) for x in sorted(loaded)]
        return bool(loaded)

    def _table_words(self, wk: Walk) -> list[tuple[int | None, str, list[int]]]:
        """Words read from one entry of a word-table accessor: its low and high reads in this
        walk each reach one address, a byte apart, and both bytes are known there. None for
        a table read whose word this walk does not know (the record then says how many)."""
        w = self.w
        out: list[tuple[int | None, str, list[int]]] = []
        for lo_site, acc in self.word_acc.items():
            # (the low and high reads a byte apart: the accessor can start past the operand,
            # at the one entry a constant index reads)
            if lo_site not in wk.states:
                continue
            start = w.ins_at(lo_site).operand or 0
            for hi_site in (parse_hex(s) for s in acc.data["sites"]):
                if hi_site not in wk.states or w.ins_at(hi_site).operand != start + 1:
                    continue
                lo_ea, _ = w.address(wk.states[lo_site], w.ins_at(lo_site))
                hi_ea, _ = w.address(wk.states[hi_site], w.ins_at(hi_site))
                if not (
                    lo_ea.is_const and hi_ea.is_const and hi_ea.const == (lo_ea.const or 0) + 1
                ):
                    out.append((None, acc.id, []))  # (more than one entry: no word)
                    continue
                x = lo_ea.const or 0
                lo = w.read_at(wk.states[lo_site], lo_site, x)
                hi = w.read_at(wk.states[hi_site], hi_site, x + 1)
                if lo.is_const and hi.is_const:
                    out.append(((lo.const or 0) | (hi.const or 0) << 8, acc.id, []))
                    continue
                # (no store the program lists writes the two bytes; only a store to an unknown
                # address could have: the bytes as loaded, under that assumption)
                lo2, hi2 = w.as_loaded(x, lo), w.as_loaded(x + 1, hi)
                if lo2 is not None and hi2 is not None:
                    word = (lo2.const or 0) | (hi2.const or 0) << 8
                    out.append((word, f"{acc.id} as loaded", [x, x + 1]))
                else:
                    out.append((None, acc.id, []))
        return out

    def _reach(self, v: int, supports: list[str]) -> dict[str, Any] | None:
        i = bisect.bisect_right(self.starts, v) - 1
        if i < 0:
            return None
        o = self.objs[i]
        if not v < parse_hex(o.data["end"]):
            return None
        supports.append(o.id)
        out: dict[str, Any] = {"word": hx(v), "object": o.id, "kind": o.data.get("kind")}
        t = self.texts.get(o.id)
        if t is None:
            return out
        for s in t.data["strings"]:
            a, b = parse_hex(s["start"]), parse_hex(s["end"])
            if a <= v < b:
                end = b - 1 if s["terminator"] != "none" else b
                body = bytes(self.img.read(x) for x in range(v, end))
                out["text"] = s["text"] if v == a else decode_text(body, s["encoding"])
                supports.append(t.id)
                break
        return out

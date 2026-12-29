"""The `table_formulas` pass: the generator formula a person would have written a table with.
Fits the loaded bytes of every table span against the families of
`generators` and writes one `table_formula` per exact fit, or one `table_near` when the best
family misses at most an eighth of the entries.

Spans are data objects the source writes as bytes: not sprites, charsets, bitmaps, screens,
colours, text, BASIC or padding (already one `.fill`), and not the columns of a dispatch table (a
table of addresses whose entries are labels keeps its `.word` labels: the renderer decides, as
only it knows the names). A table of two-byte entries (`.fillword`) needs a fact that says so.
A pair of columns (one value's low and high bytes) comes only from a fact: an `accessor` with a
`pair`, a sampler `cand` of form `lo_hi` or `hi_lo`, or the two equal halves of one object whose
columns together fit; never from two tables lying side by side. A base may be written as a label
only when a fact says the entries are addresses (an `address_table` or `word_table` accessor, a
layout row of addresses or a `table_cand` of the table); otherwise it stays a number.

The record holds addresses, never names, so a rename moves no fact; the renderer names the base.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.finish import generators as g
from rc64.analyze.util import hx, image, parse_hex
from rc64.store.records import Record, weakest

SKIP_KINDS = {
    "sprites",
    "charset",
    "bitmap",
    "screen_data",
    "screen_unused",
    "colours",
    "text",
    "screen_text",
    "padding",
    "basic_stub",
    "basic_program",
}
ADDRESS_KINDS = ("address_table", "word_table")
PAIR_FORMS = {"lo_hi": (0, 1), "hi_lo": (1, 0)}  # cand form -> (low column, high column) order


def spans(view: StoreView) -> dict[int, Record]:
    """Start -> the data object of every table span."""
    dispatch = {parse_hex(str(d.data[k])) for d in view.of("dispatch_table") for k in ("lo", "hi")}
    out: dict[int, Record] = {}
    for o in view.of("object"):
        if o.data.get("class") != "data" or o.data.get("kind") in SKIP_KINDS:
            continue
        s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"])
        if e - s >= g.MASK2_MIN and s not in dispatch:
            out[s] = o
    return out


def _pairs(view: StoreView) -> list[tuple[int, int, int, list[str]]]:
    """(low column, high column, entries, evidence ids) from the facts that pair columns."""
    out = []
    for a in view.of("accessor"):
        if a.data.get("pair") and a.data.get("part") in ("lo", "hi"):
            s, other = parse_hex(a.data["start"]), parse_hex(str(a.data["pair"]))
            n = parse_hex(a.data["end"]) - s
            lo, hi = (s, other) if a.data["part"] == "lo" else (other, s)
            out.append((lo, hi, n, [a.id]))
    for c in view.of("cand"):
        form = (c.data.get("params") or {}).get("form")
        if form in PAIR_FORMS:
            s = parse_hex(c.data["start"])
            n = (parse_hex(c.data["end"]) - s) // 2
            lo, hi = PAIR_FORMS[form]
            out.append((s + lo * n, s + hi * n, n, [c.id]))
    return sorted(out)


def _addresses(view: StoreView) -> dict[int, list[str]]:
    """Start of a column -> the records that say its entries are addresses."""
    out: dict[int, list[str]] = {}
    for a in view.of("accessor"):
        if a.data.get("kind") in ADDRESS_KINDS:
            out.setdefault(parse_hex(a.data["start"]), []).append(a.id)
            if a.data.get("pair"):
                out.setdefault(parse_hex(str(a.data["pair"])), []).append(a.id)
    for lay in view.of("layout"):
        at = parse_hex(lay.data["start"])
        if any(r["format"] == "address" for r in lay.data["rows"]):
            out.setdefault(at, []).append(lay.id)
    for t in view.of("table_cand"):
        for k in ("lo", "hi"):
            if t.data.get(k):
                out.setdefault(parse_hex(str(t.data[k])), []).append(t.id)
    return out


def _words(view: StoreView) -> dict[int, list[str]]:
    """Start -> the records that say the table holds two-byte entries, low byte first: a
    `word_table` accessor, a `table_cand` or a sampler `cand` of form `words`."""
    out: dict[int, list[str]] = {}
    for a in view.of("accessor"):
        if a.data.get("kind") == "word_table":
            out.setdefault(parse_hex(a.data["start"]), []).append(a.id)
    for t in view.of("table_cand"):
        if t.data.get("form") == "words" and t.data.get("lo"):
            out.setdefault(parse_hex(str(t.data["lo"])), []).append(t.id)
    for c in view.of("cand"):
        if (c.data.get("params") or {}).get("form") == "words":
            out.setdefault(parse_hex(c.data["start"]), []).append(c.id)
    return out


class TableFormulas(Pass):
    name = "table_formulas"
    stage = "finish"
    needs = frozenset({"object", "layout"})
    uses = frozenset({"accessor", "cand", "table_cand", "dispatch_table"})
    produces = frozenset({"table_formula", "table_near"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        img = image(view)
        objs = spans(view)
        addrs = _addresses(view)
        wide = _words(view)
        done: set[int] = set()

        def read(s: int, n: int) -> list[int]:
            return [img.read(a) for a in range(s, s + n)]

        def size(o: Record) -> int:
            return parse_hex(o.data["end"]) - parse_hex(o.data["start"])

        # pairs of objects first: each column one object, the same length
        for lo, hi, n, ev in _pairs(view):
            a, b = objs.get(lo), objs.get(hi)
            if a is None or b is None or lo in done or hi in done or lo == hi:
                continue
            if size(a) != n or size(b) != n:
                continue
            words = [x | y << 8 for x, y in zip(read(lo, n), read(hi, n), strict=True)]
            where = addrs.get(lo, []) + addrs.get(hi, [])
            first, second = (a, b) if lo < hi else (b, a)
            got = g.fit(g.Series(words, 2, bool(where)))
            if got is not None:
                done |= {lo, hi}
                form = "lo" if lo < hi else "hi"
                yield self._record(got, first, second, form, n, where, ev)
        # then each object on its own: bytes, then its halves as one word's columns; the low
        # note columns first: a lone high column needs one to say which tuning it is
        lows = self._low_note_tables(objs, done, read, size)
        for s, o in sorted(objs.items()):
            if s in done:
                continue
            n = size(o)
            ev = addrs.get(s, [])
            vals = read(s, n)
            if s in wide and n % 2 == 0 and n // 2 >= g.STRIDE_MIN:
                pairs = [x | y << 8 for x, y in zip(vals[::2], vals[1::2], strict=True)]
                fit = g.fit(g.Series(pairs, 2, bool(ev)))
                if fit is not None:
                    yield self._record(fit, o, None, "words", n // 2, ev, wide[s])
                    continue
            # (the same length first, then the nearest: a choice between exact fits, never a
            # pairing)
            order = sorted(lows, key=lambda x: (x[1] != n, abs(x[0] - s)))
            low_notes = tuple(dict.fromkeys(name for _a, _n, name in order))
            series = g.Series(vals, 1, bool(ev), low_notes=low_notes)
            fit = g.fit(series)
            if fit is not None:
                yield self._record(fit, o, None, "bytes", n, ev)
                continue
            if n % 2 == 0 and n // 2 >= g.STRIDE_MIN:
                halves = self._halves(vals, bool(ev))
                if halves is not None:
                    yield self._record(halves[1], o, None, halves[0], n // 2, ev)
                    continue
            best = g.best_near(series)
            if best is not None:
                yield self._near(best, o, n)

    @staticmethod
    def _low_note_tables(
        objs: dict[int, Record],
        done: set[int],
        read: Callable[[int, int], list[int]],
        size: Callable[[Record], int],
    ) -> list[tuple[int, int, str]]:
        """(start, entries, note function) of every byte column that is a table's low bytes,
        exactly or but for a few typos."""
        out: list[tuple[int, int, str]] = []
        for s, o in sorted(objs.items()):
            vals = read(s, size(o))
            if s in done or len(vals) < g.NOTES_MIN:
                continue
            series = g.Series(vals, 1)
            fit = g.fit(series) or g.best_near(series)
            if fit is not None:
                out += [(s, len(vals), fn.name) for fn in fit.functions]
        return out

    @staticmethod
    def _halves(vals: list[int], addresses: bool) -> tuple[str, g.Fit] | None:
        """The two halves of one object as the low and high columns of one word series (`lohi`,
        or `hilo` with the high column first). Nothing but the bytes says they belong together, so
        the low column must carry into the high one: when each is constant or steps evenly on its
        own, they are two tables."""
        h = len(vals) // 2
        for form, (lo_at, hi_at) in (("lohi", (0, h)), ("hilo", (h, 0))):
            lo_col, hi_col = vals[lo_at : lo_at + h], vals[hi_at : hi_at + h]
            if g.even(hi_col):
                continue
            words = [x | y << 8 for x, y in zip(lo_col, hi_col, strict=True)]
            fit = g.fit(g.Series(words, 2, addresses))
            if fit is not None:
                return form, fit
        return None

    def _record(
        self,
        fit: g.Fit,
        o: Record,
        pair: Record | None,
        form: str,
        count: int,
        addresses: list[str],
        paired_by: list[str] | None = None,
    ) -> Record:
        """`addresses`: the records that say the entries are addresses (the base may be named);
        `paired_by`: the records that join the two columns."""
        s = parse_hex(o.data["start"])
        ev = sorted({*addresses, *(paired_by or [])})
        supports = [o.id, *([pair.id] if pair is not None else []), *ev]
        width = 1 if form == "bytes" else 2
        # (the first value of a lone byte column is half an address, never one)
        named = width == 2 and fit.family == "stride" and addresses and fit.params["step"] != 0
        data: dict[str, Any] = {
            "object": o.id,
            "start": o.data["start"],
            "end": o.data["end"],
            "pair": None
            if pair is None
            else {"object": pair.id, "start": pair.data["start"], "end": pair.data["end"]},
            "family": fit.family,
            "params": fit.params,
            "count": count,
            "form": form,
            "width": width,
            "expr": fit.expr,
            "functions": [
                {"name": f.name, "params": list(f.params), "body": f.body} for f in fit.functions
            ],
            "comment": fit.comment,
            "named_base": hx(int(fit.params["base"])) if named else None,
        }
        auth = weakest("derived", o.authority, *([pair.authority] if pair is not None else []))
        return self.rec("table_formula", f"table_formula:{hx(s)}", auth, data, supports)

    def _near(self, fit: g.Fit, o: Record, count: int) -> Record:
        s = parse_hex(o.data["start"])
        data = {
            "object": o.id,
            "start": o.data["start"],
            "end": o.data["end"],
            "family": fit.family,
            "params": fit.params,
            "count": count,
            "expr": fit.expr,
            "comment": fit.comment,
            "missed": list(fit.missed),
        }
        return self.rec(
            "table_near", f"table_near:{hx(s)}", weakest("derived", o.authority), data, [o.id]
        )

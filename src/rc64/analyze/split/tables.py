"""The `split_tables` pass: what the bytes of a table are, where its reads say so.

- address tables: the low and high columns (or words) of a dispatch table, and of a table whose
  words are exactly the values a pointer takes, as `address` rows naming their targets;
- record arrays: a table read in records (an offset table's stride, or the one step between
  the values of the pointer that reads it), else the stride its own bytes repeat at (a guess);
- parallel arrays: tables of one length read with one index register in one loop;
- the sampler kinds (bit masks, row tables, sines, frequency tables, quarter squares), with
  the fitted parameters as the comment.

Nothing here claims a boundary: every extent is an accessor's or a candidate's own.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.base import RunContext, StoreView
from rc64.analyze.data.samplers import SAMPLERS, describe
from rc64.analyze.split.common import (
    Row,
    Splitter,
    authority_of,
    hex_rows,
    record_stride,
    row,
    span,
    splitter_types,
)
from rc64.analyze.util import hx, image, parse_hex
from rc64.store.records import Record

SAMPLED = frozenset(k for k, _, _ in SAMPLERS)
REPEAT_MIN = 4  # records an inferred stride must show
REPEAT_SHARE = 0.6  # of the bytes equal to the byte one stride on


@dataclass
class Spec:
    start: int
    end: int
    kind: str
    rows: list[Row]
    authority: str
    cites: set[str]
    extra: dict[str, Any] = field(default_factory=dict)


def repeat_stride(data: bytes) -> int | None:
    """The record size a table's own bytes suggest: the stride (2 to 32, dividing the length,
    at least four records) at which most bytes equal the byte one record on, when it beats
    every other stride."""
    n = len(data)
    best: tuple[float, int] | None = None
    for s in range(2, min(32, n // REPEAT_MIN) + 1):
        if n % s:
            continue
        same = sum(1 for i in range(n - s) if data[i] == data[i + s]) / (n - s)
        if best is None or same > best[0] + 1e-9:
            best = (same, s)
    if best is None or best[0] < REPEAT_SHARE:
        return None
    one = sum(1 for i in range(n - 1) if data[i] == data[i + 1]) / (n - 1)
    return best[1] if best[0] > one + 0.2 else None


class SplitTables(Splitter):
    name = "split_tables"
    family = "tables"
    needs = frozenset({"accessor", "dispatch_table", "cand"})
    uses = frozenset(
        {"pointer", "loop", "ins", "sink", "xref", "block", "signature_match", "routine"}
    )
    produces = splitter_types("tables")

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        self.view = view
        self.img = image(view)
        self.sunk = sorted(span(s) for s in view.of("sink"))
        self.specs: dict[int, Spec] = {}
        self.player: list[tuple[int, int]] | None = None
        self._dispatch()
        self._pointer_tables()
        self._records(guess=False)
        self._sampled()
        self._pointer_columns()
        self._records(guess=True)
        self._parallel()
        for a in sorted(self.specs):
            sp = self.specs[a]
            yield self.split(
                sp.start, sp.end, sp.kind, sp.rows, sp.authority, sp.cites, [], None, **sp.extra
            )

    def _free(self, s: int, e: int) -> bool:
        """No sink gives the bytes a kind, and no table is described there yet."""
        if any(a < e and s < b for a, b in self.sunk):
            return False
        return not any(sp.start < e and s < sp.end for sp in self.specs.values())

    def _put(
        self, s: int, e: int, kind: str, rows: list[Row], cites: Iterable[str], **extra: Any
    ) -> None:
        if e > s and not any(sp.start < e and s < sp.end for sp in self.specs.values()):
            cites = set(cites)
            self.specs[s] = Spec(s, e, kind, rows, authority_of(self.view, cites), cites, extra)

    # address tables ---------------------------------------------------------------------------

    def _address(
        self, lo: int, hi: int, n: int, words: bool, targets: list[int], cites: set[str], **x: Any
    ) -> None:
        names = [hx(t) for t in targets]
        cites = {*cites, *(f"ins:{t}" for t in names if self.view.get(f"ins:{t}") is not None)}
        if words:
            self._put(
                lo, lo + 2 * n, "address_table", [row(2, n, "address")], cites, targets=names, **x
            )
            return
        for part, a, other in (("lo", lo, hi), ("hi", hi, lo)):
            rows = [row(1, n, "address", part=part)]
            self._put(a, a + n, "address_table", rows, cites, targets=names, pair=hx(other), **x)

    def _dispatch(self) -> None:
        for d in sorted(self.view.of("dispatch_table"), key=lambda r: r.id):
            lo, hi, n = parse_hex(d.data["lo"]), parse_hex(d.data["hi"]), int(d.data["count"])
            targets = [parse_hex(t) for t in d.data.get("targets", [])]
            extra = {"entry": "address - 1"} if d.data.get("rts") else {}
            self._address(lo, hi, n, bool(d.data.get("words")), targets, {d.id}, **extra)

    def _pointer_tables(self) -> None:
        """Tables a pointer is loaded from: the columns `accessors` names, and touching
        tables of one length whose words are exactly a pointer's values."""
        for a in sorted(self.view.of("accessor"), key=lambda r: r.id):
            for lo_s, hi_s, n in a.data.get("columns", []):
                lo, hi = parse_hex(lo_s), parse_hex(hi_s)
                words = [self.img.read(lo + i) | self.img.read(hi + i) << 8 for i in range(n)]
                self._address(lo, hi, int(n), False, sorted(set(words)), {a.id})
            if a.data["kind"] == "word_table" and not self._in_player(a):
                s, e = span(a)
                words = [self.img.read(i) | self.img.read(i + 1) << 8 for i in range(s, e - 1, 2)]
                self._address(s, s, len(words), True, sorted(set(words)), {a.id})
        accs = sorted(
            (
                (*span(a), a)
                for a in self.view.of("accessor")
                if a.data["kind"] in ("table", "address_table")
            ),
            key=lambda t: (t[0], t[1], t[2].id),
        )
        by_start = {s: (e, a) for s, e, a in accs}
        for p in sorted(self.view.of("pointer"), key=lambda r: r.id):
            if not p.data.get("values_known") or len(p.data["values"]) < 2:
                continue
            values = {parse_hex(v) for v in p.data["values"]}
            for s, e, a in accs:
                nxt = by_start.get(e)
                if nxt is None or nxt[0] - e != e - s or not self._free(s, nxt[0]):
                    continue
                n = e - s
                for lo, hi in ((s, e), (e, s)):
                    named = {self.img.read(lo + i) | self.img.read(hi + i) << 8 for i in range(n)}
                    if named <= values and len(named) >= 2:
                        self._address(lo, hi, n, False, sorted(named), {p.id, a.id, nxt[1].id})
                        break

    def _in_player(self, a: Record) -> bool:
        """Whether a known player's code (a `signature_match` of family `player`) reads the
        table: `split_music`'s template describes it."""
        if self.player is None:
            self.player = []
            for m in self.view.of("signature_match"):
                for rid in m.data.get("routines", []) if m.data.get("family") == "player" else []:
                    rt = self.view.get(rid)
                    for x, y in (rt.data.get("ranges") or []) if rt is not None else []:
                        self.player.append((parse_hex(x), parse_hex(y)))
        return any(s <= parse_hex(x) < e for x in a.data["sites"] for s, e in self.player)

    def _pointer_columns(self) -> None:
        """Low and high columns a pointer is loaded from (`pointer_tables`), where no fit
        (a screen row table, say) describes them already and no known player's template
        (`split_music`) owns the code that loads them."""
        for a in sorted(self.view.of("accessor"), key=lambda r: r.id):
            if self._in_player(a):
                continue
            if a.data["kind"] == "address_table" and a.data.get("part") == "lo":
                lo, hi = parse_hex(a.data["start"]), parse_hex(a.data["pair"])
                n = parse_hex(a.data["end"]) - lo
                words = [self.img.read(lo + i) | self.img.read(hi + i) << 8 for i in range(n)]
                self._address(lo, hi, n, False, sorted(set(words)), {a.id})

    # values and records -----------------------------------------------------------------------

    def _sampled(self) -> None:
        for c in sorted(self.view.of("cand"), key=lambda r: r.id):
            kind = c.data["kind"]
            if kind not in SAMPLED:
                continue
            s, e = span(c)
            p = c.data["params"]
            what = describe(kind, p)
            form = p.get("form", "bytes")
            if form == "words":
                rows = [row(2, (e - s) // 2, "word", comment=what)]
            elif form in ("lo_hi", "hi_lo"):
                n = (e - s) // 2
                first, second = ("low", "high") if form == "lo_hi" else ("high", "low")
                rows = [
                    row(1, n, "hex", comment=f"{first} bytes: {what}"),
                    row(1, n, "hex", comment=f"{second} bytes"),
                ]
            else:
                rows = [row(1, e - s, "hex", comment=what)]
            self._put(s, e, kind, rows, {c.id}, params=p)

    def _records(self, guess: bool) -> None:
        """Record arrays: by how the table is read, then (`guess`) by how its bytes repeat."""
        for a in sorted(self.view.of("accessor"), key=lambda r: (span(r), r.id)):
            s, e = span(a)
            if a.data["kind"] != "table" or not self._free(s, e):
                continue
            stride = record_stride(self.view, a)
            if not guess and stride is not None and 2 <= stride < e - s:
                rows = [row(stride, (e - s) // stride), *hex_rows((e - s) % stride)]
                self._put(s, e, "table", rows, {a.id}, stride=stride, stride_basis="reads")
            if not guess or a.data.get("size_evidence") == "terminator":
                continue
            found = repeat_stride(bytes(self.img.read(x) for x in range(s, e)))
            if found is not None:
                self._put(s, e, "table", [row(found, (e - s) // found)], {a.id}, stride=found)
                self.specs[s].authority = "inferred"
                self.specs[s].extra["stride_basis"] = "repeat"

    def _parallel(self) -> None:
        """Tables of one length read with one index register in one loop are columns of one
        array of records: each says which tables it runs beside."""
        site_acc: dict[str, list[Record]] = {}
        for a in self.view.of("accessor"):
            if a.data["kind"] == "table" and a.data.get("size_evidence") == "counter":
                for site in a.data["sites"]:
                    site_acc.setdefault(site, []).append(a)
        blocks = {b.data["start"]: b for b in self.view.of("block")}
        for lp in sorted(self.view.of("loop"), key=lambda r: r.id):
            by: dict[tuple[str, int], dict[int, Record]] = {}
            for b in lp.data["blocks"]:
                for site in blocks[b].data["ins"] if b in blocks else []:
                    x = self.view.get(f"xref:{site}")
                    if x is None or x.data.get("mode") not in ("abx", "aby"):
                        continue
                    for a in site_acc.get(site, []):
                        s, e = span(a)
                        by.setdefault((x.data["index"], e - s), {})[s] = a
            for (_, n), members in sorted(by.items()):
                if len(members) < 2 or n < 2:
                    continue
                starts = sorted(members)
                for s in starts:
                    a = members[s]
                    if s not in self.specs and self._free(s, s + n):
                        self._put(s, s + n, "table", [row(1, n)], {a.id})
                    sp = self.specs.get(s)
                    if sp is not None and sp.end == s + n:
                        sp.cites |= {lp.id, *(m.id for m in members.values())}
                        sp.extra["parallel"] = [hx(x) for x in starts]

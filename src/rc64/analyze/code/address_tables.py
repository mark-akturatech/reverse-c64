"""The `address_tables` pass: tables of code addresses in bytes that are not proven code.

Three forms are searched, each needing at least `MIN_HITS` consecutive entries that all land on
an instruction start of proven code or on an island start, with at least two different targets:
- `words`: little-endian words;
- `words_minus_one`: words holding the address minus one (an `RTS` dispatch table);
- `split`: a low-byte table and a high-byte table of equal length, one right after the other in
  either order (`minus_one` says whether the pairs hold the address minus one).
Where candidates overlap, the one with the most entries on a routine entry, a block start or an
island start wins, then the longest.

A candidate is `inferred` and proves nothing. `entries` walks its island targets as inferred
code. Promotion is vector tracking's job: when proven code reads the table by index into an
indirect transfer there is a `dispatch_table` over the same cells, the candidate records it as
`adopted`, and only the targets vector tracking gives become entries (its index bound decides
which). The stack page is never searched: return addresses there are `stack_entries`' business.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.util import hx, image, parse_hex, program_mask, runs
from rc64.store.records import Record

MIN_HITS = 3
MAX_SPLIT = 128  # entries in a split table (the pair distance searched)
FORM_ORDER = ["words", "words_minus_one", "split"]
STACK = range(0x0100, 0x0200)


@dataclass
class Cand:
    form: str
    plus: int  # 1 when the cells hold the address minus one
    lo: int  # cell of entry 0's low byte
    hi: int  # cell of entry 0's high byte
    stride: int  # 2 for words, 1 for split
    targets: list[int]
    strong: int = 0

    @property
    def spans(self) -> list[tuple[int, int]]:
        n = len(self.targets)
        if self.stride == 2:
            return [(self.lo, self.lo + 2 * n)]
        return sorted([(self.lo, self.lo + n), (self.hi, self.hi + n)])


class AddressTables(Pass):
    name = "address_tables"
    needs = frozenset({"ins", "island", "image"})
    uses = frozenset({"block", "routine", "dispatch_table", "ram_window"})
    produces = frozenset({"table_cand"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        self.data = image(view).data
        mask = program_mask(view)
        proven_start: set[int] = set()
        closed: set[int] = set(STACK)
        for r in view.of("ins"):
            if r.authority == "inferred":
                continue
            a = parse_hex(r.data.get("stored_at") or r.data["addr"])
            proven_start.add(parse_hex(r.data["addr"]))
            closed.update(range(a, a + int(r.data["len"])))
        islands = {parse_hex(i.data["start"]): i.id for i in view.of("island")}
        strong = set(islands)
        strong.update(parse_hex(r.data["entry"]) for r in view.of("routine"))
        strong.update(parse_hex(b.data["start"]) for b in view.of("block"))
        self.tgt = bytearray(0x10000)
        for a in proven_start | set(islands):
            self.tgt[a] = 1
        self.open = bytearray(0x10000)
        for a in range(0x10000):
            if mask[a] and a not in closed:
                self.open[a] = 1
        cands = [*self._words(), *self._split()]
        for c in cands:
            c.strong = sum(t in strong for t in c.targets)
        cands.sort(key=lambda c: (-c.strong, -len(c.targets), FORM_ORDER.index(c.form), c.lo))
        used = bytearray(0x10000)
        tables = view.of("dispatch_table")
        for c in cands:
            cells = [a for s, e in c.spans for a in range(s, e)]
            if any(used[a] for a in cells):
                continue
            for a in cells:
                used[a] = 1
            hit = sorted({islands[t] for t in c.targets if t in islands})
            adopted = sorted(t.id for t in tables if self._same_cells(c, t))
            yield self.rec(
                "table_cand",
                f"table_cand:{hx(c.spans[0][0])}:{c.form}",
                "inferred",
                {
                    "form": c.form,
                    "minus_one": bool(c.plus),
                    "lo": hx(c.lo),
                    "hi": hx(c.hi),
                    "stride": c.stride,
                    "count": len(c.targets),
                    "ranges": [[hx(s), hx(e)] for s, e in c.spans],
                    "targets": [hx(t) for t in c.targets],
                    "islands": hit,
                    "strong": c.strong,
                    "adopted": adopted,
                },
                hit + adopted + [f"ins:{hx(t)}" for t in c.targets if t in proven_start],
            )

    def _hit(self, lo: int, hi: int, plus: int) -> int:
        """The target of the pair at cells lo and hi, or -1 when it is not a code address."""
        if not (self.open[lo] and self.open[hi]):
            return -1
        t = ((self.data[lo] | self.data[hi] << 8) + plus) & 0xFFFF
        return t if self.tgt[t] else -1

    @staticmethod
    def _enough(targets: list[int]) -> bool:
        return len(targets) >= MIN_HITS and len(set(targets)) >= 2

    def _words(self) -> Iterator[Cand]:
        for plus, form in ((0, "words"), (1, "words_minus_one")):
            for parity in (0, 1):
                run: list[int] = []
                for a in range(parity, 0x10000, 2):
                    t = self._hit(a, a + 1, plus) if a < 0xFFFF else -1
                    if t >= 0:
                        run.append(t)
                        continue
                    if self._enough(run):
                        yield Cand(form, plus, a - 2 * len(run), a - 2 * len(run) + 1, 2, run)
                    run = []

    def _split(self) -> Iterator[Cand]:
        for plus in (0, 1):
            pages = {((t - plus) & 0xFFFF) >> 8 for t in range(0x10000) if self.tgt[t]}
            # a high-byte table is a run of bytes that are each the page of some target
            high = list(runs(a for a in range(0x10000) if self.open[a] and self.data[a] in pages))
            for n in range(MIN_HITS, MAX_SPLIT + 1):
                for s, e in high:
                    if e - s < n:
                        continue
                    for off in (-n, n):  # the low table right before, or right after
                        yield from self._split_in(s, e, n, off, plus)

    def _split_in(self, s: int, e: int, n: int, off: int, plus: int) -> Iterator[Cand]:
        got: list[int] = []  # targets of the pairs ending at the current high byte
        for h in range(s, e):
            lo = h + off
            t = self._hit(lo, h, plus) if 0 <= lo < 0x10000 else -1
            if t < 0:
                got = []
                continue
            got.append(t)
            if len(got) >= n and self._enough(got[-n:]):
                first = h - n + 1
                yield Cand("split", plus, first + off, first, 1, got[-n:])

    @staticmethod
    def _same_cells(c: Cand, table: Record) -> bool:
        """Whether a dispatch table of vector tracking reads this candidate's cells."""
        lo, hi = parse_hex(table.data["lo"]), parse_hex(table.data["hi"])
        k = lo - c.lo
        return hi - c.hi == k and k % c.stride == 0 and 0 <= k < c.stride * len(c.targets)


def walkable(view: StoreView) -> Iterable[tuple[int, str]]:
    """(island start, candidate id) for every table that vector tracking has not adopted: the
    `entries` pass walks these as inferred code. A target in proven code is reached already."""
    islands = {i.id: parse_hex(i.data["start"]) for i in view.of("island")}
    for c in view.of("table_cand"):
        if c.data["adopted"]:
            continue
        for iid in c.data["islands"]:
            if iid in islands:
                yield islands[iid], c.id

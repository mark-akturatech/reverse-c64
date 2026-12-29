"""The `split_packed` pass: packed blocks, bounded by running their depacker.

A depacker is a routine the `idioms` pass matched as a `decruncher` (by shape or by a packer
signature) that names its source pointer. For every context it is entered in with a known
source pointer, the depacker is run on the sandbox (`split.packed_steps` steps at most,
default 5,000,000). The packed block is the run of bytes it read at the pointer, and
`unpacks_to` the range it wrote through its destination pointer.

A run that does not come back (the step cap, or it left the program) proves nothing about
the end: the block keeps its start, ends at the next boundary other evidence gives, and is a
guess with an open question.
"""

from __future__ import annotations

from collections.abc import Iterable

from rc64.analyze.base import RunContext, StoreView
from rc64.analyze.split.common import (
    Splitter,
    authority_of,
    code_bytes,
    hex_rows,
    span,
    splitter_types,
)
from rc64.analyze.split.replay import replay
from rc64.analyze.util import hx, parse_hex, program_mask
from rc64.store.records import Record
from rc64.trace.sandbox import concretise, contexts

STEPS = "split.packed_steps"
FAMILIES = ("packer", "decruncher")


class SplitPacked(Splitter):
    name = "split_packed"
    family = "packed"
    needs = frozenset({"idiom_match", "state"})
    uses = frozenset({"copy", "ins", "entry_state", "accessor", "sink"})
    produces = splitter_types("packed")

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        self.view = view
        self.mask = program_mask(view)
        self.code = code_bytes(view)
        steps = int(ctx.setting(STEPS, 5_000_000))
        done: set[int] = set()
        for m in sorted(view.of("idiom_match"), key=lambda r: r.id):
            if m.data["family"] not in FAMILIES or "source" not in m.data:
                continue
            routine = parse_hex(m.data["routine"][2:])
            src = parse_hex(m.data["source"])
            dst = parse_hex(m.data["dest"]) if "dest" in m.data else None
            for e in contexts(view, routine):
                start = self._pointer(e, src)
                if start is None or start in done or not self._data(start):
                    continue
                done.add(start)
                sets = {hx(src): start & 0xFF, hx(src + 1): start >> 8}
                to = self._pointer(e, dst) if dst is not None else None
                if dst is not None and to is not None:
                    sets |= {hx(dst): to & 0xFF, hx(dst + 1): to >> 8}
                rp = replay(view, [(routine, 1)], sets, steps)
                name = m.data.get("name") or "unknown"
                cites = [m.id, e.id]
                end = self._read_end(start, rp.reads) if rp.ok else None
                if end is None:
                    what = rp.detail or rp.exit if not rp.ok else "it read nothing at its source"
                    end = self._fallback(start)
                    yield self.piece(start, end, "packed", "depacker", "inferred", cites,
                                     packer=name)  # fmt: skip
                    yield self.split(start, end, "packed", hex_rows(end - start), "inferred",
                                     cites, packer=name)  # fmt: skip
                    yield self.unknown(
                        "packed_end",
                        hx(start),
                        f"the depacker at {hx(routine)} did not finish on the sandbox "
                        f"({what}, {rp.steps} steps): the end of the packed block at "
                        f"{hx(start)} is the next boundary, not what the depacker reads",
                        f"raise {STEPS}, or give the block's end with rc64 set",
                        "inferred",
                        cites,
                    )
                    continue
                auth = authority_of(view, cites)
                out = self._written(to, set(rp.writes))
                to_ = [hx(out[0]), hx(out[1])] if out else None
                yield self.piece(start, end, "packed", "depacker", auth, cites,
                                 packer=name, unpacks_to=to_)  # fmt: skip
                yield self.split(start, end, "packed", hex_rows(end - start), auth, cites,
                                 packer=name, unpacks_to=to_)  # fmt: skip

    def _pointer(self, e: Record, cell: int) -> int | None:
        st = e.data["state"]
        lo, why_lo = concretise(st.get(hx(cell)))
        hi, why_hi = concretise(st.get(hx(cell + 1)))
        if lo is None or hi is None or (why_lo, why_hi) != ("constant", "constant"):
            return None
        return hi << 8 | lo

    def _data(self, a: int) -> bool:
        return 0 <= a <= 0xFFFF and bool(self.mask[a]) and a not in self.code

    def _read_end(self, start: int, reads: dict[int, set[int]]) -> int | None:
        if start not in reads:
            return None
        end = start
        while self._data(end) and end in reads:
            end += 1
        return end

    def _written(self, to: int | None, writes: set[int]) -> tuple[int, int] | None:
        """The range written from the destination pointer on; without one, the longest run
        written outside the zero page and the stack."""
        if to is not None:
            if to not in writes:
                return None
            end = to
            while end in writes:
                end += 1
            return to, end
        best: tuple[int, int] | None = None
        addrs = sorted(a for a in writes if a >= 0x0200)
        i = 0
        while i < len(addrs):
            j = i
            while j + 1 < len(addrs) and addrs[j + 1] == addrs[j] + 1:
                j += 1
            if best is None or addrs[j] + 1 - addrs[i] > best[1] - best[0]:
                best = (addrs[i], addrs[j] + 1)
            i = j + 1
        return best

    def _fallback(self, start: int) -> int:
        """The next boundary after `start`: proven code, the end of the program's bytes, or
        the start of something a derived accessor, sink or copy bounds."""
        marks = {
            s
            for t in ("accessor", "sink", "copy")
            for r in self.view.of(t)
            if r.authority != "inferred"
            for s in (span(r)[0],)
            if s > start
        }
        end = start + 1
        while self._data(end) and end not in marks:
            end += 1
        return end

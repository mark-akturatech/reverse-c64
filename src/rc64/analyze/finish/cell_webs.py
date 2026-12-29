"""Lifetime webs of a cell at instruction level.

A web is a set of definitions and uses of one cell joined by reaching: a use joins every
definition that reaches it, so uses in different webs never see the same value and can carry
different names. Definitions are the single-address writes (stores and read-modify-writes, each
killing what was there); uses are the single-address reads (a read-modify-write is both).

The walk follows the intraprocedural edges (fallthrough, branch, jump) between blocks. What crosses
a routine boundary joins one shared web (`GLOBAL`):
- a use that reaches a routine entry (or a block with no known predecessor) without a definition
  (the routine reads the cell on entry);
- a call whose callee writes the cell (its value may reach the uses after it), or reads it on
  entry (the definitions reaching the call join), and a call outside the known routines for a
  cell below $0400 (ROM code may use it);
- a definition that reaches a routine exit or another routine's entry while some routine reads
  the cell on entry.

Writes that may hit the cell (indexed, copies, fills, wide stores) join the webs they reach but
kill nothing; indexed and indirect reads are uses. The single web of every use (`all`) as before
when a write lies outside any routine, or when both sides of an interrupt touch the cell (an
interrupt may carry a value between them at any instruction).

No names, purposes or meaning: those come from the AI stage.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from rc64.analyze.finish.routine_context import INTRA
from rc64.analyze.util import hx, parse_hex

GLOBAL = -1
NODE = -0x100  # (the web node of a block start `b` is `NODE - b`)
SINGLE_EXCLUDED = ("indexed", "copy", "fill")
ROM_SAFE = 0x0400  # calls into unknown code may touch zero page and the system area below this
EXITS = {"rts", "rti", "brk"}


class Flow:
    """The program's blocks as an instruction-level intraprocedural graph (built once per run)."""

    def __init__(
        self,
        blocks: dict[int, dict[str, Any]],
        ins: dict[int, dict[str, Any]],
        entries: set[int],
    ) -> None:
        self.blocks = blocks
        self.ins = ins
        self.entries = entries
        self.seq: dict[int, list[int]] = {
            b: [parse_hex(a) for a in bd["ins"]] for b, bd in blocks.items()
        }
        self.where: dict[int, tuple[int, int]] = {}
        for b, seq in self.seq.items():
            for i, a in enumerate(seq):
                self.where.setdefault(a, (b, i))
        self.succ: dict[int, list[int]] = {}
        self.exit: set[int] = set()  # blocks whose flow leaves the routine (return, indirect, none)
        self.preds: dict[int, list[int]] = {b: [] for b in blocks}
        for b, bd in blocks.items():
            out = [parse_hex(d) for d, kind in bd["succ"] if kind in INTRA]
            out = [d for d in out if d in blocks]
            self.succ[b] = out
            if len(out) < len(bd["succ"]) or not out:
                self.exit.add(b)
            for d in out:
                self.preds[d].append(b)


class WebInputs:
    """What the webs of one cell read beyond the flow: routine read and write sets and sides."""

    def __init__(
        self,
        rid: dict[int, str],
        reads_on_entry: set[str],
        writes: set[str],
        irq_side: bool,
    ) -> None:
        self.rid = rid
        self.reading = reads_on_entry
        self.writing = writes
        self.irq_side = irq_side


def _call(flow: Flow, site: int, cell: int, w: WebInputs) -> tuple[bool, bool]:
    """(may define, may use) the cell at a call instruction."""
    i = flow.ins.get(site)
    if i is None or i["mn"] != "jsr":
        return False, False
    callee = w.rid.get(i.get("op") or -1) if i["mode"] == "abs" else None
    if callee is None:
        return cell < ROM_SAFE, cell < ROM_SAFE
    return callee in w.writing, callee in w.reading


def webs(
    flow: Flow,
    cell: int,
    kills: set[int],
    may: set[int],
    uses: set[int],
    owners: dict[int, set[str]],
    w: WebInputs,
    derived: set[int] | frozenset[int] = frozenset(),
) -> list[dict[str, Any]] | None:
    """The webs of one cell (one web when it never leaves its routine), or None when the single
    web of every use applies. `kills` are the
    single-address writes, `may` the writes that may hit the cell (indexed, copies, fills: they
    join the web but kill nothing), `uses` every read that may see it (indexed and indirect
    reads included)."""
    defs = kills | may
    if w.irq_side or not (defs | uses) or any(s not in flow.where for s in defs | uses):
        return None
    parent: dict[int, int] = {}

    def find(x: int) -> int:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def join(a: int, b: int) -> None:
        parent[find(a)] = find(b)

    for s in defs | uses:
        find(s)
    back = _Back(flow, cell, kills, may, w, join)
    for u in uses | set(derived):
        back.reach(u)
    back.finish()
    ahead = _Ahead(flow, cell, kills, w)
    for d in defs:
        if ahead.escapes(d):
            join(d, GLOBAL)
    groups: dict[int, set[int]] = {}
    for s in defs | uses:
        groups.setdefault(find(s), set()).add(s)
    g = find(GLOBAL)
    real = [(r, s) for r, s in groups.items() if s & uses or r == g]
    if not real:  # (written, never read: one web of its stores)
        real = [(GLOBAL - 1, {x for ss in groups.values() for x in ss})]
    if len(real) == 1 and real[0][0] == g:
        return None
    # a store never read (and never escaping) belongs to no web: it joins the first web
    rest = {s for r, ss in groups.items() if not (ss & uses or r == g) for s in ss}
    real.sort(key=lambda rs: min(rs[1]))
    out = []
    for n, (r, sites) in enumerate(real):
        if n == 0:
            sites = sites | rest
        rts = sorted({x for s in sites for x in owners.get(s, ())})
        out.append({"sites": [hx(s) for s in sorted(sites)], "routines": rts,
                    "local": r != g and len(rts) == 1})  # fmt: skip
    return out


class _Back:
    """What reaches the uses of one cell, backwards, each block's whole scan made once however many
    uses lie after it: a block's start that a use reaches is a node of its own, joined to what
    reaches it (`finish`: only where some definition does, since two uses behind one start that
    nothing reaches share no value)."""

    def __init__(self, flow: Flow, cell: int, kills: set[int], may: set[int], w: WebInputs,
                 join: Callable[[int, int], None]) -> None:  # fmt: skip
        self.flow, self.cell, self.kills, self.may, self.w = flow, cell, kills, may, w
        self._join = join
        self.done: set[int] = set()
        self.reached: set[int] = set()  # nodes and uses some definition reaches
        self.behind: dict[int, list[int]] = {}  # node -> the nodes and uses it flows to

    def join(self, node: int, d: int) -> None:
        self._join(node, d)
        self.reached.add(node)

    @staticmethod
    def _start(b: int) -> int:
        return NODE - b

    def _scan(self, node: int, b: int, i: int) -> bool:
        """Join `node` with the definitions from instruction `i` of block `b` back to the one that
        kills; whether the block's start is reached."""
        seq = self.flow.seq[b]
        for k in range(i, -1, -1):
            a = seq[k]
            if a in self.kills:
                self.join(node, a)
                return False
            if a in self.may:
                self.join(node, a)
            if _call(self.flow, a, self.cell, self.w)[0]:
                self.join(node, GLOBAL)
        return True

    def reach(self, u: int) -> None:
        flow = self.flow
        b, i = flow.where[u]
        if not self._scan(u, b, i - 1):
            return
        self.behind.setdefault(self._start(b), []).append(u)
        work = [b]
        while work:
            b = work.pop()
            if b in self.done:
                continue
            self.done.add(b)
            node, preds = self._start(b), flow.preds[b]
            if b in flow.entries or not preds:
                self.join(node, GLOBAL)
                if b in flow.entries:
                    continue
            for p in preds:
                if self._scan(node, p, len(flow.seq[p]) - 1):
                    self.behind.setdefault(self._start(p), []).append(node)
                    work.append(p)

    def finish(self) -> None:
        work, seen = [n for n in self.behind if n in self.reached], set(self.reached)
        while work:
            n = work.pop()
            for x in self.behind.get(n, ()):
                self._join(x, n)
                if x not in seen:
                    seen.add(x)
                    work.append(x)


class _Ahead:
    """Whether a definition of one cell may reach code outside its routine that reads the cell:
    forwards, each block's whole scan made once."""

    def __init__(self, flow: Flow, cell: int, kills: set[int], w: WebInputs) -> None:
        self.flow, self.cell, self.kills, self.w = flow, cell, kills, w
        self.escape = bool(w.reading)
        self.out: dict[int, bool] = {}  # block entered with the value -> whether it escapes

    def _scan(self, b: int, i: int) -> bool | None:
        """Whether the value escapes from instruction `i` of `b` on (None: the block's
        successors decide)."""
        flow, seq = self.flow, self.flow.seq[b]
        for k in range(i, len(seq)):
            a = seq[k]
            if _call(flow, a, self.cell, self.w)[1]:
                return True
            if a in self.kills:
                return False
            ins = flow.ins.get(a)
            if self.escape and ins is not None and ins["mn"] in EXITS:
                return True
        if self.escape and (b in flow.exit or any(s in flow.entries for s in flow.succ[b])):
            return True
        return None

    def _next(self, b: int) -> list[int]:
        return [s for s in self.flow.succ[b] if s not in self.flow.entries]

    def escapes(self, d: int) -> bool:
        b, i = self.flow.where[d]
        got = self._scan(b, i + 1)
        if got is not None:
            return got
        ahead = self._next(b)
        self._settle(ahead)
        return any(self.out[s] for s in ahead)

    def _settle(self, starts: list[int]) -> None:
        """Decide every block reached from `starts` not decided yet."""
        new: list[int] = []
        back: dict[int, list[int]] = {}
        seen = set(self.out)
        work = list(starts)
        true: list[int] = []
        while work:
            b = work.pop()
            if b in seen:
                continue
            seen.add(b)
            new.append(b)
            got = self._scan(b, 0)
            if got:
                true.append(b)
            if got is not None:
                continue
            for s in self._next(b):
                back.setdefault(s, []).append(b)
                work.append(s)
        true += [s for s in back if self.out.get(s)]
        self.out.update(dict.fromkeys(new, False))
        while true:
            b = true.pop()
            self.out[b] = True
            true += [p for p in back.get(b, ()) if not self.out[p]]

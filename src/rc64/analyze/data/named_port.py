"""The banking a program asks for by name: which values the instructions that write `$00`/`$01`
leave on the way to each instruction.

The machine state is sound: one store of an unknown byte through a pointer nothing bounds may have
hit the port, and from there on the state says the port is not known. That is right and says nothing
of where I/O is. This walk answers the other question, "is there evidence that I/O is out here?": it
follows only the stores that name the port, over the program's blocks and calls, from the seed's
value. It is a guess by design, used only where the state cannot say, and what rests on it is
`inferred`.

A value whose low bits are partly known (`LDA $01 / AND #$FE`) changes those bits; one that says
nothing of them (a value pulled back, or read from a cell) is taken to restore the seed's banking.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from rc64.analyze.base import StoreView
from rc64.analyze.util import parse_hex
from rc64.cpu.domain_abstract import AV, as_tnum

SOURCE = {"sta": "a", "stx": "x", "sty": "y"}
STEP = {"inc": 1, "dec": -1}
Write = tuple[int, int, str, AV | None]  # (site, port cell, mnemonic, value stored)


def _after(pats: frozenset[int], w: Write, seed: int) -> frozenset[int]:
    """The banking bits after a store that names the port."""
    _site, cell, mn, v = w
    if cell == 0:  # the direction register: a line set to input reads 1
        known = v.members(8) if v is not None else None
        return pats if known is None else frozenset(p | ~q & 7 for p in pats for q in known)
    if mn in STEP:
        return frozenset((p + STEP[mn]) & 7 for p in pats)
    if v is None:
        return frozenset({seed})
    known = v.members(8)
    if known is not None:
        return frozenset(q & 7 for q in known)
    tv, tm = as_tnum(v)
    if tm & 7 == 7:
        return frozenset({seed})
    return frozenset(p & tm & 7 | tv & ~tm & 7 for p in pats)


class NamedPort:
    """The banking patterns (LORAM, HIRAM, CHAREN) the named stores allow at each instruction."""

    def __init__(self, view: StoreView, writes: list[Write], seed: int) -> None:
        self.seed = seed & 7
        self.writes: dict[int, Write] = {w[0]: w for w in writes}
        self.seq: dict[int, list[int]] = {}
        self.block_of: dict[int, int] = {}
        self.into: dict[int, frozenset[int]] = {}
        if not self.writes:
            return
        self._solve(view)

    def at(self, site: int) -> frozenset[int]:
        """The patterns before the instruction at `site`: the seed's where nothing named the
        port on the way to it."""
        b = self.block_of.get(site)
        pats = self.into.get(b) if b is not None else None
        if not pats:
            return frozenset({self.seed})
        for a in self.seq[b] if b is not None else ():
            if a == site:
                break
            if a in self.writes:
                pats = _after(pats, self.writes[a], self.seed)
        return pats

    def _out(self, b: int) -> frozenset[int]:
        pats = self.into[b]
        for a in self.seq[b]:
            if a in self.writes:
                pats = _after(pats, self.writes[a], self.seed)
        return pats

    def _solve(self, view: StoreView) -> None:
        succ: dict[int, list[int]] = {}
        calls: dict[int, list[int]] = {}
        preds: set[int] = set()
        for rec in view.of("block"):
            s = parse_hex(rec.data["start"])
            self.seq[s] = [parse_hex(a) for a in rec.data["ins"]]
            self.block_of.update(dict.fromkeys(self.seq[s], s))
            succ[s] = [parse_hex(x) for x, _k in rec.data.get("succ", [])]
            calls[s] = [parse_hex(x) for x in rec.data.get("calls", [])]
            preds.update(succ[s], calls[s])
        routines = {parse_hex(r.data["entry"]): r.data for r in view.of("routine")}
        changes = self._changes(routines)
        ends = self._ends(view, routines)
        # blocks to go through again when a routine's value on return grows
        waiting: dict[int, set[int]] = defaultdict(set)
        left: dict[int, frozenset[int]] = {}  # routine -> its patterns on return
        seed = frozenset({self.seed})
        todo = [
            b for b in succ
            if b not in preds or (routines.get(b) or {}).get("kind") in ("program", "handler")
        ]  # fmt: skip
        for b in todo:
            self.into[b] = seed

        def give(b: int, pats: frozenset[int]) -> None:
            was = self.into.get(b, frozenset())
            if b in succ and not pats <= was:
                self.into[b] = was | pats
                todo.append(b)

        while todo:
            b = todo.pop()
            out = self._out(b)
            after = out
            if calls[b]:
                after = frozenset()
                for t in calls[b]:
                    give(t, out)
                    if t in changes:
                        waiting[t].add(b)
                        after |= left.get(t, frozenset())
                    else:
                        after |= out
            for s in succ[b]:
                give(s, after)
            for r in ends.get(b, ()):
                if not out <= left.get(r, frozenset()):
                    left[r] = left.get(r, frozenset()) | out
                    todo += waiting[r]

    def _changes(self, routines: dict[int, dict[str, Any]]) -> set[int]:
        """The routines that write the port by name, themselves or through a call."""
        own = {self.block_of[a] for a in self.writes if a in self.block_of}
        got = {e for e, r in routines.items() if own & {parse_hex(b) for b in r["blocks"]}}
        uses: dict[int, set[int]] = defaultdict(set)
        for e, r in routines.items():
            for t in (*r["calls"], *r["tail_calls"]):
                uses[parse_hex(t)].add(e)
        todo = list(got)
        while todo:
            for e in uses[todo.pop()] - got:
                got.add(e)
                todo.append(e)
        return got

    def _ends(self, view: StoreView, routines: dict[int, dict[str, Any]]) -> dict[int, list[int]]:
        """Block -> the routines that return to their caller at its end (a tail call's routine
        returns for the routine that jumped to it)."""
        rts = {parse_hex(i.data["addr"]) for i in view.of("ins") if i.data["mn"] == "rts"}
        own = {
            e: {b for b in map(parse_hex, r["blocks"]) if self.seq.get(b, [0])[-1] in rts}
            for e, r in routines.items()
        }
        out: dict[int, list[int]] = defaultdict(list)
        for e in routines:
            seen, todo = {e}, [e]
            while todo:
                r = todo.pop()
                for t in map(parse_hex, routines[r]["tail_calls"]):
                    if t in routines and t not in seen:
                        seen.add(t)
                        todo.append(t)
            for b in {b for r in seen for b in own[r]}:
                out[b].append(e)
        return out


def writes_of(view: StoreView, oracle: dict[int, Any]) -> list[Write]:
    """The stores whose operand is the port itself, guessed code left out."""
    out: list[Write] = []
    for r in view.of("ins"):
        op = r.data.get("op")
        if op not in (0, 1) or r.data["mode"] not in ("zp", "abs") or r.authority == "inferred":
            continue
        mn, a = r.data["mn"], parse_hex(r.data["addr"])
        if mn in SOURCE:
            st = oracle.get(a)
            out.append((a, op, mn, getattr(st, SOURCE[mn]) if st is not None else None))
        elif mn in STEP:
            out.append((a, op, mn, None))
    return out

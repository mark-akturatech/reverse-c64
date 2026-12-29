"""Walked cells: the bound of a memory cell a counted loop steps once per pass.

A pointer's high byte that a loop steps with `INC` while a register counts the passes
(`LDX #4` ... `STA (ptr),Y` ... `INC ptr+1` / `DEX` / `BNE`) is not tied to the count by the
join at the loop head: it would grow a value per visit to unknown, and a store through the
pointer would reach every cell. Here the tie is put back. At the head of the loop the cell holds
its value on entry plus the step times 0 .. n-1, where n is how many values the counter can hold
there: the counter steps by one between any two steps of the cell, so each pass meets the head
with another counter value.

A pointer pair is walked as one 16-bit value where the low byte's step carries into the high
byte (`ADC #40 / STA lo / BCC + / INC hi`, or `LDA hi / ADC #0 / STA hi`): the pair holds its
value on entry plus the step times 0 .. n-1, and each byte what that leaves in it. Where the
count is known exactly at an exit of the loop, the cells hold their last value there (`left`).

`plan` finds the candidates from the routine's flow alone (the step, the loop, its counters).
`Walker` follows one run: it notes the cell's value on each entry to the loop, gives the bound
at the head, and watches every store, call and edge inside the loop. Anything else that can
write the cell or a counter, or an edge the flow did not show, spoils the walk: the run starts
again without it, so no state made under the bound is kept.
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import replace
from typing import Any

from rc64.analyze.state.refine import _bounded
from rc64.analyze.state.walk_plan import Loc, Walk, Wide, plan
from rc64.cpu import domain_abstract as d
from rc64.cpu.decode import Instruction
from rc64.cpu.domain_abstract import AV
from rc64.cpu.spans import holds
from rc64.cpu.state import AState, Env
from rc64.cpu.weak import BOUNDED_WRITE


class Spoiled(Exception):
    """Something the plan did not show can write a walked cell or its counter."""

    def __init__(self, key: tuple[int, int]) -> None:
        super().__init__(key)
        self.key = key


def _value(st: AState, loc: Loc, env: Env) -> AV:
    return getattr(st, loc) if isinstance(loc, str) else st.cell(loc, env)


Bound = tuple[tuple[int, int], int, AV]  # (the walk, a cell, what it holds at the head)
MAX_PAIRS = 2048  # the 16-bit values of one walked pair taken one by one


def _meet(v: AV, held: AV) -> AV:
    """A walked cell's value after the loop, `v`, against what the state holds there: the
    values in both. A state of a run still growing may not hold the cell's value yet (an exit
    taken before the bound at the head was full); `v` is what the cell holds there whatever
    the run's states say, so it stands where the two have nothing in common."""
    if d.leq(v, held):
        return v
    mine, theirs = v.members(256), held.members(256)
    if mine is None or theirs is None or not (both := set(mine) & set(theirs)):
        return v
    return d.of(both)


def _passes(c: Wide, start: Mapping[Loc, AV]) -> int | None:
    """At most how many passes the 16-bit counter `c` allows from its entry values: down to
    zero, the largest; up to zero, $10000 less the smallest. None where it may start at zero
    (65,536 passes)."""
    lo, hi = start[c.lo].members(256), start[c.hi].members(256)
    if lo is None or hi is None or 0 in lo and 0 in hi:
        return None
    if c.by < 0:
        return max(hi) << 8 | max(lo)
    return 0x10000 - (min(hi) << 8 | min(lo))


class Walker:
    """One run's walks (see the module text)."""

    def __init__(
        self,
        walks: Sequence[Walk],
        succ: Mapping[int, Sequence[int]],
        env: Env,
        ins_at: Callable[[int], Instruction],
    ) -> None:
        self.env, self.succ, self.ins_at = env, succ, ins_at
        self.heads: dict[int, list[Walk]] = {}
        self.inside: dict[int, list[Walk]] = {}
        for w in walks:
            self.heads.setdefault(w.head, []).append(w)
            for a in w.body:
                self.inside.setdefault(a, []).append(w)
        # (head, site) -> each cell and counter on entry to the loop
        self.entry: dict[tuple[int, int], dict[Loc, AV]] = {}
        self.used: set[tuple[int, int]] = set()  # the walks a bound was given for
        self.off: set[tuple[int, int]] = set()  # spoiled before any bound was given
        self._sorted: dict[frozenset[int], list[int]] = {}
        # the walks with a bound at the last visit of their head, and their pairs' values
        self.live: dict[tuple[int, int], dict[tuple[int, int], frozenset[int]]] = {}
        self._memo: dict[tuple[Any, ...], tuple[list[tuple[int, AV]], dict[Any, Any]]] = {}

    def _spoil(self, key: tuple[int, int]) -> None:
        """The walk `key` does not hold. No state was made under it yet: it gives no bound
        from here on. Else the run starts again without it."""
        if key in self.used:
            raise Spoiled(key)
        self.off.add(key)

    def edge(self, src: int | None, to: int, st: AState) -> None:
        """A state handed from `src` (None: from outside the routine's run) to `to`."""
        env = self.env
        for w in self.inside.get(to, ()):
            key = (w.head, w.site)
            if src is None or src not in w.body:
                if to != w.head:
                    self._spoil(key)  # into the middle of the loop
                was = self.entry.get(key)
                locs: tuple[Loc, ...] = (*w.cells(), *w.counter_locs())
                now = {loc: _value(st, loc, env) for loc in locs}
                self.entry[key] = (
                    now if was is None else {loc: d.join(was[loc], v) for loc, v in now.items()}
                )
            elif to not in self.succ.get(src, ()):
                self._spoil(key)  # an edge the flow does not show

    def _steady(self, st: AState, old: AState | None) -> Callable[[Loc], bool]:
        """Whether a cell holds what the state says: one interrupt code writes does only
        while none can come."""
        i = st.flags["i"]
        masked = i.is_const and i.const == 1 and (old is None or old.flags["i"] == i)
        env = self.env

        def steady(c: Loc) -> bool:
            vol = None if isinstance(c, str) else env.volatile(c)
            return vol is None or (masked and vol[0] != "nmi")

        return steady

    def bound(
        self, head: int, st: AState, old: AState | None, ends: tuple[int, ...]
    ) -> list[Bound]:
        """The walked cells of the loop at `head` with their bounds, for the state that is
        about to be joined into `old` there."""
        out: list[Bound] = []
        env = self.env
        steady = self._steady(st, old)
        for w in self.heads[head]:
            key = (w.head, w.site)
            self.live.pop(key, None)
            start = self.entry.get(key)
            if start is None or key in self.off or not all(map(steady, w.cells())):
                continue
            n: int | None = None
            for loc, _site, _by, _outs in w.counters:
                if not steady(loc):
                    continue
                now = _value(st, loc, env)
                if old is not None:
                    was = _value(old, loc, env)
                    if was is not now:
                        j = d.join(was, now)
                        now = _bounded(was, now, j, ends) if isinstance(loc, str) else j
                m = now.members(256)
                if m is not None and len(m) < 256 and (n is None or len(m) < n):
                    n = len(m)
            for c in w.wide:
                most = _passes(c, start) if steady(c.lo) and steady(c.hi) else None
                if most is not None and (n is None or most < n):
                    n = most
            got = self._values(w, start, range(n)) if n is not None else None
            if got is not None:
                out += [(key, c, v) for c, v in got[0]]
                self.live[key] = got[1]
        return out

    def _values(
        self, w: Walk, start: dict[Loc, AV], passes: range
    ) -> tuple[list[tuple[int, AV]], dict[tuple[int, int], frozenset[int]]] | None:
        """What the walk's cells hold after each count of `passes` steps, from `start`: per
        cell, and per pointer pair (low cell, high cell) as 16-bit values. None when a start
        is not known or there are too many values."""
        memo = (w.head, w.site, passes, *(start[c] for c in w.cells()))
        if memo in self._memo:
            return self._memo[memo]
        first = start[w.cell].members(256)
        tops = [start[h[0]].members(256) for h in w.highs]
        firsts = [start[c[0]].members(256) for c in w.copies]
        if first is None or None in tops or (tops and len(first) * len(passes) > MAX_PAIRS):
            return None
        if not tops and len(passes) > 256:
            # (a byte alone: its values come round every 256 passes)
            passes = range(passes.start, passes.start + 256)
        sums = [v + w.step * i for v in first for i in passes]  # (not cut to a byte: the carry)
        low = {x & 0xFF for x in sums}
        cells: list[tuple[int, AV]] = [(w.cell, d.of(low))]
        pairs: dict[tuple[int, int], frozenset[int]] = {}
        for (h, _s, _by), top in zip(w.highs, tops, strict=True):
            assert top is not None
            if len(top) * len(sums) > MAX_PAIRS:
                return None
            cells.append((h, d.of({(t + (x >> 8)) & 0xFF for t in top for x in sums})))
            # the pairs this cell is the high byte of: with the stepped cell, and with a copy
            # (which holds its own start until the first step, then the stepped value)
            lows = [(w.cell, sums)]
            lows += [
                (c, [*f, *(v + w.step * i for v in first for i in passes if i)])
                for (c, _site), f in zip(w.copies, firsts, strict=True)
                if f is not None and 0 in passes
            ]
            for c, xs in lows:
                if h == (c + 1) & (0xFF if c < 0x100 else 0xFFFF):
                    pairs[c, h] = frozenset(
                        ((t + (x >> 8)) & 0xFF) << 8 | x & 0xFF for t in top for x in xs
                    )
        for (c, _site), f in zip(w.copies, firsts, strict=True):
            # (on entry its own value; after a step, the stepped cell's)
            if 0 not in passes or f is not None:
                cells.append((c, d.of(low | set(f or ()) if 0 in passes else low)))
        self._memo[memo] = cells, pairs
        return cells, pairs

    def put(self, st: AState, cells: list[Bound]) -> AState:
        """`st` with `cells` holding their bounds (a copy when one changes: from then on a
        state stands that the walk made)."""
        out = st
        for key, c, v in cells:
            if out.mem.get(c) != v:
                if out is st:
                    out = st.copy()
                out.mem[c] = v
                self.used.add(key)
        return out

    def left(self, a: int, to: int, st: AState) -> AState:
        """`st`, handed from `a` to `to`: where that leaves a walked loop and a counter says
        exactly how many passes ran, each walked cell holds its value after that many."""
        env = self.env
        cells: list[Bound] = []
        for w in self.inside.get(a, ()):
            key = (w.head, w.site)
            if to in w.body or key not in self.live or key in self.off:
                continue
            start = self.entry[key]
            steady = self._steady(st, None)
            if not all(map(steady, w.cells())):
                continue
            for m in self._counts(w, a, to, st, start, steady):
                got = self._values(w, start, range(m, m + 1))
                if got is not None:
                    cells += [(key, c, _meet(v, st.cell(c, env))) for c, v in got[0]]
                    break
        return self.put(st, cells) if cells else st

    def _counts(
        self,
        w: Walk,
        a: int,
        to: int,
        st: AState,
        start: dict[Loc, AV],
        steady: Callable[[Loc], bool],
    ) -> Iterator[int]:
        """How many passes ran, by each counter that knows it exactly on the edge `a` to `to`
        out of the loop: an 8-bit one by its entry and exit values, a 16-bit one on its zero
        arm by its entry value."""
        for loc, _site, by, outs in w.counters:
            c0, c1 = start[loc].const, _value(st, loc, self.env).const
            if a in outs and c0 is not None and c1 is not None and steady(loc):
                yield ((c1 - c0) * by) & 0xFF
        for c in w.wide:
            lo, hi = start[c.lo].const, start[c.hi].const
            if a != c.test or to != c.out or lo is None or hi is None:
                continue
            if steady(c.lo) and steady(c.hi) and (m := (-(hi << 8 | lo) * c.by) & 0xFFFF):
                yield m

    def pairs(self) -> dict[int, dict[tuple[int, int], frozenset[int]]]:
        """Per instruction of a walked loop that the step cannot come before in a pass: the
        16-bit values its walked pointer pairs hold there (low cell, high cell)."""
        out: dict[int, dict[tuple[int, int], frozenset[int]]] = {}
        for ws in self.heads.values():
            for w in ws:
                got = self.live.get((w.head, w.site))
                if got and (w.head, w.site) in self.used:
                    for a in w.body - w.late:
                        out.setdefault(a, {}).update(got)
        return out

    def _hit(self, site: int, addr: AV, cell: int, pre: AState, post: AState | None) -> bool:
        """A store to `addr` can land on `cell` (as `AMachine.write` takes the address)."""
        m = addr.members(16)
        if m is None and (ins := self.ins_at(site)).mode == "izy":
            # through a pointer pair a walk bounds here: the pair's values plus Y, which the
            # address (each byte's values, then a sum by bits) no longer tells apart
            ptr = (int(ins.operand or 0), (int(ins.operand or 0) + 1) & 0xFF)
            for w in self.inside.get(site, ()):
                vals = self.live.get((w.head, w.site), {}).get(ptr)
                if vals is not None and site not in w.late:
                    y0, y1 = pre.y.bounds()
                    up = self._sorted.get(vals)
                    if up is None:
                        up = self._sorted[vals] = sorted(vals)
                    for c in (cell, cell + 0x10000):  # (some value in c - y1 .. c - y0)
                        i = bisect_left(up, c - y1)
                        if i < len(up) and up[i] <= c - y0:
                            return True
                    return False
        if m is None and addr.kind not in ("set", "tnum"):
            lo, hi = 0, 0xFFFF
        else:
            lo, hi = addr.bounds()
        if m is None and hi - lo >= BOUNDED_WRITE:
            r = self.env.reach(site, addr)
            return r is not None and holds(r, cell)
        if m is not None and cell in m or m is None and lo <= cell <= hi and addr.contains(cell):
            return True
        # (too many bounded stores to keep: the state gave up every cell it does not track)
        return bool(pre.weak) and post is not None and not post.weak and cell not in post.mem

    def stored(self, a: int, pre: AState, writes: list[tuple[AV, AV]], post: AState | None) -> None:
        """The instruction at `a`, inside a walked loop, stored `writes` from the state `pre`."""
        env = self.env

        def binary(st: AState) -> bool:
            v = st.flags["d"]
            v = v if v.is_const else env.decimal()
            return v.is_const and v.const == 0

        for w in self.inside[a]:
            # (cell, its own store, what that store may add: None, any value)
            watched: list[tuple[int, int, tuple[int, ...] | None]] = [(w.cell, w.site, (w.step,))]
            watched += w.highs
            watched += [(c, site, None) for c, site in w.copies]
            watched += [(loc, c[1], (c[2],)) for c in w.counters if isinstance(loc := c[0], int)]
            for c in w.wide:
                watched += [(c.lo, c.sites[0], (c.by,)), (c.hi, c.sites[1], (c.by,))]
            for addr, v in writes:
                for cell, site, steps in watched:
                    if a != site:
                        if self._hit(a, addr, cell, pre, post):
                            self._spoil((w.head, w.site))
                        continue
                    was = pre.cell(cell, env).members(256)
                    if addr.const != cell:
                        self._spoil((w.head, w.site))
                    elif was is not None and steps is not None:
                        # the old value plus the step, as closely as the domain holds that
                        # many values (a sum of more than a few is known by its bits only)
                        want = d.of({(x + s) & 0xFF for x in was for s in steps})
                        if not d.leq(v, want) or (
                            (len(steps) > 1 or (w.adds and site == w.site)) and not binary(pre)
                        ):
                            self._spoil((w.head, w.site))

    def called(self, a: int, pre: AState, post: AState | None, summaries: list[Any]) -> None:
        """The call at `a`, inside a walked loop, took `pre` to `post` (None: no return)."""
        if post is None:
            return
        env = self.env
        for w in self.inside[a]:
            for loc in (*w.cells(), *w.counter_locs()):
                if _value(post, loc, env) != _value(pre, loc, env):
                    self._spoil((w.head, w.site))
                if isinstance(loc, str):
                    continue
                for s in summaries:
                    if s is not None and (
                        s.havoc or loc in s.cells or any(aa.contains(loc) for aa, _v in s.weak)
                    ):
                        self._spoil((w.head, w.site))


class Walks:
    """Mixin for `StatePropagation`: a routine's walks, and the walker of one run."""

    flow: dict[int, list[int]]
    setter: dict[int, int]
    _walk_plans: dict[int, tuple[Walk, ...]]
    _tr: dict[tuple[Any, ...], Any] | None
    _order: Callable[[int], tuple[int, ...]]
    ins_at: Callable[[int], Instruction]

    def _walk_plan(self, e: int) -> tuple[Walk, ...]:
        """Routine `e`'s walks (`plan`), from its flow alone."""
        got = self._walk_plans.get(e)
        if got is None:
            got = self._walk_plans[e] = plan(self._order(e), self.flow, self.ins_at, self.setter)
        if self._tr is not None:
            self._tr[("walks", e)] = got
        return got

    def _walker(
        self, e: int, env: Env, dead: set[tuple[int, int]], guessed: Sequence[int]
    ) -> Walker | None:
        """The walker of a run of `e`, or None when it has no walk to follow: not the spoiled
        ones (`dead`), nor a step whose own bytes the program patches, or a loop a guess
        jumps into."""
        walks = self._walk_plan(e)
        if not walks:
            return None

        def fixed(site: int, before: int = 0) -> bool:
            """No byte of the instruction at `site` is patched, nor of the `before` ahead of
            it in its block (the `LDA`, `CLC` and `ADC` of a step by `STA`)."""
            at: int | None = site
            for _ in range(before + 1):
                if at is None:
                    break
                if any(env.patched(at + i) for i in range(self.ins_at(at).length)):
                    return False
                at = self.setter.get(at)
            return True

        live: list[Walk] = []
        for w in walks:
            if (w.head, w.site) in dead or not fixed(w.site, 3 if w.adds else 0):
                continue
            if any(t in w.body for t in guessed):
                continue
            counters = tuple(c for c in w.counters if fixed(c[1]))
            wide = tuple(c for c in w.wide if all(fixed(s) for s in c.form))
            sites = (*(h[1] for h in w.highs), *(c[1] for c in w.copies))
            if (counters or wide) and all(fixed(s, 2) for s in sites):
                live.append(replace(w, counters=counters, wide=wide))
        return Walker(live, self.flow, env, self.ins_at) if live else None

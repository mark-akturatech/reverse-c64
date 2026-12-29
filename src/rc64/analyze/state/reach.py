"""What the program's stores reach: the cells a walked instruction can write (for image
defaults and patched bytes), the values stored to patched cells, and the cells a store whose
address no run lists can land on. A mixin of `StatePropagation`."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from rc64.analyze.base import StoreView
from rc64.analyze.state.havoc import full, pointer_cells, reach_text, why_every
from rc64.analyze.state.helpers import writes_of
from rc64.analyze.state.summaries import RunOut
from rc64.analyze.util import hx
from rc64.cpu import domain_abstract as d
from rc64.cpu.domain_abstract import AV
from rc64.cpu.spans import EVERY, Reach, holds, spans, unbounded
from rc64.cpu.state import AMachine, AState
from rc64.store.records import Record

REACH_MODES = ("izy", "izx", "abs", "abx", "aby")  # the stores a reach is worked out for
MAX_POINTERS = 256  # candidate pointers of one store taken one by one
Pairs = dict[tuple[int, int], frozenset[int]]  # a run's walked pointer pairs (`Walker.pairs`)


class StoreReach:
    """Mixin for `StatePropagation` (uses its `view`, `env`, `senv`, `ins_addrs`, `_ins`)."""

    view: StoreView
    env: Any
    senv: Any
    img: Any
    ins_addrs: dict[int, Any]
    inferred_ins: set[int]
    rec: Callable[..., Record]  # (`Pass.rec`)
    patched_by_store: frozenset[int]
    relocated: dict[int, int]
    reach_kept: dict[int, dict[int, Any]]
    # per store whose routine ran once per calling context: (context, the reach it gives)
    reach_sources: dict[int, list[tuple[tuple[int, ...], Reach]]]
    _why_in: tuple[Any, Any, dict[int, Reach], dict[int, RunOut]]  # (`_reach_records`)

    def _ins(self, a: int) -> Any:
        raise NotImplementedError

    @staticmethod
    def _stored(outs: dict[int, RunOut], patched: set[int]) -> dict[int, AV]:
        acc: dict[int, AV] = {}
        for out in outs.values():
            for lst in out.stores.values():
                for addr, v, _post in lst:
                    m = addr.members(16)  # (a wider store is a sweep: it spares code)
                    if m is None:
                        continue
                    vv = d.top() if v.kind == "sym" else v
                    for c in m:
                        if c in patched:
                            acc[c] = vv if c not in acc else d.join(acc[c], vv)
        return acc

    def _narrow(self, outs: dict[int, RunOut]) -> bool:
        """Draw the cells indexed stores reach from this sweep's states; True when they changed."""
        at: dict[int, AState] = {}  # (the index registers only: nothing else is read)
        for out in outs.values():
            for a in self.view.artifacts["ever_indexed"].keys() & out.pre.keys():
                st, was = out.pre[a], at.get(a)
                x, y = (st.x, st.y) if was is None else (d.join(was.x, st.x), d.join(was.y, st.y))
                at[a] = AState(x=x, y=y)
        written = self._static_writes(at)
        if written == self.env.written:
            return False
        patched = set(self.patched_by_store) | (self.env.code & written)
        for env in (self.env, self.senv):
            env.written, env._patched = written, patched
            env.stored = {c: v for c, v in env.stored.items() if c in patched}
        return True

    def _static_writes(self, prev: dict[int, AState]) -> set[int]:
        """Cells a walked instruction can store to, from its operand (for image defaults).

        Over every instruction walked in this run, not only this round's walk: pruning a writer
        must never turn the cell it writes into an image constant (that feeds back into more
        pruning and settles on a wrong, smaller program).

        An indexed store reaches the cells its index can be: every offset until the instruction
        has a state, then what the round before proved of the index (`writes_of`). Each round's
        states are sound under the cells of the round before, so the cells drawn from them are
        too; an instruction the walk dropped keeps the cells it had."""
        out: set[int] = self.view.artifacts.setdefault("ever_written", set())
        seen: set[int] = self.view.artifacts.setdefault("ever_walked", set())
        indexed: dict[int, set[int]] = self.view.artifacts.setdefault("ever_indexed", {})
        for a in self.ins_addrs:
            if a in seen and a not in indexed:
                continue
            seen.add(a)
            ins = self._ins(a)
            acc = ins.info.access
            if acc not in ("write", "modify") or ins.operand is None:
                continue
            if ins.mode in ("abs", "zp"):
                out.add(ins.operand)
            elif ins.mode in ("abx", "aby", "zpx", "zpy") and (a in prev or a not in indexed):
                indexed[a] = writes_of(ins, prev.get(a))
        out = out.union(*indexed.values())
        cart = self.img.cart
        if cart is not None:
            # writes to a cartridge window land in the RAM beneath: reads still see the ROM
            for c in cart["chips"]:
                out -= set(range(c["addr"], c["addr"] + c["size"]))
        return out

    # ---- where a store whose address no run lists can land ----------------------

    def _reaches(self, outs: dict[int, RunOut]) -> dict[int, Reach]:
        """Per store a run could not list and could not bound (`AMachine.write` havocs): the
        cells it can reach. Each pointer byte is what the state at the store says of it; where
        that is nothing, every value the program stores to the byte joined with what it starts
        as. A pointer byte such a store can itself reach is unknown, so the answer is found
        from below: no store reaches anything until the pointers' values say what."""
        wide: dict[int, list[tuple[AState | None, Pairs]]] = {}
        ctxs: dict[int, list[tuple[tuple[int, ...], AState, Pairs]]] = {}
        for out in outs.values():
            for site, lst in out.stores.items():
                if not any(unbounded(addr) for addr, _v, _post in lst):
                    continue
                per = out.ctx_reach.get(site)
                if per is None:
                    wide.setdefault(site, []).append((out.pre.get(site), out.pairs.get(site, {})))
                    continue
                # one answer per calling context that meets the store, not the join's
                met = [(key, st, pairs) for key, st, pairs in per if st is not None]
                wide.setdefault(site, []).extend((st, pairs) for _key, st, pairs in met)
                ctxs.setdefault(site, []).extend(met)
        self.reach_sources = {}
        if not wide:
            return {}
        listed: dict[int, AV] = {}  # cell -> every value a store that lists it puts there
        swept: dict[AV, AV] = {}  # bounded stores: address set -> value
        drawn: list[bool] = []  # (the stored values are drawn when first asked for)

        def draw() -> None:
            drawn.append(True)
            for out in outs.values():
                for lst in out.stores.values():
                    for addr, v, _post in lst:
                        m = addr.members(16)
                        vv = d.top() if v.kind == "sym" else v
                        if m is None:
                            if not unbounded(addr):
                                swept[addr] = vv if addr not in swept else d.join(swept[addr], vv)
                            continue
                        for c in m:
                            listed[c] = vv if c not in listed else d.join(listed[c], vv)

        got: dict[int, Reach] = {}
        for _ in range(8):
            asked: dict[int, AV] = {}

            def universe(c: int, got: dict[int, Reach] = got, asked: dict[int, AV] = asked) -> AV:
                v = asked.get(c)
                if v is not None:
                    return v
                if not drawn:
                    draw()
                init = self.env.initial(c)
                if init is None or 0x100 <= c < 0x200 or any(holds(r, c) for r in got.values()):
                    v = d.top()
                else:
                    v = d.join(init, listed[c]) if c in listed else init
                    for aa, sv in swept.items():
                        if aa.contains(c):
                            v = d.join(v, sv)
                asked[c] = v
                return v

            new = {s: self._store_reach(s, sts, universe) for s, sts in sorted(wide.items())}
            if new == got or not asked:  # (no stored value asked for: nothing depends on `got`)
                self._why_in = (wide, universe, new, outs)
                self.reach_sources = {
                    s: [
                        (key, self._store_reach(s, [(st, pairs)], universe))
                        for key, st, pairs in per
                    ]
                    for s, per in ctxs.items()
                }
                return new
            got = new
        self._why_in = (wide, None, got, outs)
        return dict.fromkeys(wide, EVERY)

    # ---- the `store_reach` records -------------------------------------------

    def _reach_records(self, routine_of: dict[int, list[int]]) -> Iterable[Record]:
        """One `store_reach` per store whose address no run lists: its routines, pointer cells,
        reach, the reach per calling context and, where it is every cell, why."""
        got = getattr(self, "_why_in", None)
        if got is None:
            return
        wide, universe, reaches, outs = got
        found: dict[int, list[int]] = {}

        def writers(c: int) -> list[int]:
            if c not in found:  # (a store that leaves the byte unknown: its value says nothing)
                found[c] = sorted(
                    {
                        site
                        for out in outs.values()
                        for site, lst in out.stores.items()
                        for addr, v, _p in lst
                        if addr.contains(c) and addr.members(16) is not None and full(v)
                    }
                )
            return found[c]

        for site in sorted(self.env.reaches):
            ins = self._ins(site)
            r = EVERY if self.env.reach_all else self.env.reaches[site]
            states = [st for st, _p in wide.get(site, [])]
            data: dict[str, Any] = {
                "site": hx(site),
                "routines": [f"r:{hx(e)}" for e in routine_of.get(site, [])],
                "mode": ins.mode,
                "pointer": [hx(c) for c in pointer_cells(ins, states[0] if states else None)]
                if ins.operand is not None
                else [],
                "reach": reach_text(r),
                "contexts": [
                    {"context": [hx(a) for a in key], "reach": reach_text(cr)}
                    for key, cr in self.reach_sources.get(site, [])
                ],
            }
            if r == EVERY:
                data.update(
                    {"reason": "unsettled"}
                    if universe is None
                    else why_every(ins, states, self.env, universe, reaches, writers)
                )
            auth = "inferred" if site in self.inferred_ins else "derived"
            rid = f"store_reach:{hx(site)}"
            yield self.rec("store_reach", rid, auth, data, [f"ins:{hx(site)}"])

    def _store_reach(
        self, site: int, states: list[tuple[AState | None, Pairs]], universe: Callable[[int], AV]
    ) -> Reach:
        """The reach of one store: per candidate pointer, the base plus the index's range."""
        ins = self._ins(site)
        mode, op = ins.mode, ins.operand
        if op is None or mode not in REACH_MODES:
            return EVERY
        # what a state gave when every pointer byte was one it tracks: the same state (a kept
        # run's) gives it again
        kept: dict[int, tuple[AState, list[tuple[int, int]] | None]]
        kept = self.reach_kept.setdefault(site, {})
        out: list[tuple[int, int]] = []
        for st, pairs in states:
            if st is None:
                return EVERY
            was = kept.get(id(st))
            if was is not None and was[0] is st:
                got = was[1]
            else:
                got, own = self._state_reach(site, mode, op, st, universe, pairs)
                if own:
                    kept[id(st)] = (st, got)
            if got is None:
                return EVERY
            out += got
        return spans(out)

    def _state_reach(
        self,
        site: int,
        mode: str,
        op: int,
        st: AState,
        universe: Callable[[int], AV],
        pairs: Pairs,
    ) -> tuple[list[tuple[int, int]] | None, bool]:
        """The address ranges one state gives the store at `site` (None: every cell), and
        whether the state alone said so (every pointer byte a cell it tracks). A pointer the
        run walked as a pair (`pairs`: its 16-bit values here) is those values, not every
        low byte with every high byte."""
        m = AMachine(st, self.env)
        own = True

        def byte(c: int) -> frozenset[int] | range:
            nonlocal own
            own = own and c in st.mem
            v = m.read(d.const(c, 16))
            if v.kind not in ("set", "tnum"):
                own = False
                v = universe(c)
            return v.members(256) or range(256)

        index = d.const(0)
        if mode == "izx":
            xs = st.x.members(256)
            if xs is None:
                return None, True
            ptrs = [((op + i) & 0xFF, (op + i + 1) & 0xFF) for i in sorted(xs)]
        elif mode == "izy":
            ptrs, index = [(op, (op + 1) & 0xFF)], st.y
        else:
            ptrs = [((site + 1) & 0xFFFF, (site + 2) & 0xFFFF)]
            index = d.const(0) if mode == "abs" else st.x if mode == "abx" else st.y
        first, last = index.bounds()
        out: list[tuple[int, int]] = []
        for lo, hi in ptrs:
            if mode[0] == "a" and site in self.relocated and not self.patched_by_store & {lo, hi}:
                # (an instruction that runs as a copy: the walker read its operand from where
                # it is stored, and no store but the copy's reaches it)
                out.append((op + first, op + last))
                continue
            walked = pairs.get((lo, hi)) if mode[0] == "i" else None
            if walked is not None:
                out += [(p + first, p + last) for p in walked]
                continue
            los, his = byte(lo), byte(hi)
            if len(los) * len(his) <= MAX_POINTERS:
                out += [((h << 8 | b) + first, (h << 8 | b) + last) for h in his for b in los]
            elif len(los) == 256 and len(his) == 256:
                return None, own
            else:  # too many to take one by one: per high byte, the low byte's range
                out += [((h << 8 | min(los)) + first, (h << 8 | max(los)) + last) for h in his]
        return out, own

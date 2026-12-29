"""One sweep of `state_propagation`: summaries callees first, then entry states callers first.

The serial loop is the reference. With `jobs > 1` the same per-SCC work runs in a fork pool,
scheduled by a static dependency graph (which SCC's results another reads) and merged strictly
in the serial order. Exactness does not rest on that graph: every SCC's inputs (the callee
summaries it read; the call-site contexts, reached sites and jump states it started from) are
compared at merge time with the parent's state, which is exactly the serial state at that point,
and an SCC whose inputs differ is recomputed in the parent. So the records are those of the
serial loop whatever the schedule (any schedule).

Incremental: each SCC's summaries and each routine's entry run are kept with the trace of every
question their computation asked (instructions, call and jump targets, routine lookups, callee
summaries, jump-site states, the port universe, every memory default the environment gave) and
the inputs they started from. The next sweep (this round's or a later round's) keeps them when
the inputs are equal and every question gets the same answer again, which is exactly when a
recomputation would produce the same results (`unit_memo`: also per member inside an SCC).
"""

from __future__ import annotations

import heapq
import multiprocessing
from collections import Counter
from collections.abc import Callable
from typing import Any

from rc64.analyze.cache import ARTIFACT as MEMO
from rc64.analyze.state.contexts import MAX_CONTEXTS, crossed_pairs, mem_differs, value_caps
from rc64.analyze.state.helpers import exit_kinds
from rc64.analyze.state.inflow import entry_state
from rc64.analyze.state.summaries import RunOut, Summary
from rc64.analyze.state.unit_memo import UnitMemo
from rc64.cpu import domain_abstract as d
from rc64.cpu.spans import EVERY, unbounded
from rc64.cpu.state import FLAGS, AState

SCC_ITERATIONS = 20
MEMO_DEPTH = 32  # computations kept per SCC or routine (a cold run makes one per changed round)
# an SCC with fewer member instructions than this runs in the parent (pickling costs more)
PARALLEL_MIN_INS = 40

Ctxs = dict[int, dict[tuple[int, ...], AState]]

_PASS: Any = None  # the pass object a forked worker inherits


Trace = dict[tuple[Any, ...], Any]  # a computation's questions and the answers it got


def _summaries_task(comp: list[int], given: dict[int, Summary]) -> Any:
    return _PASS._summaries_worker(comp, given)


def _entries_task(comp: list[int], given: Any) -> Any:
    return _PASS._entries_worker(comp, given)


class Sweep(UnitMemo):
    """Mixin for `StatePropagation` (its attributes are set up in `run`)."""

    jobs: int
    visits: int
    sweep_stats: Counter[str]
    summaries: dict[int, Summary]
    reached_sites: dict[int, set[int]]
    jump_states: dict[int, AState]
    ctx_widened: set[int]
    value_caps: dict[int, dict[str, list[int]]]
    members: dict[int, set[int]]
    routines: dict[int, Any]
    jump_in: dict[int, set[int]]
    fall_in: dict[int, set[int]]
    branch_targets: dict[int, set[int | None]]
    jump_srcs: set[int]
    foreign_in: dict[int, list[tuple[int, int]]]
    jump_targets: dict[int, set[int]]
    call_sites: dict[int, set[int]]
    prev_oracle: dict[int, AState]
    irq_entry: dict[int, AState]
    irq_lost: dict[str, tuple[str, ...]]
    resume: dict[int, int]
    seed_flags: dict[str, int]
    seed_cells: dict[int, int]
    k: int
    env: Any
    senv: Any
    view: Any
    setter: dict[int, int]
    _tr: dict[tuple[Any, ...], Any] | None
    _memo: dict[str, Any]
    port_key: Callable[[], Any]
    jump_state: Callable[[int], AState | None]
    _stack_min: Callable[[int], int]
    _summarise: Callable[[int], Summary]
    _run: Callable[..., RunOut]
    _ins: Callable[[int], Any]
    _call_targets: Callable[[int], list[int]]
    _self_recursive: Callable[[int], bool]
    _unknown_state: Callable[[], AState]
    _order: Callable[[int], tuple[int, ...]]
    _ends: Callable[[int], tuple[int, ...]]
    _after_last: Callable[[int, int, AState], AState | None]

    def _sweep(
        self, sccs: list[list[int]], routines: dict[int, Any], cpu: dict[str, Any]
    ) -> tuple[dict[int, RunOut], dict[int, AState], Ctxs]:
        # counts for tests and profiling: SCCs merged from a worker, recomputed after one, kept
        self.sweep_stats = self.__dict__.get("sweep_stats") or Counter()
        self.env.port_universe = self.senv.port_universe = dict(
            getattr(self, "port_values", None) or {}
        )
        self.env.d_universe = self.senv.d_universe = getattr(self, "flag_d", d.top(1))
        jobs = getattr(self, "jobs", 1)
        big = [sum(len(self.members.get(e, ())) for e in c) >= PARALLEL_MIN_INS for c in sccs]
        parallel = jobs > 1 and sum(big) > 1
        # ---- 1. summaries, callees first (Tarjan emits callees before callers) ----------------
        # every computation of this run (and of earlier runs, from the cache) with its trace;
        # the seed and the context depth are read untraced, so they head the store
        head = (
            (self.k, self.visits),
            tuple(sorted(self.seed_cells.items())),
            tuple(sorted(self.seed_flags.items())),
            repr(getattr(self, "start", None)),
            tuple(sorted(getattr(self, "start_cells", {}).items())),
            tuple(sorted((k, int(v)) for k, v in cpu.items())),
        )
        memo = self.view.artifacts.get(MEMO)
        if not memo or memo.get("head") != head:
            memo = self.view.artifacts[MEMO] = {"head": head, "summary": {}, "entry": {}}
        self._memo = memo
        self.summaries = {}
        if parallel:
            self._summaries_parallel(sccs, big, jobs)
        else:
            for comp in sccs:
                self._summaries_kept(comp)
        # ---- 2. entry states, callers first -------------------------------------------------
        self.ctx_widened = set()
        self.reached_sites = {}
        self.value_caps = {}
        base = AState()
        for f in FLAGS:
            if f in self.seed_flags:
                base.flags[f] = d.const(self.seed_flags[f], 1)
        # the machine at program start: every seed cell (post-boot or snapshot) has its value
        base.mem = {c: d.const(v) for c, v in self.seed_cells.items()}
        for r in ("a", "x", "y", "sp"):
            if r in cpu:  # a snapshot has all four; a cartridge reset fixes X and SP
                setattr(base, r, d.const(int(cpu[r])))
        self._base = base
        entry: dict[int, AState] = {}
        contexts: Ctxs = {}
        outs: dict[int, RunOut] = {}
        self.jump_states = {}
        order = list(reversed(sccs))
        if parallel:
            self._entries_parallel(order, big[::-1], jobs, entry, contexts, outs)
        else:
            for comp in order:
                for e in comp:
                    st, out, per_ctx = self._entry_kept(e, contexts)
                    self._entry_merge(e, st, out, per_ctx, contexts, entry, outs)
        return outs, entry, contexts

    # ---- kept results ---------------------------------------------------------------------------

    def _answer(self, key: tuple[Any, ...]) -> Any:
        """Ask a traced question again, of this sweep's state (tracing is off)."""
        kind = key[0]
        a: Any = key[1] if len(key) > 1 else None
        if kind == "default":
            return self.env.cell_default(a)
        if kind == "symbolic":
            return self.senv.cell_default(a)
        if kind == "patched":
            return self.env.patched(a)
        if kind == "code":
            return a in self.env.code
        if kind == "volatile":
            return self.env.volatile(a)
        if kind == "irq_entry":
            return self.irq_entry.get(a)
        if kind == "irq_pushed":
            return self._irq_pushed(a)  # type: ignore[attr-defined]
        if kind == "irq_set":
            return frozenset(self.env.irq_values)
        if kind == "irq_wild":
            return self.env.irq_wild
        if kind == "resume":
            return self.resume.get(a, self._ins(a).next)
        if kind == "ins":
            return self._ins(a)
        if kind == "calls":
            return tuple(self._call_targets(a))
        if kind == "summary":
            return self.summaries.get(a) if a is not None else None
        if kind == "routine":
            return a in self.routines
        if kind == "ranges":
            return tuple(sorted(self.env.ranges.items()))
        if kind == "variants":
            return self.variants.get(a)  # type: ignore[attr-defined]
        if kind == "above":
            return exit_kinds(self.routines, a)
        if kind == "stack_min":
            return self._stack_min(a) if a in self.routines else None
        if kind == "kind":
            return self.routines[a].data["kind"] if a in self.routines else None
        if kind == "members":
            return frozenset(self.members.get(a, set()))
        if kind == "foreign_in":
            return tuple(self.foreign_in.get(a, []))
        if kind == "jump_state":
            return self.jump_state(a)
        if kind == "setter":
            return self.setter.get(a)
        if kind == "order":
            return self._order(a)
        if kind == "ends":
            return self._ends(a)
        if kind == "walks":
            return self._walk_plan(a)  # type: ignore[attr-defined]
        if kind == "jump_targets":
            return frozenset(self.jump_targets.get(a, ()))
        if kind in ("call_sites", "jump_in", "fall_in"):
            return frozenset(getattr(self, kind).get(a, set()))
        if kind == "irq_lost":
            return self.irq_lost
        if kind == "reach":
            return EVERY if self.env.reach_all else self.env.reaches.get(a)
        if kind == "branch_targets":
            return frozenset(self.branch_targets.get(a, ()))
        if kind == "port":
            return self.port_key()
        if kind == "guess":
            return self._guess(a, key[2])  # type: ignore[attr-defined]
        if kind == "port_ddr":
            return self.env.port_universe.get(a, d.top())
        if kind == "flag_d":
            return self.env.d_universe
        if kind == "unseen":
            return a in self.unseen  # type: ignore[attr-defined]
        raise KeyError(key)

    def _keep(self, kind: str, key: Any, done: tuple[Any, ...]) -> None:
        lst = self._memo[kind].setdefault(key, [])
        lst.append(done)
        del lst[:-MEMO_DEPTH]

    def _kept_summaries(self, comp: list[int]) -> dict[int, Summary] | None:
        own = frozenset(comp)
        for tr, got in reversed(self._memo["summary"].get(tuple(comp), ())):
            if self._still(tr, own):
                return got  # type: ignore[no-any-return]
        return None

    def _summaries_kept(self, comp: list[int]) -> None:
        """The SCC's summaries: an earlier computation's when it still holds, else computed."""
        got = self._kept_summaries(comp)
        if got is not None:
            self.sweep_stats["kept"] += 1
            self.summaries.update(got)
            return
        tr = self._trace_on()
        try:
            self._summaries_unit(comp)
        finally:
            self._trace_off()
        self._keep("summary", tuple(comp), (tr, {e: self.summaries[e] for e in comp}))

    def _entry_inputs(self, e: int, contexts: Ctxs) -> tuple[Any, frozenset[int]]:
        return dict(contexts.get(e, {})), frozenset(self.reached_sites.get(e, set()))

    def _entry_kept(
        self, e: int, contexts: Ctxs
    ) -> tuple[AState, RunOut, dict[tuple[int, ...], dict[int, AState]]]:
        """A routine's entry run: the previous sweep's when its inputs and answers still hold."""
        ins = self._entry_inputs(e, contexts)
        old = self._kept_entry(e, ins)
        if old is not None:
            self.sweep_stats["kept"] += 1
            return old  # type: ignore[no-any-return]
        tr = self._trace_on()
        try:
            got = self._entry_compute(e, contexts)
        finally:
            self._trace_off()
        self._keep("entry", e, (tr, ins, got))
        return got

    def _kept_entry(self, e: int, ins: Any) -> Any:
        for tr, was, got in reversed(self._memo["entry"].get(e, ())):
            if was == ins and self._still(tr):
                return got
        return None

    # ---- the per-SCC work (shared by the serial loop, the parent and the workers) -----------

    def _summaries_unit(self, comp: list[int]) -> None:
        for _ in range(SCC_ITERATIONS):
            changed = False
            for e in comp:
                s = self._summary_kept(e)
                old = self.summaries.get(e)
                if (
                    old is None
                    or old.cells != s.cells
                    or old.regs != s.regs
                    or (old.havoc, old.havoc_reach) != (s.havoc, s.havoc_reach)
                    or (old.returns, old.unwinds) != (s.returns, s.unwinds)
                ):
                    self.summaries[e] = s
                    changed = True
            if not changed or len(comp) == 1 and not self._self_recursive(e):
                break

    def _entry_compute(
        self, e: int, contexts: Ctxs
    ) -> tuple[AState, RunOut, dict[tuple[int, ...], dict[int, AState]]]:
        """A routine's entry state, its run from it, and its runs per context (depth 2)."""
        st, only_called = entry_state(self, e, contexts)
        out = self._run(e, self._port_clamp(st), self.env)  # type: ignore[attr-defined]
        # Depth 2: when the routine's own contexts disagree on memory, run it once per
        # context so each call it makes is keyed (call site, the caller's call site).
        # And where the calling contexts are all the routine is entered by, the stores of a
        # word whose bytes are crossed in the joined run are kept once per context.
        per_ctx: dict[tuple[int, ...], dict[int, AState]] = {}
        mine = contexts.get(e, {})
        some = 1 < len(mine) <= MAX_CONTEXTS
        deep = some and self.k >= 2 and mem_differs(mine, self.env)
        pairs = crossed_pairs(out.stores) if some and only_called else set()
        # (the contexts are every way in, and each was run: a store to an unknown address
        # reaches what each context's pointer says, not what their join does)
        wide = [
            site
            for site, lst in out.stores.items()
            if deep and only_called and any(unbounded(addr) for addr, _v, _post in lst)
        ]
        if deep or pairs:
            for key, cst in sorted(mine.items()):
                c0 = cst.copy()
                c0.stack = ()
                got = self._run(e, c0, self.env)
                if deep:
                    per_ctx[key] = got.calls
                for site in wide:
                    out.ctx_reach.setdefault(site, []).append(
                        (key, got.pre.get(site), got.pairs.get(site, {}))
                    )
                for site in sorted(pairs):
                    out.ctx_stores.setdefault(site, []).extend(got.stores.get(site, []))
        return st, out, per_ctx

    def _entry_merge(
        self,
        e: int,
        st: AState,
        out: RunOut,
        per_ctx: dict[tuple[int, ...], dict[int, AState]],
        contexts: Ctxs,
        entry: dict[int, AState],
        outs: dict[int, RunOut],
    ) -> None:
        """What a routine's run contributes to the routines after it in the order."""
        caps = value_caps(contexts.get(e, {}))
        if caps:
            self.value_caps[e] = caps
        entry[e] = st
        outs[e] = out
        jump_states = self.jump_states
        for site in self.jump_srcs & out.pre.keys():
            old_js = jump_states.get(site)
            jump_states[site] = (
                out.pre[site] if old_js is None else old_js.join(out.pre[site], self.env)
            )
        mine = contexts.get(e, {})
        for site, cst in out.calls.items():
            for t in self._call_targets(site):
                if t not in self.routines:
                    continue
                c = contexts.setdefault(t, {})
                self.reached_sites.setdefault(t, set()).add(site)
                keyed = (
                    [
                        ((site, *key[:1]), calls[site])
                        for key, calls in per_ctx.items()
                        if site in calls
                    ]
                    if per_ctx
                    else [((site, *(next(iter(mine))[:1] if len(mine) == 1 else ())), cst)]
                )
                for key, kst in keyed:
                    key = key[: self.k]
                    if len(c) < MAX_CONTEXTS or key in c:
                        c[key] = kst if key not in c else c[key].join(kst, self.env)
                    else:
                        # more than 16 contexts: widen to depth 1 for this call site
                        self.ctx_widened.add(t)
                        k1 = (site,)
                        c[k1] = kst if k1 not in c else c[k1].join(kst, self.env)

    # ---- workers (run in a forked child; they mutate only the child's copy) -----------------

    def _summaries_worker(
        self, comp: list[int], given: dict[int, Summary]
    ) -> tuple[dict[int, Summary], Trace]:
        self.summaries = dict(given)
        tr = self._trace_on()
        try:
            self._summaries_unit(comp)
        finally:
            self._trace_off()
        return {e: self.summaries[e] for e in comp}, tr

    def _entries_worker(self, comp: list[int], given: Any) -> list[Any]:
        ctxs, reached, js = given
        contexts: Ctxs = {e: dict(c) for e, c in ctxs.items()}
        self.reached_sites = {e: set(s) for e, s in reached.items()}
        self.jump_states = dict(js)
        self.ctx_widened, self.value_caps = set(), {}
        got = []
        for e in comp:
            ins = self._entry_inputs(e, contexts)
            tr = self._trace_on()
            try:
                res = self._entry_compute(e, contexts)
            finally:
                self._trace_off()
            self._entry_merge(e, res[0], res[1], res[2], contexts, {}, {})
            got.append((e, tr, ins, res))
        return got

    # ---- the parallel schedules ---------------------------------------------------------------

    def _schedule(
        self,
        units: list[list[int]],
        need: list[int],
        big: list[bool],
        jobs: int,
        task: Callable[[list[int], Any], Any],
        given: Callable[[list[int]], Any],
        inline: Callable[[list[int]], None],
        accept: Callable[[list[int], Any, Any], bool],
        kept: Callable[[list[int]], bool],
    ) -> None:
        """Run `units` in order: a big unit goes to the pool as soon as every unit it depends on
        (indices up to `need[i]`) is merged; results are merged in order, each only when the
        inputs it was computed from equal the parent's (else the unit is recomputed here)."""
        global _PASS
        _PASS = self
        ready = [(need[i], i) for i in range(len(units)) if big[i]]
        heapq.heapify(ready)
        inflight: dict[int, tuple[Any, Any]] = {}
        pool: Any = None  # forked on the first SCC that needs computing (kept ones do not)
        born: set[int | None] = set()
        try:
            for i, comp in enumerate(units):
                while ready and ready[0][0] < i:
                    _, j = heapq.heappop(ready)
                    if kept(units[j]):
                        continue  # the previous sweep's results will do (checked again below)
                    g = given(units[j])
                    if pool is None:
                        pool = multiprocessing.get_context("fork").Pool(jobs)
                        born = {p.pid for p in pool._pool}
                    inflight[j] = (g, pool.apply_async(task, (units[j], g)))
                if i not in inflight:
                    inline(comp)
                    continue
                g, res = inflight.pop(i)
                # A worker that died took its task with it (the pool starts another worker but
                # never answers): from then on every unit not answered yet is computed here.
                while not res.ready() and born == {p.pid for p in pool._pool}:
                    res.wait(0.2)
                if res.ready() and given(comp) == g and accept(comp, g, res.get()):
                    self.sweep_stats["parallel"] += 1
                else:
                    self.sweep_stats["rerun"] += 1
                    inline(comp)
        finally:
            if pool is not None:
                pool.terminate()
                pool.join()
        _PASS = None

    def _summaries_parallel(self, sccs: list[list[int]], big: list[bool], jobs: int) -> None:
        unit_of = {e: i for i, c in enumerate(sccs) for e in c}
        callees = [self._static_callees(c) for c in sccs]
        need = [
            max((unit_of[t] for t in callees[i] if unit_of.get(t, i) < i), default=-1)
            for i in range(len(sccs))
        ]

        def given(comp: list[int]) -> dict[int, Summary]:
            i = unit_of[comp[0]]
            return {t: self.summaries[t] for t in sorted(callees[i]) if t in self.summaries}

        def accept(comp: list[int], g: Any, res: Any) -> bool:
            got, tr = res
            own = set(comp)
            for key, v in tr.items():
                if key[0] == "summary" and key[1] not in own and self.summaries.get(key[1]) != v:
                    return False  # computed from a callee summary the serial loop differs on
            self.summaries.update(got)
            self._keep("summary", tuple(comp), (tr, got))
            return True

        def kept(comp: list[int]) -> bool:
            return self._kept_summaries(comp) is not None

        self._schedule(
            sccs, need, big, jobs, _summaries_task, given, self._summaries_kept, accept, kept
        )

    def _static_callees(self, comp: list[int]) -> set[int]:
        """Routines whose summary a run of `comp` may apply: JSR targets, JMP and fall-through
        targets, resolved indirect-jump targets (a superset; the merge check is exact)."""
        mine = set(comp)
        out: set[int] = set()
        for e in comp:
            for a in self.members.get(e, ()):
                ins = self._ins(a)
                if ins.mnemonic == "jsr":
                    out.update(self._call_targets(a))
                elif ins.operand is not None:
                    out.add(ins.operand)
                out.add(ins.next)
                out.update(self.jump_targets.get(a, ()))
        return {t for t in out if t in self.routines and t not in mine}

    def _entries_parallel(
        self,
        order: list[list[int]],
        big: list[bool],
        jobs: int,
        entry: dict[int, AState],
        contexts: Ctxs,
        outs: dict[int, RunOut],
    ) -> None:
        unit_of = {e: i for i, c in enumerate(order) for e in c}
        # what each unit reads: its members' contexts and reached sites, and jump states
        sites = [
            sorted(
                {
                    s
                    for e in c
                    if self.routines[e].data["kind"] == "dispatch"
                    for s in self.jump_in.get(e, ())
                }
                | {src for e in c for _t, src in self.foreign_in.get(e, [])}
            )
            for c in order
        ]
        writers: dict[int, set[int]] = {}  # routine (its contexts) or site -> units writing it
        for i, c in enumerate(order):
            for e in c:
                for a in self.members.get(e, ()):
                    if self._ins(a).mnemonic == "jsr":
                        for t in self._call_targets(a):
                            writers.setdefault(t, set()).add(i)
                    if a in self.jump_srcs:
                        writers.setdefault(-1 - a, set()).add(i)
        need = []
        for i, c in enumerate(order):
            keys = list(c) + [-1 - s for s in sites[i]]
            need.append(max((j for k in keys for j in writers.get(k, ()) if j < i), default=-1))

        def given(comp: list[int]) -> Any:
            i = unit_of[comp[0]]
            return (
                {e: dict(contexts[e]) for e in comp if e in contexts},
                {e: set(self.reached_sites[e]) for e in comp if e in self.reached_sites},
                {s: self.jump_states[s] for s in sites[i] if s in self.jump_states},
            )

        def inline(comp: list[int]) -> None:
            for e in comp:
                st, out, per_ctx = self._entry_kept(e, contexts)
                self._entry_merge(e, st, out, per_ctx, contexts, entry, outs)

        def accept(comp: list[int], g: Any, res: Any) -> bool:
            for e, tr, ins, got in res:
                self._keep("entry", e, (tr, ins, got))
                st, out, per_ctx = got
                self._entry_merge(e, st, out, per_ctx, contexts, entry, outs)
            return True

        def kept(comp: list[int]) -> bool:
            return all(
                self._kept_entry(e, self._entry_inputs(e, contexts)) is not None for e in comp
            )

        self._schedule(order, need, big, jobs, _entries_task, given, inline, accept, kept)

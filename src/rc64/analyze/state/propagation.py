"""The value oracle: machine state at every walked instruction, routine summaries and entry states.

The only pass that tracks values. Two sweeps over the call graph:

1. Summaries, callees first over the SCC condensation. A routine is run from a symbolic entry
   (every memory cell reads as `Sym(cell)`, registers unknown); at each return the cells it wrote
   are compared with their entry symbol, which yields `preserves` (`Sym(cell)` unchanged),
   `transforms` (a Sym with a mask or offset), `sets` (a constant or set) or `clobbers` (unknown).
   Members of a recursive SCC iterate to a fixpoint, at most 20 times, starting from "not yet
   visited" (no effect) rather than unknown.
2. Entry states, callers first. A program entry starts from the seed (post-boot or snapshot);
   a handler from the seed with I set; a called routine from the join of its call-site states,
   kept per call-site context for the banner and joined for the oracle.

The final sweep runs every routine from its entry state, applying callee summaries at each
`JSR`, and records the state before every instruction (artifact `oracle`), the `$01` value per
instruction (artifact `ports`, read by the walker for banking), the stores with their values
(artifact `stores`), infeasible branch arms, and `RTS` dispatch targets.

Stated limits (recorded, not hidden): a store through an unknown pointer does not change the
image constants other routines read (only the state it runs in); KERNAL calls clobber A, X, Y and
the flags and leave memory alone.
"""

from __future__ import annotations

from collections.abc import Iterable
from functools import reduce
from operator import is_not

from rc64.analyze import opcode_variants
from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.load import context
from rc64.analyze.state import banking, inflow, kernal_effects, sides
from rc64.analyze.state.env import ProgramEnv, SymbolicEnv
from rc64.analyze.state.helpers import PropagationHelpers
from rc64.analyze.state.inflow import add_known, guess_into_proven
from rc64.analyze.state.irq_open import open_states
from rc64.analyze.state.outputs import Outputs
from rc64.analyze.state.reach import StoreReach
from rc64.analyze.state.refine import bound_counts, pin_moving, pinned, refine
from rc64.analyze.state.start import start_cells, start_of
from rc64.analyze.state.summaries import RunOut, Summary, after_call
from rc64.analyze.state.sweep import Sweep
from rc64.analyze.state.walks import Spoiled, Walks
from rc64.analyze.state.worklist import Worklist
from rc64.analyze.util import Decoder, decoder, hx, image, parse_hex
from rc64.cpu import domain_abstract as d
from rc64.cpu import interp
from rc64.cpu.decode import Instruction, decode
from rc64.cpu.domain_abstract import AV
from rc64.cpu.state import AState, Env, sp_below
from rc64.store.records import Record

# visits of one instruction in a run before its changing values are widened (`--visits`)
MAX_VISITS = 30


WALKED = (interp.NEXT, interp.JUMP, interp.BRANCH)  # the edges a walker is told of
OPEN = -1  # among a site's jump targets: a run gave one, so the set is not complete


class StatePropagation(Sweep, StoreReach, Walks, PropagationHelpers, Outputs, Pass):
    name = "state_propagation"
    stage = "analysis"
    needs = frozenset({"block", "edge", "routine", "scc", "seed_state", "inline_arg_bytes"})
    uses = frozenset(
        {"vector_cell", "patched_ins", "vector_value", "tail_call", "branch_value", "irq_cells",
         "irq_entry", "trace_value", "opcode_value", "cell_range", *sides.INPUTS}
    )  # fmt: skip
    produces = frozenset(
        {
            "state",
            "entry_state",
            "summary",
            "infeasible",
            "state_port",
            "rts_target",
            "store_reach",
            "call_return",
        }
    )

    # ---- setup --------------------------------------------------------------------------------

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        self.view = view
        k = ctx.setting("contexts", 2)
        self.k = 2 if k is None else int(k)
        self.visits = max(2, int(ctx.setting("visits", MAX_VISITS) or MAX_VISITS))
        self.jobs = max(1, int(ctx.setting("jobs", 1) or 1))
        self.img = image(view)
        self.context = context.of(view)
        self.dec: Decoder = decoder(view)
        self.start = start_of(view.artifact("seed") or {}, self.img)
        self.seed_cells, self.seed_flags = self.start.cells, self.start.flags
        cpu = (view.artifact("seed") or {}).get("cpu") or {}
        self.ins_addrs = {parse_hex(r.data["addr"]): r.data for r in view.of("ins")}
        # instructions only inferred code reaches (islands, address-table targets): their states
        # are computed, but their stores never decide what proven code sees (the port)
        self.inferred_ins = {
            parse_hex(r.data["addr"]) for r in view.of("ins") if r.authority == "inferred"
        }
        self.relocated = {
            a: parse_hex(v["stored_at"]) for a, v in self.ins_addrs.items() if v.get("stored_at")
        }
        written = self._static_writes(view.artifact("oracle") or {})
        # Any instruction byte a walked store can reach is read through the state, not the image
        # (self-modified code); the `smc` pass records which instruction and byte role.
        patched = {parse_hex(p.data["cell"]) for p in view.of("patched_ins")}
        code = {c for a in self.ins_addrs for c in range(a, a + self._ins(a).length)}
        self.patched_by_store = frozenset(patched)
        # a copied instruction's bytes are what the copy put there (the walker decoded them
        # from where they are stored): only a store other than the copy patches them
        moved = {c for a in self.relocated for c in range(a, a + self._ins(a).length)}
        patched |= (code & written) - moved
        start = {**self.start.memory, **self.seed_cells}
        self.env = ProgramEnv(self.img, start, written, patched)
        self.senv = SymbolicEnv(self.img, start, written, patched)
        self.env.code = self.senv.code = frozenset(code)
        self.env.ranges = self.senv.ranges = {
            parse_hex(r.data["cell"]): frozenset(
                v for lo, hi in r.data["values"] for v in range(lo, hi + 1)
            )
            for r in view.of("cell_range")
        }
        self.start_cells = start_cells(self.start, self.env, written)
        self.patched_calls: dict[int, list[int]] = {}
        jsr_sites = {
            parse_hex(p.data["ins"]) for p in view.of("patched_ins") if p.data["mn"] == "jsr"
        }
        for v in view.of("vector_value"):
            site = parse_hex(v.data["site"]) if v.data.get("site") else None
            if site in jsr_sites:
                self.patched_calls.setdefault(site, []).append(parse_hex(v.data["target"]))
        # self-modified branch offsets: the taken arm's targets (`None`: an unknown offset)
        self.branch_targets: dict[int, set[int | None]] = {}
        for v in view.of("branch_value"):
            self.branch_targets.setdefault(parse_hex(v.data["site"]), set()).add(
                None if v.data.get("unknown") else parse_hex(v.data["target"])
            )
        self.variants = opcode_variants.variants(view, self.img)
        self.jump_targets: dict[int, set[int]] = {}
        # a site with a target only a run gave (`partial`) also holds OPEN: a run shows some
        # of the places a jump goes, never all, so the site still leaves for an unknown routine
        skip = sides.left_out(view)  # per site, not pooled per pointer cell
        for v in view.of("vector_value"):
            if v.data.get("site") and not v.data.get("hardware") and v.data["cell"] != "stack":
                pair = (parse_hex(v.data["site"]), parse_hex(v.data["target"]))
                if pair not in skip:
                    self.jump_targets.setdefault(pair[0], set()).add(pair[1])
                if v.data.get("partial"):
                    self.jump_targets.setdefault(pair[0], set()).add(OPEN)
        # call targets written at run time (`walk`): a run of the image bytes
        # there that never returns is not what the call runs
        self.unseen = frozenset(
            parse_hex(e.data["dst"])
            for e in view.of("edge")
            if e.data["kind"] == "call" and e.data.get("maybe") == "runtime_written"
        )
        self.resume = {
            parse_hex(r.data["site"]): parse_hex(r.data["end"]) for r in view.of("inline_arg_bytes")
        }
        self.prev_oracle: dict[int, AState] = view.artifact("oracle") or {}
        self.jump_states: dict[int, AState] = {}
        self.env.irq_values = self.senv.irq_values = self._irq_values(view)
        self.env.irq_wild = self.senv.irq_wild = view.artifact("irq_wild") or {}
        self.irq_entry: dict[int, AState] = view.artifact("irq_entry") or {}
        cells: dict[int, set[int]] = {}
        for h in view.of("handler_root"):
            cells.setdefault(parse_hex(h.data["addr"]), set()).add(parse_hex(h.data["cell"]))
        self.handler_cells = {a: frozenset(c) for a, c in cells.items()}
        self.irq_lost = self._irq_lost(view)
        routines = {parse_hex(r.data["entry"]): r for r in view.of("routine")}
        self.routines = routines
        # the instruction before each branch in its block (the flag setter, for refinement)
        self._flow(view)
        self.setter: dict[int, int] = {}
        for b in view.of("block"):
            seq = [parse_hex(a) for a in b.data["ins"]]
            for prev, cur in zip(seq, seq[1:], strict=False):
                self.setter[cur] = prev
        inflow.build(self, view, routines)
        sccs = [
            [parse_hex(m[2:]) for m in s.data["members"] if parse_hex(m[2:]) in routines]
            for s in sorted(view.of("scc"), key=lambda s: s.data["order"])
        ]
        covered = {m for c in sccs for m in c}
        # a routine the SCC records do not list yet (a frozen record) runs last, alone
        sccs = [c for c in sccs if c] + [[e] for e in sorted(routines) if e not in covered]
        # Patched instruction bytes read as image value joined with what is stored there;
        # iterate the stored values from below to a fixpoint (then give up to unknown).
        # The processor port changes only through stores whose reach holds $00/$01,
        # so a routine whose callers are unknown still starts with the port as the seed value
        # joined with every value the program stores there; iterate until that set settles.
        # (the reach of the stores no run lists, carried like the stored values below)
        self.reach_kept = {}
        reached = view.artifact("store_reaches")
        if reached is not None and reached[0] <= set(self.ins_addrs):
            self.env.reaches = self.senv.reaches = dict(reached[1])
        self.port_values = self._port_values(view.artifact("stores") or {})
        self.flag_d = self._flag_d([self.prev_oracle])
        # Start from the previous round's stored values: a round whose stores did not change
        # then settles in one sweep. When the walk dropped instructions since that round, a
        # carried value may no longer be stored by anything, so start from nothing again.
        carried = view.artifact("stored_universe")
        # cells whose stored values still moved after six sweeps (a counter in an operand),
        # taken to their common bits, then to unknown: they stay there while anything stores
        # to them (`pin_moving`), also when the climb starts again from nothing
        pins: dict[int, AV] = view.artifacts.setdefault("stored_pins", {})
        if carried is not None and carried[0] <= set(self.ins_addrs):
            self.env.stored = self.senv.stored = {
                c: v for c, v in carried[1].items() if c in patched
            }
        unsettled, narrows = False, 0
        for _ in range(4):
            unsettled = True
            for i in range(12):
                outs, entry, contexts = self._sweep(sccs, routines, cpu)
                # (the stores' own indexes, now known, narrow what they reach: three times)
                narrowed = narrows < 3 and self._narrow(outs)
                narrows += narrowed
                stored = pinned(self._stored(outs, self.env._patched), pins)
                reaches = self._reaches(outs)
                if stored == self.env.stored and not narrowed and reaches == self.env.reaches:
                    unsettled = False
                    break
                self.env.reaches = self.senv.reaches = reaches
                if i == 5:
                    pin_moving(stored, self.env.stored, pins)
                    stored = pinned(stored, pins)
                self.env.stored = self.senv.stored = stored
            if unsettled:
                break
            if self._universes_settled(outs):
                break
        else:
            self.port_values, self.flag_d = {0: d.top(), 1: d.top()}, d.top(1)
            outs, entry, contexts = self._sweep(sccs, routines, cpu)
        if unsettled:
            self.env.reach_all = self.senv.reach_all = True
            self.env.stored = self.senv.stored = {c: d.top() for c in self.env.stored}
            outs, entry, contexts = self._sweep(sccs, routines, cpu)
            for c in sorted(self.env.stored):
                yield self.unknown(
                    "stored_widening",
                    hx(c),
                    "values stored to a patched cell did not settle in 12 sweeps",
                    "a trace, or a directive for the cell",
                )
        else:
            for c in sorted(pins.keys() & self.env.stored.keys()):
                yield self.unknown(
                    "stored_widening",
                    hx(c),
                    f"values stored to the cell still moved after 6 sweeps: taken as {pins[c]}",
                    "a trace, or a directive for the cell",
                )
        view.artifacts["stored_universe"] = (frozenset(self.ins_addrs), dict(self.env.stored))
        view.artifacts["store_reaches"] = (frozenset(self.ins_addrs), dict(self.env.reaches))
        view.artifacts["reach_sources"] = self.reach_sources
        # ---- outputs ------------------------------------------------------------------------
        oracle: dict[int, AState] = {}
        ports: dict[int, AV] = {}
        stores: dict[int, list[tuple[AV, AV, AState]]] = {}
        posts: dict[int, list[tuple[AV, AV, AState]]] = {}  # per calling context (`ctx_stores`)
        shared: list[tuple[int, AState]] = []  # a guess's run over proven instructions
        # the states of an instruction, one per run (kept runs: the join of last round stands)
        parts: dict[int, list[AState]] = {}
        for e, out in outs.items():
            for a, st in out.pre.items():
                if guess_into_proven(self.inferred_ins, e, a):
                    shared.append((a, st))
                else:
                    parts.setdefault(a, []).append(st)
            for a, lst in out.stores.items():
                stores.setdefault(a, []).extend(lst)
            posts.update(out.ctx_stores)
        joined: dict[int, tuple[list[AState], AState]] = view.artifact("oracle_joins") or {}
        for a, sts in parts.items():
            was = joined.get(a)
            if was is None or len(was[0]) != len(sts) or any(map(is_not, was[0], sts)):
                joined[a] = was = (sts, reduce(lambda x, y: x.join(y, self.env), sts))
            oracle[a] = was[1]
        view.artifacts["oracle_joins"] = {a: joined[a] for a in parts}
        view.artifacts["irq_open"] = open_states(self, sccs, contexts, outs)
        for a, st in shared:
            oracle[a] = add_known(oracle[a], st, self.env) if a in oracle else st
        for a, st in oracle.items():
            ports[a] = banking.effective(st.cell(1, self.env), st.cell(0, self.env))
        view.artifacts["oracle"] = oracle
        view.artifacts["ports"] = ports
        view.artifacts["stores"] = stores
        view.artifacts["store_posts"] = posts
        view.artifacts["oracle_env"] = self.env
        # (what the finish stage's per-context walks of a callee need: `finish/call_walk.py`)
        view.artifacts["oracle_calls"] = {
            "contexts": contexts,
            "summaries": dict(self.summaries),
            "members": self.members,
            "irq_lost": self.irq_lost,
            "branch_targets": self.branch_targets,
            "patched_calls": self.patched_calls,
            "resume": self.resume,
            "setter": self.setter,
            "foreign_in": self.foreign_in,
            "jump_states": self.jump_states,
            "port_values": self.port_values,
        }
        yield from self._records(routines, entry, contexts, outs, oracle)

    def _self_recursive(self, e: int) -> bool:
        return any(
            e in self._call_targets(a) for a in self.members[e] if self._ins(a).mnemonic == "jsr"
        )

    def _ins(self, a: int) -> Instruction:
        ins = self.ins_at(a)
        if self._tr is not None:
            self._tr[("ins", a)] = ins
        return ins

    def ins_at(self, a: int) -> Instruction:
        if a in self.relocated:
            src = self.relocated[a]
            return decode(lambda x: self.img.read((x - a + src) & 0xFFFF), a)
        return self.dec.at(a)

    def _call_target(self, site: int) -> int | None:
        ts = self._call_targets(site)
        return ts[0] if len(ts) == 1 else None

    def _call_targets(self, site: int) -> list[int]:
        """The routines a JSR calls: the patched values when its operand is patched."""
        got = self.patched_calls.get(site)
        if not got:
            op = self._ins(site).operand
            got = [op] if op is not None else []
        if self._tr is not None:
            self._tr[("calls", site)] = tuple(got)
        return got

    # ---- interpretation -----------------------------------------------------------------------

    def _after_call(self, st: AState, target: int | None, env: Env) -> AState | None:
        """State after `JSR target` returns, or None when it never does."""
        s = self.summaries.get(target) if target is not None else None
        if self._called is not None and target is not None:
            self._called.add(target)  # (a summary run notes its callees: `havoc`)
        if self._tr is not None:
            self._tr[("summary", target)] = s
        if target is not None and self._is_routine(target):
            how = self._rom_call(st, target, env)
            rom_ = self._after_call(st, None, env) if how != "no" else None
            rom = rom_ and kernal_effects.kernal_writes(rom_, st, target, env)
            if how == "only":
                return rom
            got = after_call(st, s, env, self._stack_min(target) < 0)
            if how == "no":
                return got
            # RAM code under a ROM the port may map in: the call may run the ROM instead
            return rom if got is None or rom is None else got.join(rom, env)
        if target is not None and self.context is not None and self.context.covers(target):
            # a call into the program that loads this part: its summary, or the unknown
            return after_call(st, self.context.summary(target), env, False)
        out = st.copy()
        out.flags = Summary.flags_after(s, st)
        out.a = out.x = out.y = d.top()
        return kernal_effects.kernal_writes(out, st, target, env)

    def _run(self, e: int, entry: AState, env: Env) -> RunOut:
        """One run of routine `e`; again without a walk that turned out to be spoiled."""
        dead: set[tuple[int, int]] = set()
        while True:
            try:
                return self._run_once(e, entry, env, dead)
            except Spoiled as s:
                dead.add(s.key)

    def _run_once(self, e: int, entry: AState, env: Env, dead: set[tuple[int, int]]) -> RunOut:
        out = RunOut()
        members = self.members.get(e, set())
        tr = self._tr
        if tr is not None:
            tr[("members", e)] = frozenset(members)
            tr[("foreign_in", e)] = tuple(self.foreign_in.get(e, []))
        states: dict[int, AState] = {}
        visits: dict[int, int] = {}
        work = Worklist(self._order(e), env)
        ends = self._ends(e)
        # (the states note their writes; not in a summary's run, where every cell is a write)
        work.push(e, entry.tracked() if env is not self.senv else entry)
        guesses: dict[int, list[AState]] = {}  # a guess's jump into the middle: `add_known`
        foreign: list[tuple[int, AState]] = []
        for t, src in self.foreign_in.get(e, []) if env is not self.senv else []:
            js = self.jump_state(src)
            if self._guess(src, t):
                if js is not None:
                    guesses.setdefault(t, []).append(js)
                continue
            if js is None:
                js = self._unknown_state()
            js = js.copy()
            js.stack = entry.stack
            work.push(t, js)
            foreign.append((t, js))
        pc = self.start.at
        if env is not self.senv and pc in members and not self._is_routine(pc):
            # a snapshot's PC inside this routine's flow: where execution
            # was, so the machine's state there joins (not in a summary: no caller has it)
            js = inflow.start_state(self)
            js.stack = entry.stack
            work.push(pc, js)
            foreign.append((pc, js))
        wk = self._walker(e, env, dead, sorted(guesses))  # (walked cells: `walks`)
        if wk is not None:
            for t, js in ((e, entry), *foreign):
                wk.edge(None, t, js)
        # (a summary leaves interrupts out: the caller's next instruction meets them again)
        irq = self.irq_lost if env is not self.senv else {}
        if tr is not None and env is not self.senv:
            tr[("irq_lost",)] = irq
        while work:
            a, st = work.pop()
            if a not in members:
                continue
            for js in guesses.get(a, ()):
                st = add_known(st, js, env)
            if irq:
                st = self._interrupted(st, irq)
            old = states.get(a)
            walked = wk.bound(a, st, old, ends) if wk is not None and a in wk.heads else None
            if walked:
                st = wk.put(st, walked)  # type: ignore[union-attr]
            if old is not None:
                if st.leq(old, env):
                    continue
                st = bound_counts(old, st, old.join(st, env), ends)
                if walked:
                    st = wk.put(st, walked)  # type: ignore[union-attr]
                visits[a] = visits.get(a, 0) + 1
                if visits[a] >= self.visits:
                    st, lost = self._widen(old, st, env)
                    out.widened.append((a, f"{self.visits} visits", e, lost))
            states[a] = st
            ins = self._ins(a)
            out.unwinds |= ins.mnemonic == "txs"
            step = self._step(st, ins, env)
            if step.writes:
                post = step.succs[0].state if step.succs else st
                out.stores[a] = [(ad, v, post) for ad, v in step.writes]
                if wk is not None and a in wk.inside:
                    wk.stored(a, st, step.writes, post)
            if wk is not None:
                for sc in step.succs:
                    if sc.target is not None and sc.kind in WALKED:
                        wk.edge(a, sc.target, sc.state)
            for sc in step.succs:
                if sc.kind == interp.NEXT or sc.kind == interp.JUMP:
                    # leaving the routine's own code, by `JMP` or by running into the next
                    # routine's entry (a tail call by fall-through), is a tail call
                    if sc.target not in members and (
                        self._is_routine(sc.target) or self._in_context(sc.target)
                    ):
                        nxt = self._after_call(sc.state, sc.target, env)
                        if nxt is not None:
                            out.exits.append(nxt)
                        continue
                    if sc.kind == interp.JUMP and self._kernal_tail(e, sc.target, env):
                        out.exits.append(sc.state)  # a handler's `JMP $EA31`: its return
                        continue
                    work.push(sc.target or 0, sc.state)
                elif sc.kind == interp.BRANCH:
                    prev = self.setter.get(a)
                    if tr is not None:
                        tr[("setter", a)] = prev
                    refined = refine(
                        self._ins(prev) if prev is not None else None, ins, sc.state, bool(sc.taken)
                    )
                    if refined is None:
                        continue  # no register value takes this arm
                    out.arms.setdefault(a, set()).add(bool(sc.taken))
                    bt = self._branch_targets(a) if sc.taken else frozenset()
                    for t in sorted(x for x in bt if x is not None):
                        if t != sc.target:
                            if wk is not None:
                                wk.edge(a, t, refined)
                            work.push(t, refined.copy())
                    if None in bt:
                        out.exits.append(self._unknown_exit(refined, env))
                    if wk is not None and sc.target is not None and not bt:
                        refined = wk.left(a, sc.target, refined)  # (the value after the loop)
                    if sc.target not in members and self._is_routine(sc.target):
                        # (a tail call by a branch, taken or not, as by `JMP`)
                        nxt = self._after_call(refined, sc.target, env)
                        if nxt is not None:
                            out.exits.append(nxt)
                        continue
                    work.push(sc.target or 0, refined)
                elif sc.kind == interp.CALL:
                    # (the callee runs below the return address the `JSR` pushes; the state
                    # after the call is the caller's, at the caller's stack pointer)
                    cst = st.fork()
                    cst.sp = sp_below(st.sp, 2)
                    out.calls[a] = cst if a not in out.calls else out.calls[a].join(cst, env)
                    nxt = None
                    for t in self._call_targets(a) or [sc.target or 0]:
                        got = self._after_call(sc.state, t, env)
                        above, comes_back = self._above(t)
                        if got is not None and above:
                            out.exits.append(got)  # it returns to this routine's caller
                        if got is not None and comes_back:
                            nxt = got if nxt is None else nxt.join(got, env)
                        if self._unwinds(t):
                            # the callee moves the stack pointer: it may drop its return
                            # address and return to this routine's caller
                            out.exits.append(self._unknown_exit(sc.state, env))
                    if nxt is not None:
                        # past the inline arguments the callee reads after the `JSR`
                        if wk is not None:
                            if a in wk.inside:
                                called = self._call_targets(a) or [sc.target or 0]
                                wk.called(a, sc.state, nxt, [self.summaries.get(t) for t in called])
                            wk.edge(a, self._resume(a, ins.next), nxt)
                        back = self._resume(a, ins.next)
                        if back not in members and self._is_routine(back):
                            # the call returns into the next routine's entry: a tail call
                            got = self._after_call(nxt, back, env)
                            if got is not None:
                                out.exits.append(got)
                        else:
                            work.push(back, nxt)
                elif sc.kind in (interp.RETURN, interp.RTI):
                    out.exits.append(sc.state)
                elif sc.kind == interp.RTS_DISPATCH:
                    # an `RTS` to pushed addresses leaves the routine through them, like
                    # `JMP (vec)`: a tail call to each one
                    if sc.value is not None:
                        out.rts[a] = sc.value
                    pushed = sc.value.members(256) if sc.value is not None else None
                    self._leave(out, sc.state, sorted(pushed or ()), members, env)
                elif sc.kind == interp.INDIRECT:
                    if sc.value is not None:
                        out.indirect[a] = sc.value
                    jt = self.jump_targets.get(a, ())
                    if tr is not None:
                        tr[("jump_targets", a)] = frozenset(jt)
                    self._leave(out, sc.state, sorted(jt), members, env)
        out.pre = states
        out.pairs = wk.pairs() if wk is not None else {}
        return out

    def _leave(
        self, out: RunOut, st: AState, targets: list[int], members: set[int], env: Env
    ) -> None:
        """Leaving through an indirect transfer: a tail call to each resolved target, and to an
        unknown routine when there is none or when a run gave one the stores did not (the
        targets are then known to be incomplete)."""
        routines = [t for t in targets if t != OPEN and self._is_routine(t)]
        for t in routines:
            if t not in members:
                nxt = self._after_call(st, t, env)
                if nxt is not None:
                    out.exits.append(nxt)
        if not routines or OPEN in targets:
            out.exits.append(self._unknown_exit(st, env))

    def _branch_targets(self, site: int) -> frozenset[int | None]:
        """The taken targets of a branch whose offset is patched (empty when it is not)."""
        v = frozenset(self.branch_targets.get(site, ()))
        if self._tr is not None:
            self._tr[("branch_targets", site)] = v
        return v

    def _in_context(self, t: int | None) -> bool:
        """`t` is in the program that loads this part (a `JMP` there is a tail call)."""
        return t is not None and self.context is not None and self.context.covers(t)

    def _is_routine(self, t: int | None) -> bool:
        v = t in self.routines
        if self._tr is not None:
            self._tr[("routine", t)] = v
        return v

    def _stack_min(self, t: int) -> int:
        v = int(self.routines[t].data.get("stack_min", 0))
        if self._tr is not None:
            self._tr[("stack_min", t)] = v
        return v

    def jump_state(self, site: int) -> AState | None:
        """The state at a jump site: this sweep's when its routine already ran, else the
        previous round's."""
        v = self.jump_states.get(site) or self.prev_oracle.get(site)
        if self._tr is not None:
            self._tr[("jump_state", site)] = v
        return v

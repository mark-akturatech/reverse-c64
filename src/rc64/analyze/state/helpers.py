"""Helpers for `state_propagation`: interrupt-written cells, the processor port's value set,
and the states used where callers or targets are unknown."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from itertools import compress
from operator import is_not
from typing import Any

from rc64.analyze import opcode_variants
from rc64.analyze.base import StoreView
from rc64.analyze.state import banking
from rc64.analyze.state.havoc import NONE, summary_havoc
from rc64.analyze.state.inflow import guess_into_proven
from rc64.analyze.state.refine import marks
from rc64.analyze.state.summaries import Summary
from rc64.analyze.state.worklist import reverse_post_order
from rc64.analyze.util import parse_hex
from rc64.cpu import domain_abstract as d
from rc64.cpu import interp, kept
from rc64.cpu.decode import Instruction
from rc64.cpu.domain_abstract import AV
from rc64.cpu.spans import holds, unbounded
from rc64.cpu.state import FLAGS, AState, Env, sp_below
from rc64.cpu.weak import merge_weak

Lost = tuple[str, str, str, str]  # (name, value before, value seen, taken as from here on)


def writes_of(ins: Any, st: AState | None) -> set[int]:
    """The cells an instruction can write. An indexed store reaches only what its index can be:
    the state at the instruction bounds it; without one, every offset (`STA $10,X` is not
    `$01`). A store through a pointer is not counted."""
    if ins.info.access not in ("write", "modify") or ins.operand is None:
        return set()
    mode, op = ins.mode, ins.operand
    if mode in ("abs", "zp"):
        return {op}
    if mode in ("abx", "aby", "zpx", "zpy"):
        reg = mode[-1]
        m = getattr(st, reg).members(256) if st is not None else None
        offs = sorted(m) if m is not None else range(256)
        if mode in ("zpx", "zpy"):
            return {(op + i) & 0xFF for i in offs}
        return {op + i for i in offs if op + i < 0x10000}
    return set()


def rom_call(st: AState, target: int, env: Env, inferred: bool) -> str:
    """Whether `JSR target` reaches the BASIC or KERNAL ROM rather than the RAM routine walked
    there, by the port at the call: "no", "too" (either) or "only" (a known port that maps only
    the ROM there: the RAM routine is not the callee). A routine's symbolic port
    (in its summary) is the port the walk reached the target with when that proved the target
    (`derived` code under a port that shows RAM there; `inferred`: the target's code is only
    inferred); else every value the program gives the port. Shared by the oracle and the finish
    stage's call walks."""
    if not (0xA000 <= target < 0xC000 or target >= 0xE000):
        return "no"
    port, ddr = st.cell(1, env), st.cell(0, env)
    known = port.kind != "sym" and ddr.kind != "sym"
    if not known:
        if not inferred:
            return "no"
        port = env.port_ddr(1) if port.kind == "sym" else port
        ddr = env.port_ddr(0) if ddr.kind == "sym" else ddr
    lays = banking.layers(banking.effective(port, ddr), target)
    if not lays & {"basic", "kernal"}:
        return "no"
    return "only" if known and "ram" not in lays else "too"


def _within(v: AV, values: frozenset[int] | None) -> AV:
    """`v` met with the values a `cell_range` allows."""
    if values is None:
        return v
    m = v.members(256)
    got = values if m is None else values & m
    return d.of(got) if got else d.of(values)


def exit_kinds(routines: dict[int, Any], t: int | None) -> tuple[str, ...]:
    """How a routine leaves where that is not only plain returns (`frames`; a handler's KERNAL
    tail left out)."""
    r = routines.get(t) if t is not None else None
    if r is None:
        return ()
    return tuple(sorted({x["kind"] for x in r.data.get("exits", ()) if x.get("via") != "kernal"}))


class PropagationHelpers:
    """Mixin for `StatePropagation` (uses its `seed_cells`, `view`, `_ins`, `port_values`)."""

    seed_cells: dict[int, int]
    view: StoreView
    port_values: dict[int, AV]
    flag_d: AV
    seed_flags: dict[str, int]
    ins_addrs: dict[int, Any]
    inferred_ins: set[int]
    members: dict[int, set[int]]
    resume: dict[int, int]
    unseen: frozenset[int]
    env: Any

    def ins_at(self, a: int) -> Any:
        raise NotImplementedError

    # the trace of the computation in progress (sweep.py), None when nothing is traced
    _tr: dict[tuple[Any, ...], Any] | None = None
    # in a summary run: the routines whose summaries it applied, None for code nothing knows
    _called: set[int | None] | None = None
    summaries: dict[int, Summary]
    senv: Any

    def _ins(self, a: int) -> Any:
        raise NotImplementedError

    def _run(self, e: int, entry: AState, env: Env) -> Any:
        raise NotImplementedError

    def _after_call(self, st: AState, target: int | None, env: Env) -> AState | None:
        raise NotImplementedError

    def _call_targets(self, site: int) -> list[int]:
        raise NotImplementedError

    def _rom_call(self, st: AState, target: int, env: Env) -> str:
        """`rom_call` at a `JSR target` of the oracle's run."""
        return rom_call(st, target, env, target in self.inferred_ins)

    def _summarise(self, e: int) -> Summary:
        st = AState()
        st.stack = ()
        # registers enter as symbols so a summary can say "preserves X" or "copies A to $D020"
        st.a, st.x, st.y = d.symbol("A"), d.symbol("X"), d.symbol("Y")
        st.flags.update(kept.ENTRY)
        if self._handler_root(e):
            st.flags["i"] = d.const(1, 1)  # taking the interrupt sets I
        self._called = set()
        out = self._run(e, st, self.senv)
        called, self._called = self._called, None
        s = Summary(returns=bool(out.exits), unwinds=out.unwinds)
        if not out.exits:
            return self._unseen_code(e) or s
        s.flags = Summary.exit_flags(out.exits)
        cells: set[int] = set()
        for x in out.exits:
            cells |= set(x.mem)
            s.havoc |= x.havoc
        for c in sorted(cells):
            # through cell(): an exit where a bounded store covers the cell is not "preserves"
            vals = [x.cell(c, self.senv) for x in out.exits]
            v = vals[0]
            for w in vals[1:]:
                v = d.join(v, w)
            s.cells[c] = v
        weak: tuple[tuple[AV, AV], ...] | None = ()
        for x in out.exits:
            weak = merge_weak(weak or (), x.weak) if weak is not None else None
        if weak is None:
            s.havoc = True
        else:
            s.weak = weak
        if s.havoc:
            s.havoc_from, s.havoc_reach = summary_havoc(out, called, self.summaries, self.senv)
        for r in ("a", "x", "y"):
            v = getattr(out.exits[0], r)
            for x in out.exits[1:]:
                v = d.join(v, getattr(x, r))
            s.regs[r] = v
        return s

    def _unseen_code(self, e: int) -> Summary | None:
        """The summary of a call into code written at run time whose image bytes never return:
        code nothing knows, which returns; registers and memory unknown but
                what an unknown store spares, D and I kept. None for any other routine."""
        v = e in self.unseen
        if self._tr is not None:
            self._tr[("unseen", e)] = v
        return Summary(havoc=True, havoc_from=(("unknown_code", NONE),)) if v else None

    def _flow(self, view: StoreView) -> None:
        """The static successors of every instruction (the next one in its block, the block's
        successors, where a `JSR` resumes): what the visiting order is worked out from."""
        flow: dict[int, list[int]] = {}
        for b in view.of("block"):
            seq = [parse_hex(a) for a in b.data["ins"]]
            for prev, cur in zip(seq, seq[1:], strict=False):
                flow.setdefault(prev, []).append(cur)
            last = flow.setdefault(seq[-1], [])
            last.extend(parse_hex(t) for t, _kind in b.data.get("succ", []))
            ins = self.ins_at(seq[-1])
            if ins.mnemonic == "jsr":
                last.append(self.resume.get(seq[-1], ins.next))
        self.flow = flow
        self._orders: dict[int, tuple[int, ...]] = {}
        self._ends_of: dict[int, tuple[int, ...]] = {}
        self._walk_plans: dict[int, Any] = {}

    def _order(self, e: int) -> tuple[int, ...]:
        """Routine `e`'s instructions in the order they are visited (`worklist`)."""
        got = self._orders.get(e)
        if got is None:
            got = self._orders[e] = reverse_post_order(e, self.members.get(e, set()), self.flow)
        if self._tr is not None:
            self._tr[("order", e)] = got
        return got

    def _ends(self, e: int) -> tuple[int, ...]:
        """Where a count can end in routine `e` (`refine.marks` of its instructions)."""
        got = self._ends_of.get(e)
        if got is None:
            members = sorted(self.members.get(e, ()))
            got = self._ends_of[e] = marks(self.ins_at(a) for a in members)
        if self._tr is not None:
            self._tr[("ends", e)] = got
        return got

    def _after_last(self, site: int, e: int, pre: AState) -> AState | None:
        """The state a fall-through hands `e`: `site`'s instruction run from `pre`, joined over
        the successors that continue at `e` (None when none does). A `JSR` whose call returns
        into `e` hands it the state after the call (`_run_once` leaves the routine there), as
        a call's next instruction gets it."""
        out: AState | None = None
        ins = self._ins(site)
        for sc in interp.step(pre.copy(), ins, self.env).succs:
            got: list[AState | None] = []
            if sc.target == e and sc.kind in (interp.NEXT, interp.BRANCH):
                got = [sc.state]
            elif sc.kind == interp.CALL and self._resume(site, ins.next) == e:
                targets: list[int | None] = [*self._call_targets(site)] or [sc.target]
                for t in targets:
                    got.append(self._after_call(sc.state, t, self.env))
            for st in got:
                if st is not None:
                    out = st if out is None else out.join(st, self.env)
        return out

    def _irq_values(self, view: StoreView) -> dict[int, tuple[str, AV]]:
        """Per cell interrupt code writes: the interrupt kind and the values written. From the
        `irq_model` pass's last result when there is one; before it has run (the first round)
        every cell a handler routine can write, with unknown values."""
        model: dict[str, dict[int, AV | None]] = view.artifact("irq_cells") or {}
        # (a cell a wrapping counter keeps in a range holds no value outside it: `counters`)
        ranges = {
            parse_hex(r.data["cell"]): frozenset(
                v for lo, hi in r.data["values"] for v in range(lo, hi + 1)
            )
            for r in view.of("cell_range")
        }
        if not model:
            return {c: ("irq", _within(d.top(), ranges.get(c))) for c in self._irq_cells(view)}
        out: dict[int, tuple[str, AV]] = {}
        for kind in ("irq", "nmi"):
            for c, v in model.get(kind, {}).items():
                val = d.top() if v is None else v
                if c in out:
                    val = d.join(out[c][1], val)
                out[c] = (kind, _within(val, ranges.get(c)))
        return out

    def _irq_lost(self, view: StoreView) -> dict[str, tuple[str, ...]]:
        """Per interrupt kind, the registers some handler of that kind does not hand back as it
        found them (the `irq_model` pass's `preserves`, a round behind like its cells)."""
        out: dict[str, set[str]] = {}
        for h in view.of("irq_handler"):
            lost = {r.lower() for r in "AXY" if not h.data["preserves"].get(r)}
            for kind in h.data["kind"].split("+"):
                out.setdefault(kind, set()).update(lost)
        return {k: tuple(sorted(v)) for k, v in sorted(out.items()) if v}

    @staticmethod
    def _interrupted(st: AState, lost: dict[str, tuple[str, ...]]) -> AState:
        """`st` before an instruction an interrupt can come in front of: a register its handler
        changes holds anything (an NMI anywhere, an IRQ unless I is known set)."""
        i = st.flags["i"]
        regs = lost.get("nmi", ())
        if not (i.is_const and i.const == 1):
            regs = (*regs, *lost.get("irq", ()))
        out = st
        for r in regs:
            if not getattr(out, r).is_top:
                if out is st:
                    out = st.copy()
                setattr(out, r, d.top())
        return out

    def _handler_entry(self, e: int) -> AState:
        """The state a handler starts in: the join of the states where it can be taken (the
        `irq_model` pass's last result; the seed before it has run), I set, the registers
        unknown, and every interrupt-written cell holding whatever interrupt code leaves there
        (the handler runs again and again: its own last writes are part of its next entry)."""
        entry: dict[int, AState] = getattr(self, "irq_entry", {})
        base: AState = getattr(self, "_base")  # noqa: B009
        env: Any = getattr(self, "env")  # noqa: B009
        got = entry.get(e)
        if self._tr is not None:
            self._tr[("irq_entry", e)] = got
            self._tr[("irq_set",)] = frozenset(env.irq_values)
            self._tr[("irq_wild",)] = env.irq_wild
        st = (got or base).copy()
        st.flags["i"] = d.const(1, 1)
        st.a = st.x = st.y = d.top()
        pushed = self._irq_pushed(e)
        st.sp = d.top() if pushed is None else sp_below(st.sp, pushed)
        ranges: dict[int, frozenset[int]] = env.ranges
        if self._tr is not None:
            self._tr[("ranges",)] = tuple(sorted(ranges.items()))
        for c in sorted(env.irq_values):
            _kind, val = env.volatile(c)
            now = _within(st.cell(c, env), ranges.get(c))
            if not now.is_top:  # a cell that already reads as unknown needs no entry
                st.mem[c] = d.top() if val.is_top else _within(d.join(now, val), ranges.get(c))
        env.wild_store(st)
        return self._port_clamp(st)

    def _irq_pushed(self, e: int) -> int | None:
        """The bytes pushed between the interrupted code and handler `e`'s first instruction:
        3 (PC and status) through a hardware vector or the KERNAL's NMI stub (`$0318`), 6
        through `$0314`/`$0316` (the KERNAL's stub pushes A, X and Y too). None when its
        vectors disagree or none is known: the handler's SP is then unknown."""
        cells: dict[int, frozenset[int]] = getattr(self, "handler_cells", {})
        got = {6 if c in (0x0314, 0x0316) else 3 for c in cells.get(e, frozenset())}
        v = got.pop() if len(got) == 1 else None
        if self._tr is not None:
            self._tr[("irq_pushed", e)] = v
        return v

    def _port_clamp(self, st: AState) -> AState:
        """`st` (changed in place) with the port within the values the program stores there.
        An entry is joined from last round's states, which this round's states feed: a value a
        since-dropped store once put there (junk walked for one round) would circle for ever."""
        universe = getattr(self, "port_values", None) or {}
        if self._tr is not None:
            self._tr[("port",)] = self.port_key()
        for c, u in universe.items():
            if c in st.mem and st.mem[c] != u and d.leq(u, st.mem[c]):
                st.mem[c] = u
        return st

    def _irq_cells(self, view: StoreView) -> set[int]:
        """Cells written by any routine reachable from an interrupt handler. Mainline code reads
        them as unknown unless I is known set (interrupt volatility)."""
        rs = {parse_hex(r.data["entry"]): r for r in view.of("routine")}
        work = [e for e, r in rs.items() if r.data["kind"] == "handler"]
        seen: set[int] = set()
        while work:
            e = work.pop()
            if e in seen or e not in rs:
                continue
            seen.add(e)
            work += [parse_hex(c) for c in rs[e].data["calls"] + rs[e].data["tail_calls"]]
        blocks = {b.data["start"]: b for b in view.of("block")}
        prev: dict[int, AState] = view.artifact("oracle") or {}
        code: set[int] = set()  # the bytes of walked instructions
        for r in view.of("ins"):
            at = parse_hex(r.data["addr"])
            code.update(range(at, at + int(r.data.get("len", 1))))
        out: set[int] = set()
        for e in seen:
            for b in rs[e].data["blocks"] + rs[e].data["shared"]:
                for a in blocks[b].data["ins"] if b in blocks else []:
                    got = self._writes_of(parse_hex(a))
                    # An indexed store with no state yet could reach 256 cells. This is a first
                    # guess (the model replaces it next round), and taking instruction bytes
                    # among them as interrupt-written makes every operand unknown, the handler's
                    # own loop bound too: the guess would keep itself true. A store that does
                    # patch code shows in the model once the handler's states are known.
                    out |= got - code if len(got) > 1 and parse_hex(a) not in prev else got
        # I/O registers count like RAM: a register that reads back what was written (the KB's
        # read model) is stale in mainline code when a handler writes it (a sprite multiplexer
        # moving `$D00A`). The processor port is not volatile: a handler that banks restores $01
        # before it returns (assumed, as every C64 handler must, or the interrupted code would
        # run under the wrong ROMs); without this, a handler that restarts the program (NMI to
        # the main loop) makes the banking unknown everywhere.
        return out - {0x00, 0x01}

    def _guess(self, src: int, dst: int) -> bool:
        """`src` hands its state to `dst` and only `src` is a guess (`inflow`)."""
        v = guess_into_proven(self.inferred_ins, src, dst)
        if self._tr is not None:
            self._tr[("guess", src, dst)] = v
        return v

    def _resume(self, site: int, nxt: int) -> int:
        """Where a call resumes: after the inline arguments its callee reads, when it has any."""
        v: int = getattr(self, "resume", {}).get(site, nxt)
        if self._tr is not None:
            self._tr[("resume", site)] = v
        return v

    def _step(self, st: AState, ins: Instruction, env: Env) -> interp.Step:
        """`interp.step`, and at a patched opcode with every stored value known, the step of
        each other decode too (`opcode_variants`)."""
        v = getattr(self, "variants", {}).get(ins.addr)
        tr = getattr(self, "_tr", None)
        if tr is not None:
            tr[("variants", ins.addr)] = v
        step = interp.step(st, ins, env)
        if v is None:
            return step
        own = self.img.read(ins.addr)  # type: ignore[attr-defined]
        succs, writes = list(step.succs), list(step.writes)
        for op in v.stored:
            if op != own:
                got = interp.step(st, opcode_variants.decode_as(self.img, ins, op), env)  # type: ignore[attr-defined]
                succs += got.succs
                writes += got.writes
        return interp.Step(succs, writes)

    def _above(self, target: int | None) -> tuple[bool, bool]:
        """Whether a call to `target` returns to the caller's caller (an exit `above`, `frames`)
        and whether it comes back after the call (any other way out, or none known)."""
        kinds = exit_kinds(getattr(self, "routines", {}), target)
        tr = getattr(self, "_tr", None)
        if tr is not None:
            tr[("above", target)] = kinds
        return "above" in kinds, not kinds or bool(set(kinds) - {"above"})

    def _unwinds(self, target: int | None) -> bool:
        s = getattr(self, "summaries", {}).get(target)
        return bool(s is not None and s.unwinds)

    def _handler_root(self, e: int) -> bool:
        """A handler's root routine that nothing calls: entered only by its interrupt."""
        routines: dict[int, Any] = getattr(self, "routines", {})
        calls: dict[int, set[int]] = getattr(self, "call_sites", {})
        kind = routines[e].data["kind"] if e in routines else None
        called = frozenset(calls.get(e, set()))
        if self._tr is not None:
            self._tr[("kind", e)] = kind
            self._tr[("call_sites", e)] = called
        return kind == "handler" and not called

    def _kernal_tail(self, e: int, target: int | None, env: Env) -> bool:
        """A handler root leaving by a jump into the KERNAL (`$EA31`, `$EA81`, `$FEBC`): for
        its summary that is where it returns, so the summary can say which cells and registers
        it preserves."""
        if target is None or target < 0xE000 or env is not getattr(self, "senv", None):
            return False
        return self._handler_root(e) and target not in getattr(self, "routines", {})

    def _writes_of(self, a: int) -> set[int]:
        prev: dict[int, AState] = self.view.artifact("oracle") or {}
        return writes_of(self._ins(a), prev.get(a))

    def _port_values(self, stores: dict[int, list[tuple[AV, AV, AState]]]) -> dict[int, AV]:
        out = {c: d.const(self.seed_cells.get(c, 0x37 if c else 0x2F)) for c in (0, 1)}
        inferred: set[int] = getattr(self, "inferred_ins", set())  # set before the sweeps
        for site, lst in stores.items():
            if site in inferred:
                continue  # junk decoded from data must not unsettle the port for proven code
            for addr, value, _post in lst:
                m = addr.members(256)
                if m is None and unbounded(addr):
                    # an unknown address reaches the port where its reach holds it
                    r = self.env.reach(site, addr)
                    m = frozenset(c for c in (0, 1) if holds(r, c))
                elif m is None or len(m) > 1:
                    # a store that sweeps a range does not (`Env.sweep_spares_port`)
                    continue
                for c in (0, 1):
                    if c in m:
                        out[c] = d.join(out[c], value)
        return {c: (d.top() if v.kind == "sym" else v) for c, v in out.items()}

    def _flag_d(self, runs: Iterable[Mapping[int, AState]]) -> AV:
        """Every value the program gives the D flag: what it starts as, a `CLD` or `SED`, and
        bit 3 of a status byte of known value that a `PLP` or `RTI` pulls in `runs` (states per
        instruction). A pulled byte nothing knows is taken to be a status the program or an
        interrupt pushed, which holds a D from these; guessed code gives none, as for the
        port. Where a state does not know D, it is one of these (`AMachine.decimal`)."""
        seed = self.seed_flags.get("d")
        out = d.top(1) if seed is None else d.const(seed, 1)
        sites = {
            a: mn
            for a in sorted(self.ins_addrs.keys() - getattr(self, "inferred_ins", set()))
            if (mn := self.ins_at(a).mnemonic) in ("sed", "cld", "plp", "rti")
        }
        pulls = [a for a, mn in sites.items() if mn in ("plp", "rti")]
        for mn in set(sites.values()) & {"sed", "cld"}:
            out = d.join(out, d.const(int(mn == "sed"), 1))
        for run in runs if pulls else ():
            for a in pulls:
                st = run.get(a)
                if st is None or not st.stack:
                    continue
                v = st.stack[-1]
                both = kept.held(v)
                if both is not None:
                    v = both[0]
                elif v.kind in ("set", "tnum"):
                    (v,) = d.ABSTRACT.lift(lambda p: (p >> 3 & 1,), (v,), (1,))
                else:
                    continue
                if v.kind != "sym":  # (the entry's D, in a summary, is one of these already)
                    out = d.join(out, v)
        return out

    def _universes_settled(self, outs: Mapping[int, Any]) -> bool:
        """The port's values and D's with what this sweep's runs give them: True when that
        adds nothing. The sets also hold values carried from the previous round, so the new
        ones may be smaller but never larger."""
        got = self._port_values({a: lst for out in outs.values() for a, lst in out.stores.items()})
        flag = self._flag_d(out.pre for out in outs.values())
        if all(d.leq(got[c], self.port_values[c]) for c in (0, 1)) and d.leq(flag, self.flag_d):
            return True
        self.port_values = {c: d.join(got[c], self.port_values[c]) for c in (0, 1)}
        self.flag_d = d.join(flag, self.flag_d)
        return False

    def _unknown_exit(self, st: AState, env: Env) -> AState:
        """After a transfer to code nothing knows: registers, flags and memory unknown, except
        what a havoc never touches (the port, I/O, the system vectors)."""
        out = st.copy()
        out.a = out.x = out.y = d.top()
        out.flags = {f: d.top(1) for f in FLAGS}
        out.mem.update(dict.fromkeys(env.unguarded(out.mem.keys()), d.top()))
        out.havoc, out.weak = True, ()
        if self._called is not None:
            self._called.add(None)  # (a summary run notes it: its havoc reaches every cell)
        return out

    def _unknown_state(self) -> AState:
        st = AState()
        st.mem = dict(self.port_values) if getattr(self, "port_values", None) else {}
        if self._tr is not None:
            self._tr[("port",)] = self.port_key()
        return st

    def port_key(self) -> tuple[tuple[int, AV], ...]:
        return tuple(sorted((getattr(self, "port_values", None) or {}).items()))

    def _widen(self, old: AState, new: AState, env: Env) -> tuple[AState, tuple[Lost, ...]]:
        """`new` with every register, flag and cell that still differs from `old` given up,
        and what was given up: (name, the value before this visit, the value this visit made
        it, what it is taken as from here on)."""
        w = new.copy()
        if self._tr is not None:
            self._tr[("port",)] = self.port_key()
        lost: list[Lost] = []
        # the port only ever holds the seed value or a value the program stores there: widen it
        # to that universe (finite, so widening still ends), never to unknown, or every banking
        # question after a loop head (a main loop restarted by `JMP`) loses its answer
        universe = getattr(self, "port_values", None) or {}
        for r in ("a", "x", "y", "sp"):
            if getattr(old, r) != getattr(new, r):
                setattr(w, r, d.top())
                lost.append((r.upper(), str(getattr(old, r)), str(getattr(new, r)), "?"))
        for f in FLAGS:
            if old.flags[f] != new.flags[f]:
                w.flags[f] = d.top(1)
                lost.append((f.upper(), str(old.flags[f]), str(new.flags[f]), "?"))
        # (only cells whose two values are not one object can differ: few of hundreds)
        nm = new.mem
        for k in list(compress(nm, map(is_not, nm.values(), map(old.mem.get, nm)))):
            was = old.cell(k, env)
            if was != nm[k]:
                u = universe.get(k) if k in (0, 1) else None
                w.mem[k] = d.join(new.mem[k], u) if u is not None and not u.is_top else d.top()
                lost.append((f"${k:04X}", str(was), str(nm[k]), str(w.mem[k])))
        if old.stack != new.stack:
            w.stack = None
            lost.append(("stack", _depth(old.stack), _depth(new.stack), "?"))
        return w, tuple(lost)


def _depth(stack: tuple[AV, ...] | None) -> str:
    return "?" if stack is None else str(len(stack))

"""One walk of a callee from one calling context, with the oracle's own step.

The oracle (`state_propagation`) joins every calling context at each instruction; it keeps the
state at each call site per context (`entry_state`) and leaves the `AState` objects, its
summaries and the inputs of its run loop as the artifact `oracle_calls`, with its environment
as `oracle_env`. A walk here runs a callee again from one of those states:
- each instruction through `cpu.interp.step` under the oracle's environment, and the jumps
  into the callee's code from other routines with the oracle's states at their sites;
- a branch arm narrowed by `state.refine` as the oracle does, a patched branch's extra targets
  taken, an interrupt's lost registers taken (`helpers._interrupted`) unless told not to;
- a call through `summaries.after_call`, the function the oracle applies at its own calls;
  a tail call (a jump or fall-through into another routine) is followed into that routine,
  since the call goes on there;
- no widening: the walk stops after `MAX_VISITS` instruction visits and says it was capped.

It imports nothing from `propagation.py`, and writes nothing back: the analysis is unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.base import StoreView
from rc64.analyze.state.helpers import PropagationHelpers, rom_call
from rc64.analyze.state.kernal_effects import kernal_writes
from rc64.analyze.state.refine import refine
from rc64.analyze.state.summaries import Summary, after_call
from rc64.analyze.state.worklist import Worklist
from rc64.analyze.util import decoder, image, parse_hex
from rc64.cpu import domain_abstract as d
from rc64.cpu import interp, semantics
from rc64.cpu.decode import Instruction, decode
from rc64.cpu.domain_abstract import AV
from rc64.cpu.state import AMachine, AState, Env

MAX_VISITS = 2000  # instruction visits in one walk
MAX_ADDRS = 16  # addresses listed for one read (more: a count)
INDEXED = ("abx", "aby", "zpx", "zpy", "izx", "izy")
LEAVES = (interp.INDIRECT, interp.RTS_DISPATCH)


@dataclass
class Walk:
    states: dict[int, AState] = field(default_factory=dict)  # joined, before each instruction
    visits: int = 0
    capped: bool = False
    partial: str | None = None  # why some path was not followed to its end


class CallWalker:
    """The oracle's run inputs for walks of single callees; `ok` is False when the oracle left
    none (a finish stage run without the analysis stage in the same process)."""

    def __init__(self, view: StoreView) -> None:
        calls: dict[str, Any] | None = view.artifact("oracle_calls")
        self.env: Env | None = view.artifact("oracle_env")
        self.ok = calls is not None and self.env is not None
        calls = calls or {}
        self.contexts: dict[int, dict[tuple[int, ...], AState]] = calls.get("contexts", {})
        self.summaries: dict[int, Summary] = calls.get("summaries", {})
        self.members: dict[int, set[int]] = calls.get("members", {})
        self.irq_lost: dict[str, tuple[str, ...]] = calls.get("irq_lost", {})
        self.branch_targets: dict[int, set[int | None]] = calls.get("branch_targets", {})
        self.patched_calls: dict[int, list[int]] = calls.get("patched_calls", {})
        self.resume: dict[int, int] = calls.get("resume", {})
        self.setter: dict[int, int] = calls.get("setter", {})
        self.foreign_in: dict[int, list[tuple[int, int]]] = calls.get("foreign_in", {})
        self.jump_states: dict[int, AState] = calls.get("jump_states", {})
        self.port_values: dict[int, AV] = calls.get("port_values", {}) or {}
        self.oracle: dict[int, AState] = view.artifact("oracle") or {}
        self.stack_min = {
            parse_hex(r.data["entry"]): int(r.data.get("stack_min", 0)) for r in view.of("routine")
        }
        self.inferred = {
            parse_hex(i.data["addr"]) for i in view.of("ins") if i.authority == "inferred"
        }
        self.relocated = {
            parse_hex(i.data["addr"]): parse_hex(i.data["stored_at"])
            for i in view.of("ins")
            if i.data.get("stored_at")
        }
        self.img = image(view) if self.ok else None
        self.dec = decoder(view) if self.ok else None
        self._ins: dict[int, Instruction] = {}

    def ins_at(self, a: int) -> Instruction:
        got = self._ins.get(a)
        if got is None:
            if a in self.relocated:
                src, img = self.relocated[a], self.img
                assert img is not None
                got = decode(lambda x: img.read((x - a + src) & 0xFFFF), a)
            else:
                assert self.dec is not None
                got = self.dec.at(a)
            self._ins[a] = got
        return got

    # ---- calls --------------------------------------------------------------------------------

    def after(self, st: AState, target: int) -> AState | None:
        """The state after a call to `target` returns, as the oracle has it."""
        env = self.env
        assert env is not None
        s = self.summaries.get(target)
        if target in self.stack_min:
            # (the oracle's port rule: a RAM routine under a ROM is the callee only where the
            # port may map RAM there)
            how = rom_call(st, target, env, target in self.inferred)
            rom = kernal_writes(self._rom(st), st, target, env)
            if how == "only":
                return rom
            got = after_call(st, s, env, self.stack_min[target] < 0)
            if how == "no":
                return got
            return rom if got is None else got.join(rom, env)
        out = st.copy()
        out.flags = Summary.flags_after(s, st)
        out.a = out.x = out.y = d.top()
        return kernal_writes(out, st, target, env)

    @staticmethod
    def _rom(st: AState) -> AState:
        """After a ROM call: registers and flags but D and I unknown, memory kept (as the
        oracle's `_after_call` without a routine)."""
        out = st.copy()
        out.flags = Summary.flags_after(None, st)
        out.a = out.x = out.y = d.top()
        return out

    # ---- the walk -----------------------------------------------------------------------------

    def walk(self, e: int, entry: AState, interrupts: bool = True) -> Walk:
        env = self.env
        assert env is not None
        members = set(self.members.get(e, ()))  # (grows by the routines it tail-calls)
        out = Walk()
        work = Worklist(sorted(members), env)
        work.push(e, entry.tracked())  # (as the oracle: its states note their writes)
        # Jumps into the routine's code from other routines (a tail-called routine that jumps
        # back into a loop here, a shared tail): their states, as the oracle takes them, and
        # also a guess's (the oracle only adds what a guess knows; a path is wider, so sound)
        for t, src in self.foreign_in.get(e, []):
            js = self.jump_states.get(src) or self.oracle.get(src)
            if js is None:
                js = AState()
                js.mem = dict(self.port_values)
            js = js.copy()
            js.stack = entry.stack
            work.push(t, js)
        irq = self.irq_lost if interrupts else {}
        while work:
            a, st = work.pop()
            if a not in members:
                continue
            if irq:
                st = PropagationHelpers._interrupted(st, irq)
            old = out.states.get(a)
            if old is not None:
                if st.leq(old, env):
                    continue
                st = old.join(st, env)
            if out.visits >= MAX_VISITS:
                out.capped = True
                break
            out.visits += 1
            out.states[a] = st
            ins = self.ins_at(a)
            for sc in interp.step(st, ins, env).succs:
                self._follow(a, ins, sc, members, work, out)
        return out

    def _follow(
        self,
        a: int,
        ins: Instruction,
        sc: interp.Succ,
        members: set[int],
        work: Worklist,
        out: Walk,
    ) -> None:
        if sc.kind in (interp.NEXT, interp.JUMP):
            t = sc.target
            if t is not None and t not in members and t in self.members:
                # a tail call: the call goes on in that routine, which may jump back into
                # this one's code, so the walk follows it (its reads are this call's too)
                members.update(self.members[t])
            if t is not None and t in members:
                work.push(t, sc.state)
            return  # (a jump out of the routines walked: the walk ends there)
        if sc.kind == interp.BRANCH:
            prev = self.setter.get(a)
            got = refine(
                self.ins_at(prev) if prev is not None else None, ins, sc.state, bool(sc.taken)
            )
            if got is None:
                return  # no register value takes this arm
            extra = self.branch_targets.get(a, set()) if sc.taken else set()
            if None in extra:
                out.partial = out.partial or "patched branch"
            for t in sorted(x for x in extra if x is not None and x != sc.target):
                work.push(t, got.copy())
            if sc.target is not None:
                work.push(sc.target, got)
            return
        if sc.kind == interp.CALL:
            nxt: AState | None = None
            for t in self.patched_calls.get(a) or [sc.target or 0]:
                got = self.after(sc.state, t)
                if got is not None:
                    nxt = got if nxt is None else nxt.join(got, self.env)  # type: ignore[arg-type]
            back = self.resume.get(a, ins.next)
            if nxt is not None and back in members:
                work.push(back, nxt)
            return
        if sc.kind in LEAVES:
            out.partial = out.partial or "indirect"

    # ---- reads --------------------------------------------------------------------------------

    def machine(self, st: AState, site: int) -> AMachine:
        assert self.env is not None
        m = AMachine(st.fork(), self.env, shared=True)
        m.site = site
        return m

    def read_at(self, st: AState, site: int, addr: int) -> AV:
        """The byte a read at `site` gets from `addr` in state `st` (the oracle's read model)."""
        return self.machine(st, site).read(d.const(addr, 16))

    def as_loaded(self, addr: int, now: AV) -> AV | None:
        """The byte at `addr` as loaded, when no store the program lists writes it and `now`
        (its value in a state) allows it: what it holds unless a store to an unknown address
        landed there. None otherwise."""
        env: Any = self.env
        if addr in getattr(env, "written", ()) or not hasattr(env, "initial"):
            return None
        init: AV | None = env.initial(addr)
        if init is None or not init.is_const or not now.contains(init.const or 0):
            return None
        return init

    def address(self, st: AState, ins: Instruction) -> tuple[AV, AV | None]:
        """An indexed or indirect read's effective address, and an indirect read's pointer."""
        m = self.machine(st, ins.addr)
        ea = semantics.effective_address(m, ins)
        if ins.mode == "izy":
            return ea, semantics.read16_zp(m, m.operand(ins.addr + 1, 1, ins.operand or 0))
        if ins.mode == "izx":
            return ea, ea
        return ea, None

    def block_regs(self, block: list[int], site: int) -> AState | None:
        """The state at `site` from its block's first instruction (the oracle's state there),
        stepped without the interrupt rule: what the code as written leaves in the registers
        when no interrupt changes them. None when the block does not run straight
        to `site`."""
        if not block or block[0] not in self.oracle or site not in block:
            return None
        st = self.oracle[block[0]]
        assert self.env is not None
        for a in block[: block.index(site)]:
            succs = interp.step(st, self.ins_at(a), self.env).succs
            if len(succs) != 1 or succs[0].kind != interp.NEXT:
                return None
            st = succs[0].state
        return st

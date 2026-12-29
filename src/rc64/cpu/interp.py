"""One abstract step: one instruction and one state in, the successor states out.

No fixpoint and no CFG here. Calls, returns and indirect transfers are reported to the caller
(`analyze/state/propagation.py`), which applies callee summaries and follows vector targets.
"""

from __future__ import annotations

from dataclasses import dataclass

from rc64.cpu import alu, kept, semantics
from rc64.cpu import domain_abstract as d
from rc64.cpu.decode import Instruction
from rc64.cpu.domain_abstract import AV
from rc64.cpu.state import AMachine, AState, Env

# Successor kinds
NEXT, BRANCH, JUMP, CALL, RETURN, RTI, INDIRECT, RTS_DISPATCH, BRK, JAM = (
    "next",
    "branch",
    "jump",
    "call",
    "return",
    "rti",
    "indirect",
    "rts_dispatch",
    "brk",
    "jam",
)


@dataclass
class Succ:
    kind: str
    state: AState
    target: int | None = None  # a known successor address
    value: AV | None = None  # an indirect target set (16-bit)
    taken: bool | None = None  # branches: True for the taken arm


@dataclass
class Step:
    succs: list[Succ]
    writes: list[tuple[AV, AV]]  # (address, value) stored by the instruction


def step(state: AState, ins: Instruction, env: Env) -> Step:
    st = state.fork()  # (the memory is copied when the instruction first writes it)
    m = AMachine(st, env, shared=True)
    m.site = ins.addr
    mn = ins.mnemonic
    if ins.info.jam:
        return Step([Succ(JAM, st)], [])
    if mn == "jsr":
        return Step([Succ(CALL, st, target=ins.operand)], [])
    if mn == "rts":
        if st.stack is not None and len(st.stack) >= 2:
            lo = m.pull()
            hi = m.pull()
            (w,) = m.dom.lift(alu.f_word, (lo, hi), (16,))
            (t,) = m.dom.lift(alu.f_add16, (w, d.const(1, 16)), (16,))
            if t.members(256) is not None:
                return Step([Succ(RTS_DISPATCH, st, value=t)], [])
            # Unknown words pushed back: the routine re-pushed the return address it pulled
            # (stack parameters, inline arguments). That is a return, not a dispatch.
            return Step([Succ(RETURN, st)], [])
        return Step([Succ(RETURN, st)], [])
    if mn == "rti":
        if st.stack is not None and len(st.stack) >= 3:
            # status and address pushed by the routine itself (`PHA / PHA / PHP / RTI`): a
            # jump to the pushed word (no +1, unlike `RTS`)
            semantics.EXEC["plp"](m, ins)
            lo = m.pull()
            hi = m.pull()
            (w,) = m.dom.lift(alu.f_word, (lo, hi), (16,))
            if w.members(256) is not None:
                return Step([Succ(RTS_DISPATCH, st, value=w)], [])
        return Step([Succ(RTI, st)], [])
    if mn == "brk":
        return Step([Succ(BRK, st)], [])
    # (a summary run's D and I go through `PHP` ... `PLP` as they are: `cpu.kept`)
    back = kept.held(st.stack[-1]) if mn == "plp" and st.stack else None
    ctl = semantics.execute(m, ins)
    if back is not None:
        st.flags["d"], st.flags["i"] = back
    elif mn == "php" and st.stack and (p := kept.pushed(st.flags)) is not None:
        st.stack = (*st.stack[:-1], p)
    if isinstance(ctl, semantics.Branch):
        out = []
        for taken_bit in sorted(m.dom.truth(ctl.taken)):
            s2 = st.fork()
            s2.flags[ctl.flag] = d.const(int(taken_bit), 1)
            taken = int(taken_bit) == ctl.want
            out.append(Succ(BRANCH, s2, target=ctl.target if taken else ins.next, taken=taken))
        return Step(out, m.writes)
    if isinstance(ctl, semantics.Jump):
        t = ctl.target
        if t.is_const and ins.mode == "abs":
            return Step([Succ(JUMP, st, target=t.const)], m.writes)
        return Step([Succ(INDIRECT, st, value=t)], m.writes)
    return Step([Succ(NEXT, st, target=ins.next)], m.writes)

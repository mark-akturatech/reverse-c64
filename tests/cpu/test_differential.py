"""Soundness: the abstract interpreter's value always contains the concrete core's value.

Random straight-line programs (branches with offset 0 so both arms continue) run from a random
concrete state under the core, and from an abstraction of that state under the abstract step.
After every instruction each register, flag and tracked cell of the concrete run must be a
member of the abstract value. Memory operands stay in $10-$1F and $0300-$031F so the tracked
cells are the ones touched; indirect modes may reach anywhere, which exercises havoc.
"""

from __future__ import annotations

import os
import random
from statistics import mean

from rc64.cpu import domain_abstract as d
from rc64.cpu import interp, opcodes
from rc64.cpu.core import Core
from rc64.cpu.decode import decode
from rc64.cpu.state import FLAGS, AState, Env

ZP = range(0x10, 0x20)
ABS = range(0x0300, 0x0320)
CODE = 0xC000
SKIP = {"jsr", "rts", "rti", "brk", "jmp", "jam"}
ALLOWED = [o for o in opcodes.table() if o.mnemonic not in SKIP and not o.jam]


class TestEnv(Env):
    havoc_protects = False
    sweep_spares_port = False

    def is_io(self, addr: int) -> bool:
        return False


def abstraction(rng: random.Random, c: int, width: int = 8) -> d.AV:
    full = (1 << width) - 1
    kind = rng.randrange(4)
    if kind == 0:
        return d.const(c, width)
    if kind == 1:
        return d.of({c, *(rng.randrange(full + 1) for _ in range(rng.randrange(1, 7)))}, width)
    if kind == 2:
        m = rng.randrange(full + 1)
        return d.tnum(c & ~m, m, width)
    return d.top(width)


def program(rng: random.Random, n: int) -> bytes:
    out = bytearray()
    for _ in range(n):
        o = rng.choice(ALLOWED)
        out.append(o.opcode)
        if o.mode == "rel":
            out.append(0)
        elif o.mode in ("zp", "zpx", "zpy", "izx", "izy"):
            out.append(rng.choice(ZP))
        elif o.length == 3:
            a = rng.choice(ABS)
            out += bytes([a & 0xFF, a >> 8])
        elif o.length == 2:
            out.append(rng.randrange(256))
    return bytes(out)


def run_one(rng: random.Random, sizes: list[int]) -> str | None:
    code = program(rng, rng.randrange(1, 33))
    core = Core()
    for a in [*ZP, *ABS]:
        core.mem[a] = rng.randrange(256)
    core.mem[CODE : CODE + len(code)] = code
    core.a, core.x, core.y, core.sp = (rng.randrange(256) for _ in range(4))
    core.p = rng.randrange(256)
    core.pc = CODE
    st = AState(stack=None)
    st.a, st.x, st.y = (abstraction(rng, v) for v in (core.a, core.x, core.y))
    st.sp = abstraction(rng, core.sp)
    st.flags = {f: abstraction(rng, core.flags[f], 1) for f in FLAGS}
    st.mem = {a: abstraction(rng, core.mem[a]) for a in [*ZP, *ABS]}
    env = TestEnv()
    pc = CODE
    while CODE <= pc < CODE + len(code):
        ins = decode(lambda a: code[a - CODE] if CODE <= a < CODE + len(code) else 0, pc)
        if core.fetch().raw != ins.raw:
            return None  # the program overwrote itself; the static decode no longer applies
        taken_now = None
        if ins.info.is_branch:
            from rc64.cpu.semantics import BRANCH_FLAG

            flag, want = BRANCH_FLAG[ins.mnemonic]
            taken_now = core.flags[flag] == want
        core.step()
        res = interp.step(st, ins, env)
        nxt = [s for s in res.succs if taken_now is None or s.taken == taken_now]
        if not nxt:
            return f"${pc:04X} {ins.mnemonic}: no abstract arm for taken={taken_now}"
        st = nxt[0].state
        at = f"${pc:04X} {ins.mnemonic} {ins.mode}"
        for r in ("a", "x", "y", "sp"):
            if not getattr(st, r).contains(getattr(core, r)):
                return f"{at}: {r}={getattr(core, r):#04x} not in {getattr(st, r)}"
        for f in FLAGS:
            if not st.flags[f].contains(core.flags[f]):
                return f"{at}: flag {f}={core.flags[f]} not in {st.flags[f]}"
        for a in st.mem:
            if not st.cell(a, env).contains(core.mem[a]):
                return f"{at}: mem[{a:#06x}]={core.mem[a]:#04x} not in {st.cell(a, env)}"
        for v in (st.a, st.x, st.y):
            m = v.members(256)
            sizes.append(len(m) if m is not None else 256)
        pc = core.pc
    return None


def test_abstract_contains_concrete() -> None:
    n = 2000 if os.environ.get("HYPOTHESIS_PROFILE") == "check" else 300
    rng = random.Random(1234)
    sizes: list[int] = []
    failures = [f for f in (run_one(rng, sizes) for _ in range(n)) if f]
    print(f"\ndifferential: {n} programs, mean abstract register set size {mean(sizes):.1f}")
    assert not failures, failures[:5]

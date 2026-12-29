"""The `loops` pass: natural loops per routine and the exact index range of every indexed access
inside one.

Dominators are Cooper-Harvey-Kennedy over reverse postorder; a back edge is `s -> t` with `t`
dominating `s`, and the body is everything that reaches `s` without passing `t`. A retreating
edge that is not a back edge makes the loop irreducible: it is recorded and gets no induction.

Induction: a loop whose only writes to X (or Y) are `INX`/`DEX` (`INY`/`DEY`) in one block, whose
exit test is a conditional branch on the flags of that step or of a `CPX/CPY #n` on the same
register, and whose register value on entry is a small known set (from the oracle at the
pre-header). The counter is then run concretely against the test, which gives the values each
instruction of the body sees: no pattern table of loop shapes, so `DEX/BPL`, `DEX/BNE` with
`table-1`, `INX/CPX/BNE`, `CPX/BCC` and a test at the top all fall out of the same simulation.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.util import decoder, hx, parse_hex, runs
from rc64.cpu import interp
from rc64.cpu.decode import Instruction
from rc64.cpu.state import AState, Env
from rc64.store.records import Record

WRITERS = {
    "x": {"ldx", "tax", "tsx", "inx", "dex", "lax", "las", "sbx", "axs", "lxa"},
    "y": {"ldy", "tay", "iny", "dey"},
}
STEP = {"x": {"inx": 1, "dex": -1}, "y": {"iny": 1, "dey": -1}}
COMPARE = {"x": "cpx", "y": "cpy"}
CONTINUE_ON = {  # branch mnemonic -> (flag, value that takes the branch)
    "bne": ("z", 0),
    "beq": ("z", 1),
    "bpl": ("n", 0),
    "bmi": ("n", 1),
    "bcc": ("c", 0),
    "bcs": ("c", 1),
}
MAX_INIT = 8
A_WRITERS = {"lda", "pla", "adc", "sbc", "and", "ora", "eor", "lsr", "rol", "ror", "lax", "las",
             "asl", "txa", "tya", "xaa", "anc", "alr", "arr"}  # fmt: skip


def dominators(entry: str, succ: dict[str, list[str]]) -> tuple[dict[str, str], list[str]]:
    """Immediate dominators (entry maps to itself) and the reverse postorder."""
    order: list[str] = []
    seen = {entry}
    stack: list[tuple[str, int]] = [(entry, 0)]
    while stack:
        n, i = stack.pop()
        nxt = succ.get(n, [])
        if i < len(nxt):
            stack.append((n, i + 1))
            m = nxt[i]
            if m not in seen:
                seen.add(m)
                stack.append((m, 0))
        else:
            order.append(n)
    rpo = list(reversed(order))
    index = {n: i for i, n in enumerate(rpo)}
    preds: dict[str, list[str]] = {n: [] for n in rpo}
    for n in rpo:
        for m in succ.get(n, []):
            if m in preds:
                preds[m].append(n)
    idom: dict[str, str] = {entry: entry}

    def intersect(a: str, b: str) -> str:
        while a != b:
            while index[a] > index[b]:
                a = idom[a]
            while index[b] > index[a]:
                b = idom[b]
        return a

    changed = True
    while changed:
        changed = False
        for n in rpo[1:]:
            ps = [p for p in preds[n] if p in idom]
            if not ps:
                continue
            new = ps[0]
            for p in ps[1:]:
                new = intersect(p, new)
            if idom.get(n) != new:
                idom[n] = new
                changed = True
    return idom, rpo


def dominates(idom: dict[str, str], a: str, b: str) -> bool:
    while True:
        if a == b:
            return True
        up = idom.get(b)
        if up is None or up == b:
            return False
        b = up


class Loops(Pass):
    name = "loops"
    needs = frozenset({"block", "routine", "xref", "state"})
    produces = frozenset({"loop", "index_range"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        self.dec = decoder(view)
        self.oracle: dict[int, AState] = view.artifact("oracle") or {}
        self.env: Env = view.artifact("oracle_env") or Env()
        self.blocks = {b.data["start"]: b for b in view.of("block")}
        self.block_of = {parse_hex(a): s for s, b in self.blocks.items() for a in b.data["ins"]}
        self.routine_of: dict[str, str] = {r.data["entry"]: r.id for r in view.of("routine")}
        summaries = {s.data["routine"]: s for s in view.of("summary")}
        self.preserves: dict[int, set[str]] = {}
        for r in view.of("routine"):
            s = summaries.get(r.id)
            regs = s.data.get("regs", {}) if s is not None else {}
            self.preserves[parse_hex(r.data["entry"])] = {
                k.lower() for k, v in regs.items() if v == "preserves"
            }
        xrefs = {parse_hex(x.data["site"]): x for x in view.of("xref")}
        best: dict[int, tuple[int, Record, dict[str, Any]]] = {}  # site -> (body size, loop, range)
        for r in view.of("routine"):
            for rec, sites in self._routine(r, xrefs):
                yield rec
                n = len(rec.data["blocks"])
                for site, info in sites.items():
                    old = best.get(site)
                    if old is None or n < old[0]:
                        best[site] = (n, rec, info)
        for site, (_n, lp, info) in sorted(best.items()):
            yield self.rec(
                "index_range",
                f"index_range:{hx(site)}",
                "derived",
                {
                    "site": hx(site),
                    "reg": info["reg"],
                    "values": [[s, e - 1] for s, e in runs(info["values"])],
                    "count": len(info["values"]),
                    "loop": lp.id,
                },
                [lp.id, xrefs[site].id],
            )

    # ---- one routine --------------------------------------------------------------------------

    def _routine(
        self, r: Record, xrefs: dict[int, Record]
    ) -> Iterable[tuple[Record, dict[int, dict[str, Any]]]]:
        names = [b for b in r.data["blocks"] + r.data["shared"] if b in self.blocks]
        own = set(names)
        succ: dict[str, list[str]] = {}
        for b in names:
            succ[b] = [s for s, kind in self.blocks[b].data["succ"] if kind != "call" and s in own]
        entry = r.data["entry"]
        if entry not in own:
            return
        idom, rpo = dominators(entry, succ)
        index = {n: i for i, n in enumerate(rpo)}
        heads: dict[str, list[str]] = {}
        irreducible: set[str] = set()
        for s in rpo:
            for t in succ.get(s, []):
                if t not in index or index[t] > index[s]:
                    continue
                if dominates(idom, t, s):
                    heads.setdefault(t, []).append(s)
                else:
                    irreducible.add(t)
        preds: dict[str, list[str]] = {}
        for s, ts in succ.items():
            for t in ts:
                preds.setdefault(t, []).append(s)
        for h in sorted(heads, key=parse_hex):
            body = {h}
            stack = list(heads[h])
            while stack:
                n = stack.pop()
                if n not in body:
                    body.add(n)
                    stack.extend(p for p in preds.get(n, []) if p in index)
            exits = sorted(
                {t[0] for b in body for t in self.blocks[b].data["succ"] if t[0] not in body},
                key=parse_hex,
            )
            lp: dict[str, Any] = {
                "header": h,
                "routine": r.id,
                "latches": sorted(heads[h], key=parse_hex),
                "blocks": sorted(body, key=parse_hex),
                "exits": exits,
                "irreducible": h in irreducible,
            }
            sites: dict[int, dict[str, Any]] = {}
            if h not in irreducible:
                for reg in ("x", "y"):
                    ind = self._induction(h, body, preds, idom, reg, entry, heads[h])
                    if ind is None:
                        continue
                    lp.setdefault("induction", []).append(ind["summary"])
                    for site, vals in ind["sites"].items():
                        x = xrefs.get(site)
                        ix = x.data.get("index") if x is not None else None
                        if ix == reg:
                            sites[site] = {"reg": reg, "values": vals}
                        elif ix in ("x", "y"):
                            # an index made from the counter in the block (`TXA / ASL / TAY`)
                            got = self._scaled(site, ix, reg)
                            if got is not None:
                                at, scale = got
                                vs = {(v * scale) & 0xFF for v in ind["sites"].get(at, ())}
                                sites[site] = {"reg": ix, "values": vs}
            # a loop in a shared tail belongs to every routine that runs it: one record each
            yield self.rec("loop", f"loop:{h}@{entry}", "derived", lp, [r.id, f"block:{h}"]), sites

    def _ins(self, a: int) -> Instruction:
        return self.dec.at(a)

    def _scaled(self, site: int, ix: str, reg: str) -> tuple[int, int] | None:
        """(the instruction that reads the counter `reg`, the scale) when index register `ix`
        at `site` is made from it earlier in the block through transfers and `ASL A` (`TXA /
        ASL / TAY`, `TYA / TAX`), with nothing else changing the value on the way."""
        blk = self.blocks.get(self.block_of.get(site, ""))
        if blk is None:
            return None
        seq = [parse_hex(a) for a in blk.data["ins"]]
        want, scale = ix, 1
        for a in reversed(seq[: seq.index(site)]):
            mn = self._ins(a).mnemonic
            mode = self._ins(a).mode
            if want != "a":
                if mn == "t" + "a" + want:  # TAX / TAY
                    want = "a"
                elif mn in WRITERS[want] or mn == "jsr":
                    return None
            elif mn == "asl" and mode == "acc":
                scale *= 2
            elif mn in ("lsr", "rol", "ror", "asl") and mode != "acc":
                continue  # a shift of memory leaves A alone
            elif mn in ("txa", "tya"):
                src = mn[1]
                if src == reg:
                    return a, scale
                want = src
            elif mn not in ("clc", "sec", "cld", "sed", "cli", "sei", "nop") and (
                mn in A_WRITERS or mn == "jsr"
            ):
                return None
        return None

    def _induction(
        self,
        h: str,
        body: set[str],
        preds: dict[str, list[str]],
        idom: dict[str, str],
        reg: str,
        entry: str,
        latches: list[str],
    ) -> dict[str, Any] | None:
        steps: list[int] = []
        step_block = None
        cmp_ins: list[Instruction] = []
        tests: list[tuple[str, Instruction]] = []
        for b in body:
            blk = self.blocks[b]
            for a in blk.data["ins"]:
                ins = self._ins(parse_hex(a))
                mn = ins.mnemonic
                if mn == "jsr":
                    if reg not in self.preserves.get(ins.operand or -1, set()):
                        return None
                elif mn in ("brk", "rti"):
                    return None
                elif mn in WRITERS[reg]:
                    if mn not in STEP[reg] or (step_block not in (None, b)):
                        return None
                    step_block = b
                    steps.append(ins.addr)
                if mn == COMPARE[reg] and ins.mode == "imm":
                    cmp_ins.append(ins)
            last = self._ins(parse_hex(blk.data["ins"][-1]))
            if last.mnemonic in CONTINUE_ON and any(t[0] not in body for t in blk.data["succ"]):
                tests.append((b, last))
        if not steps or step_block is None:
            return None
        deltas = {STEP[reg][self._ins(s).mnemonic] for s in steps}
        if len(deltas) != 1:
            return None
        step = deltas.pop() * len(steps)
        init = self._init(h, body, preds, reg, entry)
        if init is None:
            return None
        counter = {"reg": reg, "init": sorted(init), "step": step, "steps": [hx(s) for s in steps]}
        if len(tests) != 1:
            # several exits (a terminator test and a counter test, say): the counter is known
            # but its last value is not, so no index range; `accessors` uses the counter
            return {"summary": {**counter, "ranged": False}, "sites": {}}
        tb, test = tests[0]
        # the flags at the test come from the last flag setter before it in its block
        blk_ins = [self._ins(parse_hex(a)) for a in self.blocks[tb].data["ins"]]
        setter = None
        for ins in reversed(blk_ins[:-1]):
            if ins.info.flags and set(ins.info.flags.lower()) & {"n", "z", "c"}:
                setter = ins
                break
        unranged = {"summary": {**counter, "ranged": False}, "sites": {}}
        if setter is None:
            return unranged
        if setter.mnemonic == COMPARE[reg] and setter.mode == "imm":
            bound: int | None = setter.operand
        elif setter.addr in steps and setter.addr == max(steps):
            bound = None
        else:
            return unranged
        flag, want = CONTINUE_ON[test.mnemonic]
        if flag == "c" and bound is None:
            return unranged
        target = test.branch_target
        stays_when_taken = target is not None and hx(target) in body
        last_step = max(steps)
        # order inside one iteration: is the step before the test?
        step_first = (step_block == tb and last_step < test.addr) or (
            step_block != tb and dominates(idom, step_block, tb)
        )
        if not step_first and not (step_block != tb and dominates(idom, tb, step_block)):
            return unranged
        if not step_first and bound is None:
            return unranged  # the flags would come from the previous iteration's step

        def cont(v: int) -> bool:
            if bound is None:
                f = {"z": int(v == 0), "n": v >> 7 & 1}[flag]
            else:
                diff = (v - bound) & 0xFF
                f = {"z": int(diff == 0), "n": diff >> 7 & 1, "c": int(v >= bound)}[flag]
            return (f == want) == stays_when_taken

        # values per segment of the iteration: 0 before the first event, 1 between, 2 after
        seg: list[set[int]] = [set(), set(), set()]
        for v0 in init:
            v = v0
            for _ in range(257):
                seg[0].add(v)
                if step_first:
                    v = (v + step) & 0xFF
                    seg[1].add(v)
                    if not cont(v):
                        break
                    seg[2].add(v)
                else:
                    if not cont(v):
                        break
                    seg[1].add(v)
                    v = (v + step) & 0xFF
                    seg[2].add(v)
        first, second = (step_block, last_step), (tb, test.addr)
        if not step_first:
            first, second = second, first
        sites: dict[int, set[int]] = {}
        latch = latches[0] if len(latches) == 1 else None
        for b in body:
            for a in self.blocks[b].data["ins"]:
                p = parse_hex(a)
                k1 = self._after(idom, b, p, *first, latch)
                k2 = self._after(idom, b, p, *second, latch)
                vals: set[int] = set()
                for i, (after1, after2) in enumerate(((False, False), (True, False), (True, True))):
                    if k1 in (after1, None) and k2 in (after2, None):
                        vals |= seg[i]
                sites[p] = vals
            keep = self._guarded(b, body, preds, reg)
            if keep is not None:
                for a in self.blocks[b].data["ins"]:
                    if parse_hex(a) != last_step:
                        sites[parse_hex(a)] = {v for v in sites[parse_hex(a)] if keep(v)}
        return {
            "summary": {
                **counter,
                "ranged": True,
                "test": hx(test.addr),
                "bound": bound,
                "header_values": [[s, e - 1] for s, e in runs(seg[0])],
            },
            "sites": sites,
        }

    def _guarded(
        self, b: str, body: set[str], preds: dict[str, list[str]], reg: str
    ) -> Callable[[int], bool] | None:
        """What the counter passes to get into block `b`: its one way in is a side of a branch on a
        compare of the counter with a constant, with no write of it between (`CPY #8 / BCS`)."""
        before = preds.get(b, [])
        if len(before) != 1 or before[0] not in body:
            return None
        seq = [self._ins(parse_hex(a)) for a in self.blocks[before[0]].data["ins"]]
        last = seq[-1]
        if last.mnemonic not in CONTINUE_ON or len(self.blocks[before[0]].data["succ"]) != 2:
            return None
        flags = [i for i in seq[:-1] if set((i.info.flags or "").lower()) & set("nzc")]
        test = flags[-1] if flags else None
        if test is None or test.mnemonic != COMPARE[reg] or test.mode != "imm":
            return None
        if any(i.mnemonic in WRITERS[reg] for i in seq[seq.index(test) :]):
            return None
        bound = int(test.operand or 0)
        flag, want = CONTINUE_ON[last.mnemonic]
        taken = last.branch_target is not None and hx(last.branch_target) == b
        # a block that also steps the counter before its accesses would need the order
        if any(
            self._ins(parse_hex(a)).mnemonic in WRITERS[reg] for a in self.blocks[b].data["ins"]
        ):
            return None

        def keep(v: int) -> bool:
            diff = (v - bound) & 0xFF
            f = {"z": int(diff == 0), "n": diff >> 7 & 1, "c": int(v >= bound)}[flag]
            return (f == want) == taken

        return keep

    @staticmethod
    def _after(
        idom: dict[str, str], b: str, p: int, eb: str | None, ea: int, latch: str | None
    ) -> bool | None:
        """Is instruction `p` (block `b`) after event `ea` (block `eb`) in one iteration? None
        when either order is possible. An event in the loop's only latch comes after every
        other block of the body: an iteration runs from the header to the latch, and the latch
        leaves the loop or starts the next one."""
        if eb is None:
            return None
        if b == eb:
            return p > ea
        if eb == latch:
            return False
        if dominates(idom, eb, b):
            return True
        if dominates(idom, b, eb):
            return False
        return None

    def _init(
        self, h: str, body: set[str], preds: dict[str, list[str]], reg: str, entry: str
    ) -> set[int] | None:
        outside = [p for p in preds.get(h, []) if p not in body]
        if not outside or h == entry:
            return None
        vals: set[int] = set()
        for p in outside:
            last = parse_hex(self.blocks[p].data["ins"][-1])
            st = self.oracle.get(last)
            got = None
            for sc in interp.step(st, self._ins(last), self.env).succs if st is not None else ():
                if sc.target == parse_hex(h):
                    v = getattr(sc.state, reg).members(MAX_INIT)
                    if v is None:
                        got = None
                        break
                    got = set(v) if got is None else got | set(v)
            if got is None and self._zero(p, h, preds, reg, set()):
                got = {0}
            if got is None:
                return None
            vals |= got
        return vals or None

    def _zero(self, b: str, to: str, preds: dict[str, list[str]], reg: str, seen: set[str]) -> bool:
        """The edge from block `b` to `to` is taken only with `reg` at zero: `b` ends with a
        zero test whose flags the last write of `reg` set (`INY / BNE` falling through), or
        writes nothing to it and every way into it is such an edge."""
        if b in seen or b not in self.blocks:
            return False
        blk = self.blocks[b]
        seq = [self._ins(parse_hex(a)) for a in blk.data["ins"]]
        wrote = None
        for i, ins in enumerate(seq):
            if ins.mnemonic == "jsr":
                if reg not in self.preserves.get(ins.operand or -1, set()):
                    return False
            elif ins.mnemonic in ("brk", "rti"):
                return False
            elif ins.mnemonic in WRITERS[reg]:
                wrote = i
        if wrote is None:
            before = preds.get(b, [])
            return bool(before) and all(self._zero(p, b, preds, reg, seen | {b}) for p in before)
        last = seq[-1]
        if last.mnemonic not in ("bne", "beq") or wrote == len(seq) - 1:
            return False
        if any("z" in (i.info.flags or "").lower() for i in seq[wrote + 1 : -1]):
            return False  # (other flags since)
        target = last.branch_target
        taken = target is not None and hx(target) == to
        return taken == (last.mnemonic == "beq") and hx(last.addr + 2) != hx(target or -1)

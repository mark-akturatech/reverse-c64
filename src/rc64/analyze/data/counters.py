"""The `counter_ranges` pass: cells a wrapping counter keeps within a range.

A counter that steps through a table from interrupt code (`LDX idx / ... / INX / CPX #n /
BNE ok / LDX #0 / ok: STX idx`) holds 0 to n-1 at all times, but the oracle cannot see it: an
interrupt-written cell is unknown wherever the interrupt can be taken, so the handler's own
`LDX idx` reads anything and the store after `INX` stores anything. The range is proven by
induction, with no run of the program:
- the counter's own store: the register was loaded from the cell, not written again until the
  step (`INX`/`INY` with `CPX/CPY #n` and `BNE`/`BCC` past a reset `LDX/LDY #k`, or `DEX`/`DEY`
  with `BPL` past `LDX/LDY #m`, m < 128) and the store follows only the branch and the reset:
  from a value in the range it stores a value in the range;
- every other store that can reach the cell stores values in the range (the oracle's values),
  and no store whose address is unknown reaches it;
- the cell's start value (the image's byte, or the start state's) is in the range.
Then the cell is in the range everywhere: a `cell_range` record (derived). The state walk meets
the interrupt-written values of the cell with it (`helpers._irq_values`).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.util import decoder, hx, image, parse_hex
from rc64.cpu.domain_abstract import AV
from rc64.cpu.spans import holds
from rc64.cpu.state import AState, Env
from rc64.store.records import Record

WRITES = {
    "x": {"ldx", "tax", "tsx", "inx", "dex", "lax", "las", "sbx", "lxa", "jsr"},
    "y": {"ldy", "tay", "iny", "dey", "jsr"},
}


class CounterRanges(Pass):
    name = "counter_ranges"
    stage = "analysis"
    needs = frozenset({"block", "ins", "state"})
    produces = frozenset({"cell_range"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        dec = decoder(view)
        img = image(view)
        stores: dict[int, list[tuple[AV, AV, AState]]] = view.artifact("stores") or {}
        env: Env | None = view.artifact("oracle_env")
        auth = {parse_hex(r.data["addr"]): r.authority for r in view.of("ins")}
        blocks = {parse_hex(b.data["start"]): b for b in view.of("block")}
        preds: dict[int, set[int]] = {}
        nxt: dict[int, int] = {}  # instruction -> the next in its block
        last: dict[int, int] = {}  # block start -> its last instruction
        for s, b in blocks.items():
            seq = [parse_hex(a) for a in b.data["ins"]]
            last[s] = seq[-1]
            for x, y in zip(seq, seq[1:], strict=False):
                nxt[x] = y
                preds.setdefault(y, set()).add(x)
            for t, kind in b.data["succ"]:
                if kind != "call":
                    preds.setdefault(parse_hex(t), set()).add(seq[-1])
        seed = (view.artifact("seed") or {}).get("cells", {})
        for site in sorted(auth):
            got = _counter(dec, site, nxt, preds)
            if got is None or auth.get(site) == "inferred":
                continue
            cell, lo, hi, sites = got
            values = set(range(lo, hi + 1))
            why = self._refuted(cell, values, site, stores, env)
            start = seed.get(hx(cell))
            start = (
                int(start) if start is not None else (img.read(cell) if img.loaded(cell) else None)
            )
            if why or start is None or start not in values:
                continue
            yield self.rec(
                "cell_range",
                f"cell_range:{hx(cell)}",
                "derived",
                {
                    "cell": hx(cell),
                    "values": [[lo, hi]],
                    "counter": hx(site),
                    "sites": [hx(s) for s in sites],
                    "start": start,
                    "writers": sorted(hx(s) for s in self._writers(cell, stores)),
                },
                [f"ins:{hx(s)}" for s in sites],
            )

    @staticmethod
    def _writers(cell: int, stores: dict[int, list[tuple[AV, AV, AState]]]) -> set[int]:
        out = set()
        for s, lst in stores.items():
            for addr, _v, _p in lst:
                m = addr.members(256)
                if m is not None and cell in {a & 0xFFFF for a in m}:
                    out.add(s)
        return out

    @staticmethod
    def _refuted(
        cell: int,
        values: set[int],
        counter: int,
        stores: dict[int, list[tuple[AV, AV, AState]]],
        env: Env | None,
    ) -> str:
        """Why another store may put a value outside `values` in the cell ('' when none)."""
        for s, lst in stores.items():
            if s == counter:
                continue
            for addr, v, _p in lst:
                m = addr.members(256)
                if m is None:
                    r = env.reach(s, addr) if env is not None else None
                    if r is not None and holds(r, cell):
                        return f"{hx(s)} stores through an unknown address that may reach it"
                    continue
                if cell not in {a & 0xFFFF for a in m}:
                    continue
                vals = v.members(256)
                if vals is None or not set(vals) <= values:
                    return f"{hx(s)} stores {v}"
        return ""


def _counter(
    dec: Any, site: int, nxt: dict[int, int], preds: dict[int, set[int]]
) -> tuple[int, int, int, list[int]] | None:
    """(cell, low, high, instruction sites) when `site` is the store of a wrapping counter."""
    st = dec.at(site)
    if st.mnemonic not in ("stx", "sty") or st.mode not in ("abs", "zp") or st.operand is None:
        return None
    reg, cell = st.mnemonic[2], st.operand
    ps = preds.get(site, set())
    if len(ps) != 2:
        return None
    reset = next(
        (p for p in ps if dec.at(p).mnemonic == f"ld{reg}" and dec.at(p).next == site), None
    )
    if reset is None or dec.at(reset).mode != "imm":
        return None
    branch = next(iter(ps - {reset}))
    rp = preds.get(reset, set())
    b = dec.at(branch)
    if rp != {branch} or not b.info.is_branch or b.branch_target != site:
        return None
    k = int(dec.at(reset).operand or 0)
    before = preds.get(branch, set())
    if len(before) != 1:
        return None
    (prev,) = before
    p = dec.at(prev)
    if b.mnemonic in ("bne", "bcc") and p.mnemonic == f"cp{reg}" and p.mode == "imm":
        n = int(p.operand or 0)
        step_at, want = _one_before(prev, preds), f"in{reg}"
        lo, hi = 0, n - 1
        if not 0 <= k < n or n < 1:
            return None
    elif b.mnemonic == "bpl" and p.mnemonic == f"de{reg}":
        step_at, want = prev, f"de{reg}"
        lo, hi = 0, k
        if k >= 0x80:
            return None
    else:
        return None
    if step_at is None or dec.at(step_at).mnemonic != want:
        return None
    # back from the step to the load of the cell, through instructions that leave the register
    cur, chain = step_at, [step_at]
    for _ in range(64):
        before = preds.get(cur, set())
        if len(before) != 1:
            return None
        (cur,) = before
        i = dec.at(cur)
        chain.append(cur)
        if i.mnemonic == f"ld{reg}" and i.mode in ("abs", "zp") and i.operand == cell:
            return cell, lo, hi, sorted({*chain, prev, branch, reset, site})
        if i.mnemonic in WRITES[reg] or i.info.is_branch or i.mnemonic in ("jmp", "rts", "rti"):
            return None
    return None


def _one_before(a: int, preds: dict[int, set[int]]) -> int | None:
    ps = preds.get(a, set())
    return next(iter(ps)) if len(ps) == 1 else None

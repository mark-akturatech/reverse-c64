"""Cross references by effective address: one record per memory operand, plus `CMP #n` records.

The address set comes from the oracle's state at the instruction (index register values, pointer
cell values). A reference is evidence for a start, never an extent (accessors make extents).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.data.io_view import in_io, view_of
from rc64.analyze.data.named_port import NamedPort, writes_of
from rc64.analyze.state import banking
from rc64.analyze.util import decoder, hx, parse_hex, runs
from rc64.cpu import domain_abstract as d
from rc64.cpu.decode import Instruction
from rc64.cpu.domain_abstract import AV
from rc64.cpu.state import AState, Env
from rc64.store.records import Record

MAX_EXPAND = 512
INDEX = {"abx": "x", "aby": "y", "zpx": "x", "zpy": "y", "izx": "x", "izy": "y"}


def _members(v: AV, limit: int = 256) -> list[int] | None:
    m = v.members(limit)
    return None if m is None else sorted(m)


def effective(
    ins: Instruction, st: AState | None, env: Env, loop_index: list[int] | None = None
) -> tuple[list[int] | None, list[int]]:
    """(addresses the access can touch or None when unbounded, pointer cells read).

    `loop_index` is the index register's exact range from `loops`, when the access is in a loop
    whose counter was simulated; it narrows the oracle's value (which widens at loop headers).
    """
    mode, op = ins.mode, ins.operand
    if op is None:
        return [], []
    if mode in ("abs", "zp"):
        return [op], []
    idx = INDEX.get(mode)
    iv = _members(getattr(st, idx)) if st is not None and idx else None
    if loop_index is not None:
        iv = sorted(set(loop_index) & set(iv)) if iv is not None else sorted(loop_index)
    if mode in ("abx", "aby"):
        return [(op + i) & 0xFFFF for i in (iv if iv is not None else range(256))], []
    if mode in ("zpx", "zpy"):
        return [(op + i) & 0xFF for i in (iv if iv is not None else range(256))], []
    if mode == "izy":
        cells = [op, (op + 1) & 0xFF]
        if st is None:
            return None, cells
        lo, hi = _members(st.cell(cells[0], env)), _members(st.cell(cells[1], env))
        if lo is None or hi is None or len(lo) * len(hi) > 16:
            return None, cells
        ys = iv if iv is not None else list(range(256))
        out = sorted({((h << 8 | lo_) + y) & 0xFFFF for lo_ in lo for h in hi for y in ys})
        return (out if len(out) <= MAX_EXPAND * 16 else None), cells
    if mode == "izx":
        if st is None or iv is None:
            return None, list(range(256))
        cells = sorted({(op + x + k) & 0xFF for x in iv for k in (0, 1)})
        targets: set[int] = set()
        for x in iv:
            lo = _members(st.cell((op + x) & 0xFF, env))
            hi = _members(st.cell((op + x + 1) & 0xFF, env))
            if lo is None or hi is None:
                return None, cells
            targets |= {h << 8 | lo_ for lo_ in lo for h in hi}
        return sorted(targets), cells
    if mode == "ind":
        return [op, (op & 0xFF00) | ((op + 1) & 0xFF)], []
    return [], []


class Xrefs(Pass):
    name = "xrefs"
    stage = "analysis"
    needs = frozenset({"ins", "state", "block", "routine"})
    uses = frozenset({"index_range"})
    produces = frozenset({"xref", "compare"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        dec = decoder(view)
        oracle: dict[int, AState] = view.artifact("oracle") or {}
        env: Env = view.artifact("oracle_env") or Env()
        ports: dict[int, AV] = view.artifact("ports") or {}
        seed = view.artifact("seed") or {}
        seed_port = d.const(banking.seed_port(seed.get("cells", {})))
        loop_index: dict[int, tuple[list[int], str]] = {}
        for ir in view.of("index_range"):
            vals = [v for lo, hi in ir.data["values"] for v in range(lo, hi + 1)]
            loop_index[parse_hex(ir.data["site"])] = (vals, ir.id)
        named: NamedPort | None = None
        for r in sorted(view.of("ins"), key=lambda r: r.id):
            a = parse_hex(r.data["addr"])
            ins = dec.at(a) if not r.data.get("stored_at") else None
            if ins is None:
                continue
            st = oracle.get(a)
            if ins.mode == "imm" and ins.mnemonic in ("cmp", "cpx", "cpy"):
                yield self.rec(
                    "compare",
                    f"compare:{hx(a)}",
                    r.authority,
                    {"site": hx(a), "mn": ins.mnemonic, "value": ins.operand},
                    [r.id],
                )
            kind = ins.info.access
            if ins.mnemonic == "jmp" and ins.mode == "ind":
                kind = "read"
            if kind is None:
                continue
            li = loop_index.get(a)
            addrs, ptr = effective(ins, st, env, li[0] if li else None)
            data: dict[str, Any] = {
                "site": hx(a),
                "mn": ins.mnemonic,
                "mode": ins.mode,
                "base": hx(ins.operand or 0),
                "index": INDEX.get(ins.mode),
                "kind": kind,
                "bounded": addrs is not None,
                "ranges": [[hx(s), hx(e)] for s, e in runs(addrs or [])],
            }
            if kind != "exec" and any(in_io(c) for c in addrs or ()):
                port = ports.get(a, seed_port)
                access = "write" if kind == "write" else "read"
                data["io"] = view_of(banking.patterns(port), access)
                if data["io"] != "yes":
                    data["port"] = str(port)
                if data["io"] == "mixed":
                    # the state cannot say: what the stores that name the port say
                    if named is None:
                        named = NamedPort(view, writes_of(view, oracle), seed_port.const or 0)
                    pats = named.at(a)
                    data["io"] = view_of(pats, access)
                    data["named_port"] = sorted(pats)
            if ptr:
                data["pointer_cells"] = [hx(c) for c in ptr]
            if st is not None and INDEX.get(ins.mode):
                data["index_value"] = str(getattr(st, INDEX[ins.mode]))
            sup = [r.id] + ([f"state:{hx(a)}"] if st is not None else [])
            if li is not None:
                data["loop_index"] = li[1]
                sup.append(li[1])
            if st is None:
                data["no_state"] = True  # walked, but no propagated path reaches it
            yield self.rec("xref", f"xref:{hx(a)}", r.authority, data, sup)

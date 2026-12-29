"""The `routine_context` pass: what a routine reads and writes, which side and phase run it, and
which state-machine states lead to it.

- Cells are single-address operands (`abs`, `zp`) outside I/O, not `JMP`/`JSR` targets, as
  `cell_classes` counts them. `modify` is a read, then a write.
- `reads`: a forward must-written analysis over the routine's blocks; a read of a cell not
  written on every path so far is a read before write. A callee's reads join at the call, less
  what is written on every path to it; its `must` (written on every path to its return) joins
  after it. Callees run first (SCC order); a recursive SCC takes no `must` from its own members
  and is iterated until its sets stop growing.
- `phase`: `init` only when certain (no handler, no recursion, every caller `init` and calling
  from outside its loops, a root only at a `program` entry not inside a loop); `why` cites the
  first reason it is `steady`.
- `states`: from each state's handler a walk through successors, calls, tail calls and indirect
  jumps that never enters the machine's own dispatch blocks.

No names, purposes or meaning: those come from the AI stage.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.state.sides import MAINLINE, compute
from rc64.analyze.util import hx, parse_hex, runs
from rc64.store.records import Record, weakest

INTRA = {"fallthrough", "branch", "jump"}
INDIRECT = {"indirect_jump", "rts_dispatch"}


def is_cell(x: dict[str, Any]) -> bool:
    """A single-address operand outside I/O (the cells `cell_classes` counts)."""
    if x["mode"] not in ("abs", "zp") or x["mn"] in ("jmp", "jsr"):
        return False
    return not 0xD000 <= parse_hex(x["base"]) < 0xE000


def ranges(cells: Iterable[int]) -> list[list[str]]:
    return [[hx(s), hx(e)] for s, e in runs(sorted(cells))]


@dataclass
class _Routine:
    entry: int
    rid: str
    kind: str
    auth: str
    blocks: list[int]  # own and shared
    # (callee entry, site, block, kind) for each call, tail call and indirect jump
    out: list[tuple[int, int, int, str]] = field(default_factory=list)
    reads: set[int] = field(default_factory=set)
    writes: set[int] = field(default_factory=set)
    must: frozenset[int] = frozenset()


class RoutineContext(Pass):
    name = "routine_context"
    stage = "finish"
    needs = frozenset({"routine", "block", "ins", "xref", "loop"})
    uses = frozenset(
        {"scc", "handler_root", "irq_handler", "state_machine", "edge", "vector_value",
         "dispatch_table", "trace_transfer"}
    )  # fmt: skip
    produces = frozenset({"routine_context"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        self.blocks = {parse_hex(b.data["start"]): b.data for b in view.of("block")}
        self.ins = {parse_hex(r.data["addr"]): r.data for r in view.of("ins")}
        self.cells: dict[int, tuple[int, str]] = {}
        for x in view.of("xref"):
            if is_cell(x.data):
                self.cells[parse_hex(x.data["site"])] = (parse_hex(x.data["base"]), x.data["kind"])
        self.auths = {
            x.id: x.authority for t in ("loop", "scc", "state_machine") for x in view.of(t)
        }
        self.rs: dict[int, _Routine] = {}
        for rr in view.of("routine"):
            e = parse_hex(rr.data["entry"])
            bs = [parse_hex(b) for b in rr.data["blocks"] + rr.data["shared"]]
            self.rs[e] = _Routine(
                e, rr.id, rr.data["kind"], rr.authority, [b for b in bs if b in self.blocks]
            )
        self.sides = compute(view)
        for r in self.rs.values():
            r.out = self._outs(r)
        self._sets(view)
        loops = self._loops(view)
        phase = self._phases(view, loops)
        sides = self.sides.routines
        handlers = {h.data["addr"]: h for h in view.of("irq_handler")}
        states = self._states(view)
        auth = self._authority(phase, states, handlers, sides)
        for e, r in sorted(self.rs.items()):
            names = sides.get(e, {MAINLINE})
            roots = sorted(n.split(":", 1)[1] for n in names if n != MAINLINE)
            side = "both" if roots and MAINLINE in names else "irq" if roots else "mainline"
            ph, why, cites = phase[e]
            data: dict[str, Any] = {
                "routine": r.rid,
                "reads": ranges(r.reads),
                "writes": ranges(r.writes),
                "side": side,
                "handlers": roots,
                "phase": ph,
                "side_evidence": self.sides.evidence.get(e, {}),
            }
            if e in self.sides.maybe:
                data["maybe"] = self.sides.maybe[e]
            if why:
                data["why"] = why
            data["states"] = states.get(e, [])
            sup = {r.rid, *cites, *(s["machine"] for s in data["states"])}
            sup |= {f"irq_handler:{h}" for h in roots if h in handlers}
            sup |= {self.rs[c].rid for c, _s, _b, _k in r.out if c in self.rs and c != e}
            yield self.rec("routine_context", f"routine_context:{r.rid}", auth[e], data, sup)

    # ---- the call graph with sites ----------------------------------------------------------

    def _follows(self, site: int, target: int) -> bool:
        tg = self.sides.targets
        return (site, target) not in tg.dropped and (site, target) not in tg.excluded

    def _outs(self, r: _Routine) -> list[tuple[int, int, int, str]]:
        own = set(r.blocks)
        out = []
        for b in r.blocks:
            bd = self.blocks[b]
            for a in bd["ins"]:
                i = self.ins.get(parse_hex(a))
                if i is not None and i["mn"] == "jsr" and i["mode"] == "abs":
                    t = int(i["op"])
                    if t in self.rs:
                        out.append((t, parse_hex(a), b, "call"))
            last = parse_hex(bd["ins"][-1])
            for dst, kind in bd["succ"]:
                t = parse_hex(dst)
                if t not in self.rs:
                    continue
                if kind in INDIRECT:
                    # (only the targets the sides follow: a local definition, not a pointer
                    # another phase's dispatch sets, nor a guessed bound a run never took)
                    if self._follows(last, t):
                        out.append((t, last, b, "indirect"))
                elif kind in INTRA and t != r.entry and t not in own:
                    out.append((t, last, b, "tail"))
        return out

    # ---- read and write sets ----------------------------------------------------------------

    def _sets(self, view: StoreView) -> None:
        order: list[list[int]] = []
        done: set[int] = set()
        for s in sorted(view.of("scc"), key=lambda s: s.data["order"]):
            ms = [parse_hex(m[2:]) for m in s.data["members"]]
            ms = [m for m in ms if m in self.rs and m not in done]
            done |= set(ms)
            if ms:
                order.append(ms)
        order += [[e] for e in sorted(self.rs) if e not in done]
        for comp in order:
            inside = set(comp) if len(comp) > 1 or self._self_call(comp[0]) else set()
            for _ in range(64):
                grew = False
                for e in comp:
                    r = self.rs[e]
                    before = (len(r.reads), len(r.writes), r.must)
                    self._routine_sets(r, inside)
                    grew |= before != (len(r.reads), len(r.writes), r.must)
                if not inside or not grew:
                    break

    def _self_call(self, e: int) -> bool:
        return any(c == e for c, _s, _b, _k in self.rs[e].out)

    def _routine_sets(self, r: _Routine, inside: set[int]) -> None:
        own = set(r.blocks)
        calls_at: dict[int, list[int]] = {}
        ends_at: dict[int, list[tuple[int, str]]] = {}
        for c, site, b, kind in r.out:
            if kind == "call":
                calls_at.setdefault(site, []).append(c)
            else:
                ends_at.setdefault(b, []).append((c, kind))

        def callee_must(c: int) -> frozenset[int]:
            return frozenset() if c in inside else self.rs[c].must

        def transfer(b: int, must: set[int], reads: set[int] | None) -> set[int]:
            for a in self.blocks[b]["ins"]:
                site = parse_hex(a)
                cell = self.cells.get(site)
                if cell is not None:
                    addr, kind = cell
                    if kind in ("read", "modify") and addr not in must and reads is not None:
                        reads.add(addr)
                    if kind in ("write", "modify"):
                        must.add(addr)
                for c in calls_at.get(site, ()):
                    if reads is not None:
                        reads |= self.rs[c].reads - must
                    must |= callee_must(c)
            return must

        # IN sets: None is "not reached yet" (the top of the lattice)
        ins_: dict[int, frozenset[int] | None] = dict.fromkeys(r.blocks)
        if r.entry not in ins_:
            return
        ins_[r.entry] = frozenset()
        outs: dict[int, frozenset[int]] = {}
        work = [r.entry]
        succs = {
            b: [
                parse_hex(d)
                for d, k in self.blocks[b]["succ"]
                if k in INTRA and parse_hex(d) in own and parse_hex(d) != r.entry
            ]
            for b in r.blocks
        }
        while work:
            b = work.pop()
            cur = ins_[b]
            assert cur is not None
            o = frozenset(transfer(b, set(cur), None))
            if outs.get(b) == o:
                continue
            outs[b] = o
            for t in succs[b]:
                old = ins_[t]
                new = o if old is None else old & o
                if new != old:
                    ins_[t] = new
                    work.append(t)
        reads: set[int] = set(r.reads)
        writes: set[int] = set(r.writes)
        exits: list[frozenset[int]] = []
        for b in r.blocks:
            cur = ins_[b]
            if cur is None:
                continue
            m = transfer(b, set(cur), reads)
            for a in self.blocks[b]["ins"]:
                cell = self.cells.get(parse_hex(a))
                if cell is not None and cell[1] in ("write", "modify"):
                    writes.add(cell[0])
            for c, _site, _b, _k in r.out:
                if _b == b:
                    writes |= self.rs[c].writes
            ends = ends_at.get(b, [])
            for c, _k in ends:
                reads |= self.rs[c].reads - m
            last = self.ins.get(parse_hex(self.blocks[b]["ins"][-1]))
            if last is not None and last["mn"] in ("rts", "rti"):
                exits.append(frozenset(m))
            elif ends:
                inter: frozenset[int] | None = None
                for c, _k in ends:
                    cm = callee_must(c)
                    inter = cm if inter is None else inter & cm
                exits.append(frozenset(m) | (inter or frozenset()))
        r.reads, r.writes = reads, writes
        if exits:
            must = exits[0]
            for x in exits[1:]:
                must &= x
            r.must = must
        else:
            r.must = frozenset()

    # ---- phase ------------------------------------------------------------------------------

    def _loops(self, view: StoreView) -> dict[tuple[str, int], str]:
        """(routine id, block) -> the first loop of that routine holding the block."""
        out: dict[tuple[str, int], str] = {}
        for lp in view.of("loop"):
            for b in lp.data["blocks"]:
                out.setdefault((lp.data["routine"], parse_hex(b)), lp.id)
        return out

    def _phases(
        self, view: StoreView, loops: dict[tuple[str, int], str]
    ) -> dict[int, tuple[str, dict[str, Any] | None, list[str]]]:
        sides = self.sides.routines
        recursive = {
            parse_hex(m[2:]): s.id
            for s in view.of("scc")
            if s.data.get("recursive")
            for m in s.data["members"]
        }
        callers: dict[int, list[tuple[int, int, int]]] = {}
        for r in self.rs.values():
            for c, site, b, _k in r.out:
                if c != r.entry:
                    callers.setdefault(c, []).append((r.entry, site, b))
        out: dict[int, tuple[str, dict[str, Any] | None, list[str]]] = {}
        for e, r in self.rs.items():
            hs = sorted(n.split(":", 1)[1] for n in sides.get(e, set()) if n != MAINLINE)
            if hs:
                out[e] = ("steady", {"reason": "irq", "handler": hs[0]}, [])
            elif e in recursive:
                out[e] = ("steady", {"reason": "recursive", "scc": recursive[e]}, [recursive[e]])
            elif e not in callers:
                lp = loops.get((r.rid, e))
                if r.kind != "program":
                    out[e] = ("steady", {"reason": "no_caller"}, [])
                elif lp is not None:
                    out[e] = ("steady", {"reason": "entry_in_loop", "loop": lp}, [lp])
            else:
                for caller, site, b in sorted(callers[e]):
                    lp = loops.get((self.rs[caller].rid, b))
                    if lp is not None:
                        why = {"reason": "loop", "caller": self.rs[caller].rid, "site": hx(site)}
                        out[e] = ("steady", {**why, "loop": lp}, [lp])
                        break
        # a caller's `steady` spreads to its callees (no cycle: recursive SCCs are steady)
        work = [e for e in out]
        while work:
            c = work.pop()
            for callee, site, _b, _k in self.rs[c].out:
                if callee not in out and callee != c:
                    why = {"reason": "caller", "caller": self.rs[c].rid, "site": hx(site)}
                    out[callee] = ("steady", why, [])
                    work.append(callee)
        for e in self.rs:
            out.setdefault(e, ("init", None, []))
        return out

    # ---- state machines ---------------------------------------------------------------------

    def _states(self, view: StoreView) -> dict[int, list[dict[str, Any]]]:
        block_of: dict[int, int] = {}
        for s, b in self.blocks.items():
            for a in b["ins"]:
                block_of[parse_hex(a)] = s
        out: dict[int, list[dict[str, Any]]] = {}
        for sm in view.of("state_machine"):
            d = sm.data
            if d["form"] == "table":
                key, var = "index", (d.get("index") or {}).get("variable") or d["cell"]
                st = [(s["index"], s["target"]) for s in d["states"]]
                stops = d.get("sites", []) + d.get("loads", [])
            else:
                key, var = "value", d["variable"]
                st = [(s["value"], s["handler"]) for s in d["states"]]
                stops = [d["load"], *d.get("compares", [])]
            stop = {block_of[parse_hex(a)] for a in stops if parse_hex(a) in block_of}
            reach: dict[int, set[Any]] = {}
            for value, target in st:
                start = block_of.get(parse_hex(target))
                if start is None:
                    continue
                for e in self._walk(start, stop):
                    reach.setdefault(e, set()).add(value)
            every = {v for v, _t in st}
            for e, vals in reach.items():
                values: Any = "all" if vals == every and len(every) > 1 else sorted(vals)
                out.setdefault(e, []).append(
                    {"machine": sm.id, "variable": var, "key": key, "values": values}
                )
        return out

    def _walk(self, start: int, stop: set[int]) -> set[int]:
        """The routine entries reached from block `start`, never entering a block in `stop`."""
        seen, work = {start}, [start]
        hit: set[int] = set()
        while work:
            b = work.pop()
            if b in self.rs:
                hit.add(b)
            bd = self.blocks[b]
            nxt = [parse_hex(d) for d, _k in bd["succ"]]
            for a in bd["ins"]:
                i = self.ins.get(parse_hex(a))
                if i is not None and i["mn"] == "jsr" and i["mode"] == "abs":
                    nxt.append(int(i["op"]))
            for t in nxt:
                if t in self.blocks and t not in seen and t not in stop:
                    seen.add(t)
                    work.append(t)
        return hit

    # ---- authority --------------------------------------------------------------------------

    def _authority(
        self,
        phase: dict[int, tuple[str, dict[str, Any] | None, list[str]]],
        states: dict[int, list[dict[str, Any]]],
        handlers: dict[str, Record],
        sides: dict[int, set[str]],
    ) -> dict[int, str]:
        """The weakest of the routine, its callees' contexts and the records it cites."""
        self_auth = {}
        for e, r in self.rs.items():
            a = [r.auth]
            a += [self.auths[c] for c in phase[e][2] if c in self.auths]
            a += [self.auths[s["machine"]] for s in states.get(e, []) if s["machine"] in self.auths]
            for n in sides.get(e, set()):
                if n != MAINLINE and n.split(":", 1)[1] in handlers:
                    a.append(handlers[n.split(":", 1)[1]].authority)
            self_auth[e] = weakest(*a)
        # callees first, by a fixpoint (authorities only weaken)
        out = dict(self_auth)
        changed = True
        while changed:
            changed = False
            for e, r in self.rs.items():
                w = weakest(out[e], *(out[c] for c, _s, _b, _k in r.out if c in out))
                if w != out[e]:
                    out[e] = w
                    changed = True
        return out

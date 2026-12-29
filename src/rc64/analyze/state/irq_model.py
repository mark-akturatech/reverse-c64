"""The `irq_model` pass: a program's interrupt handlers as facts.

Per handler root (`irq_handler`): its kind from the vector it is installed through, the routines
reachable from it, the raster lines it arms (`$D012` with `RST8` of `$D011` in the state at the
store), the handlers it installs next, the sources it acknowledges, enables and disables (by each
register's KB write mode), its exits and whether A, X and Y survive it.

Handlers linked by "installs next" form `irq_chain` records with a schedule: a handler runs at
the line armed by whoever installed it (mainline for the first, the handler before it after
that, itself when it never changes the vector).

`irq_cells` lists what interrupt code writes, for IRQ and NMI roots apart, with the values written
when every writer stores a known value. `irq_entry` (irq_entry.py) lists where each handler can
be taken and the join of the states there; `irq_race` the pointer pairs both sides touch;
`irq_sources` every source's enabling and disabling sites.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64 import kbdata
from rc64.analyze import hwfields as hw
from rc64.analyze import trace_use
from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.state import irq_contexts, sides
from rc64.analyze.state.helpers import writes_of
from rc64.analyze.state.irq_entry import entries, races
from rc64.analyze.util import decoder, hx, parse_hex
from rc64.cpu.domain_abstract import AV
from rc64.cpu.spans import Reach, spans, unbounded
from rc64.cpu.state import AState
from rc64.store.records import Record, weakest

Stores = dict[int, list[tuple[AV, AV, AState]]]
RASTER = hw.FIELDS["raster"][0]
RST8_REG = hw.FIELDS["rst8"][0]
RMW = {"inc", "dec", "asl", "lsr", "rol", "ror", "slo", "sre", "rla", "rra", "dcp", "isc"}
# the KERNAL's own handler tails: where a handler installed through a RAM vector ends
KERNAL_VECTORS = {0x0314, 0x0316, 0x0318}
RESTORE_TAIL = ["pla", "tay", "pla", "tax", "pla", "rti"]
SAVE_HEAD = ["pha", "txa", "pha", "tya", "pha"]


def kind_of(cell: int) -> str:
    return {0x0318: "nmi", 0xFFFA: "nmi", 0x0316: "brk"}.get(cell, "irq")


class IrqModel(Pass):
    name = "irq_model"
    needs = frozenset({"routine", "vector_value", "handler_root", "state", "xref"})
    uses = frozenset(
        {"summary", "block", "ins", "pointer", "edge", "dispatch_table", "trace_transfer"}
    )
    produces = frozenset(
        {"irq_handler", "irq_chain", "irq_cells", "irq_entry", "irq_race", "irq_sources"}
    )

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        hw.check()
        self.view = view
        self.env = view.artifact("oracle_env")
        self.stores: Stores = view.artifact("stores") or {}
        self.oracle: dict[int, AState] = view.artifact("oracle") or {}
        self.ports: dict[int, AV] = view.artifact("ports") or {}
        self.dec = decoder(view)
        self.ins_auth = {parse_hex(r.data["addr"]): r.authority for r in view.of("ins")}
        self.routines = {parse_hex(r.data["entry"]): r for r in view.of("routine")}
        blocks = {b.data["start"]: b for b in view.of("block")}
        self.members: dict[int, list[int]] = {}
        for e, rr in self.routines.items():
            self.members[e] = sorted(
                {
                    parse_hex(a)
                    for b in rr.data["blocks"] + rr.data["shared"]
                    if b in blocks
                    for a in blocks[b].data["ins"]
                }
            )
        roots: dict[int, list[Record]] = {}
        for h in view.of("handler_root"):
            if parse_hex(h.data["addr"]) in self.routines:
                roots.setdefault(parse_hex(h.data["addr"]), []).append(h)
        # the handler's code per block (irq-sides): the blocks the root reaches and the routines
        # whose entries they hold, not the call closure of whole routines
        self.reach: dict[int, set[int]] = {}
        self.code: dict[int, set[int]] = {}
        for r in roots:
            reached, self.reach[r] = sides.reach_from(view, r)
            self.code[r] = {parse_hex(a) for b in reached for a in blocks[hx(b)].data["ins"]}
        self.kinds = {
            r: sorted({kind_of(parse_hex(h.data["cell"])) for h in hs}) for r, hs in roots.items()
        }
        handler_code = {a for c in self.code.values() for a in c}
        sources = self._sources()
        yield self.rec("irq_sources", "irq_sources:main", "derived", {"sources": sources})
        view.artifacts["irq_cells"] = {}
        view.artifacts["irq_wild"] = {}
        view.artifacts["irq_entry"] = {}
        # (the handlers this pass has seen walked: `Outputs._held`)
        view.artifacts["irq_seen"] = frozenset(roots)
        if not roots:
            return
        installs = self._installs(set(roots))
        arms = {r: self._arms(c) for r, c in self.code.items()}
        # (stores in a routine handlers share: each handler's own, from its calling contexts)
        own = irq_contexts.per_handler(self, sorted(roots))
        for r, (mine_arms, _i) in own.items():
            arms[r] = {x for x in arms[r] if x[0] not in mine_arms}
            arms[r] |= {x for got in mine_arms.values() for x in got}
        main_arms = self._arms({a for a in self.stores if a not in handler_code})
        handlers: dict[int, dict[str, Any]] = {}
        asked: set[int] = set()
        for r in sorted(roots):
            cells = sorted({parse_hex(h.data["cell"]) for h in roots[r]})
            over = own[r][1] if r in own else {}
            nxt = sorted(
                t
                for t, sites in installs.items()
                if any(s in self.code[r] and (s not in over or t in over[s]) for s in sites)
            )
            mine = self.code[r]
            data: dict[str, Any] = {
                "addr": hx(r),
                "kind": self.kinds[r][0] if len(self.kinds[r]) == 1 else "+".join(self.kinds[r]),
                "vectors": [hx(c) for c in cells],
                "installs": [hx(s) for s in sorted(installs.get(r, set()))],
                "routines": [hx(e) for e in sorted(self.reach[r])],
                "lines": sorted({ln for _s, ln in arms[r] if ln is not None}),
                "line_unknown": any(ln is None for _s, ln in arms[r]),
                "arms": [
                    {"site": hx(s), "line": ln}
                    for s, ln in sorted(arms[r], key=lambda x: (x[0], x[1] or 0))
                ],
                "installs_next": [hx(t) for t in nxt],
                **{
                    k: sorted(
                        n for n, v in sources.items() if any(parse_hex(s) in mine for s in v[k])
                    )
                    for k in ("acks", "enables", "disables")
                },
                "exits": self._exits(r),
                "preserves": self._preserves(r, cells),
            }
            handlers[r] = data
            auth = weakest(
                *(h.authority for h in roots[r]), self.ins_auth.get(r, "derived"), "derived"
            )
            yield self.rec(
                "irq_handler", f"irq_handler:{hx(r)}", auth, data, [h.id for h in roots[r]]
            )
            for s, ln in sorted(arms[r], key=lambda x: (x[0], x[1] or 0)):
                if ln is None and s not in asked:
                    asked.add(s)
                    yield self.unknown(
                        "raster_line",
                        hx(s),
                        f"the raster line armed at {hx(s)} is not known",
                        "a `value` directive for the store, or a trace of the handler",
                        supports=[f"ins:{hx(s)}"],
                    )
        yield from self._chains(handlers, installs, handler_code, main_arms)
        cells_art: dict[str, dict[int, AV | None]] = {}
        wild_art: dict[str, tuple[tuple[Reach, bool, tuple[str, ...], AV], ...]] = {}
        writers: dict[int, list[str]] = {}
        for kind in ("irq", "nmi"):
            rs = [r for r in sorted(roots) if (kind == "nmi") == ("nmi" in self.kinds[r])]
            cells_art[kind] = {}
            if not rs:
                continue
            self.wild: dict[int, tuple[Reach, bool, set[int], AV]] = {}
            got, by = self._cells(rs)
            cells_art[kind] = {c: v for c, (_w, v) in got.items()}
            extra: dict[str, Any] = {}
            if self.wild:
                # stores whose address no run could list: every cell in reach may hold a stored
                # value where the interrupt can be taken and at the handler's next entry
                wild_art[kind] = tuple(
                    (r, wide, tuple(map(hx, sorted(hs))), v)
                    for _s, (r, wide, hs, v) in sorted(self.wild.items())
                )
                extra["unlisted"] = [
                    {
                        "site": hx(s),
                        "reach": [f"{hx(lo)}-{hx(hi)}" for lo, hi in r],
                        "roots": [hx(x) for x in sorted(hs)],
                    }
                    for s, (r, _wide, hs, _v) in sorted(self.wild.items())
                ]
            for c in got:  # (the handlers that may write each cell, for `state` records)
                writers[c] = sorted({*writers.get(c, ()), *(hx(r) for r in by[c])})
            yield self.rec(
                "irq_cells",
                f"irq_cells:{kind}",
                "derived",
                {
                    "kind": kind,
                    "roots": [hx(r) for r in rs],
                    "cells": {
                        hx(c): {
                            "writers": [hx(w) for w in sorted(ws)],
                            "values": None
                            if v is None
                            else [f"${x:02X}" for x in sorted(v.members(256) or ())],
                        }
                        for c, (ws, v) in sorted(got.items())
                    },
                    **extra,
                },
                [f"irq_handler:{hx(r)}" for r in rs],
            )
        view.artifacts["irq_cells"] = cells_art
        view.artifacts["irq_wild"] = wild_art
        view.artifacts["irq_writers"] = writers
        chain_of = self._preds(handlers)
        ent = entries(self, sorted(roots), chain_of)
        view.artifacts["irq_entry"] = {r: st for r, (st, _d) in ent.items() if st is not None}
        for r, (st, d) in sorted(ent.items()):
            sup = [f"irq_handler:{hx(r)}"]
            # what runs saw at the handler's entry (`handler_root` carries it): shown beside
            # the derived entry state and checked against it, never fed into it
            for h in roots[r]:
                if "port" not in h.data:
                    continue
                more = h.data.get("port_simulated")
                d = {
                    **d,
                    "seen": {
                        "$0001": str(trace_use.seen_value(h.data["port"])),
                        # what only simulated runs saw beside an observed entry (`inferred`)
                        **({"$0001_simulated": str(trace_use.seen_value(more))} if more else {}),
                        "sources": h.data["sources"],
                        "authority": h.authority,
                        **h.data["seen"],
                    },
                }
                sup.append(h.id)
                out = trace_use.check(st.cell(1, self.env), h.data["port"]) if st else None
                authority = h.authority
                if out is None and more is not None and st is not None:
                    out, authority = trace_use.check(st.cell(1, self.env), more), "inferred"
                if out is not None and st is not None:
                    derived = str(st.cell(1, self.env))
                    yield self.unknown(
                        "contradiction",
                        f"{hx(r)}:$0001",
                        f"$01 on entry to the handler at {hx(r)} is derived as {derived}, and "
                        f"a run entered it with {out}",
                        "the derived entry state is kept: find the store to $01 the analysis "
                        "does not see, or drop the run if it is the one that is wrong",
                        authority,
                        supports=[f"irq_handler:{hx(r)}", h.id],
                        detail={
                            "instruction": hx(r),
                            "name": "$0001",
                            "derived": derived,
                            "observed": out,
                            **h.data["seen"],
                            **({"evidence": "simulated"} if authority != h.authority else {}),
                        },
                    )
            yield self.rec("irq_entry", f"irq_entry:{hx(r)}", "derived", d, sup)
        yield from races(self, handler_code)

    # ---- structure ------------------------------------------------------------------------------

    def _installs(self, roots: set[int]) -> dict[int, set[int]]:
        """Handler root -> the store sites that put its address in a hardware vector."""
        out: dict[int, set[int]] = {}
        for v in self.view.of("vector_value"):
            t = parse_hex(v.data["target"])
            if v.data.get("hardware") and t in roots:
                out.setdefault(t, set()).update(parse_hex(w) for w in v.data.get("writers", []))
        return out

    def _hits(self, addr: AV, reg: int) -> bool:
        m = addr.members(16)
        return m is not None and reg in {a & 0xFFFF for a in m}

    def _arms(self, code: set[int]) -> set[tuple[int, int | None]]:
        """(site, line) for every store to the raster compare register in `code`."""
        out: set[tuple[int, int | None]] = set()
        for site in code:
            for addr, v, post in self.stores.get(site, []):
                if not self._hits(addr, RASTER):
                    continue
                highs = (
                    hw.pairs(post.cell(RST8_REG, self.env)) if self.env is not None else [(0, 255)]
                )
                for lo in hw.pairs(v):
                    for hi in highs:
                        out.add((site, hw.raster_line(lo, hi)))
        return out

    def _sources(self) -> dict[str, dict[str, Any]]:
        seed = (self.view.artifact("seed") or {}).get("cells", {})
        out: dict[str, dict[str, Any]] = {
            n: {"seed": None, "enables": set(), "disables": set(), "acks": set(), "unknown": set()}
            for n in hw.source_names()
        }
        for reg in (0xD01A, 0xDC0D, 0xDD0D):
            if f"${reg:04X}" in seed:
                got = hw.source_write(reg, (int(seed[f"${reg:04X}"]), 0))
                for n in hw.chip_sources(reg):
                    out[n]["seed"] = got.get(n) == "enable"
        key = {"enable": "enables", "disable": "disables", "ack": "acks", "unknown": "unknown"}
        for site, lst in self.stores.items():
            for addr, v, _post in lst:
                for reg in hw.IRQ_REGS:
                    if self._hits(addr, reg):
                        for p in hw.pairs(v):
                            for n, what in hw.source_write(reg, p).items():
                                out[n][key[what]].add(site)
        for x in self.view.of("xref"):
            if x.data["mode"] != "abs":
                continue
            reg = parse_hex(x.data["base"])
            if reg not in hw.IRQ_REGS:
                continue
            mode, site = hw.write_mode(reg), parse_hex(x.data["site"])
            # a read-modify-write puts the old value back first: every flag set is acknowledged;
            # a read of a CIA interrupt register clears its flags
            if (mode == "ack_on_1" and x.data["kind"] == "modify") or (
                mode == "set_clear_mask" and x.data["kind"] == "read"
            ):
                for n in hw.chip_sources(reg):
                    out[n]["acks"].add(site)
                    if x.data["kind"] == "modify":
                        out[n]["enables"].discard(site)
                        out[n]["disables"].discard(site)
                        out[n]["unknown"].discard(site)
        return {
            n: {k: v if k == "seed" else [hx(s) for s in sorted(v)] for k, v in d.items()}
            for n, d in out.items()
        }

    def _exits(self, root: int) -> list[dict[str, Any]]:
        syms = kbdata.symbols()
        out: list[dict[str, Any]] = []
        for a in sorted(self.code[root]):
            ins = self.dec.at(a)
            if ins.mnemonic == "rti":
                out.append({"site": hx(a), "kind": "rti"})
            elif ins.mnemonic == "jmp" and ins.mode == "abs" and ins.operand is not None:
                t = ins.operand
                if t not in self.ins_auth and t >= 0xE000:
                    e: dict[str, Any] = {"site": hx(a), "kind": "jump", "target": hx(t)}
                    if syms.get(t):
                        e["name"] = syms[t]
                    out.append(e)
        return out

    def _preserves(self, root: int, cells: list[int]) -> dict[str, Any]:
        """Whether A, X and Y hold their entry values when the handler returns. Through a KERNAL
        RAM vector the KERNAL stub saved them: they survive when every exit is a KERNAL tail or
        the stub's own restore sequence. Through a hardware vector the summary says."""
        # (an exit only a guess reaches is no evidence against a proven handler)
        exits = self._exits(root)
        proven = [ex for ex in exits if self.ins_auth.get(parse_hex(ex["site"])) != "inferred"]
        exits = proven or exits
        if not exits:  # no return found (yet): nothing comes back to the interrupted code
            return {"A": True, "X": True, "Y": True, "by": "no return"}
        if set(cells) <= KERNAL_VECTORS:
            ok = True
            for ex in exits:
                if ex["kind"] == "rti":
                    ok = ok and self._tail(parse_hex(ex["site"])) == RESTORE_TAIL
            if ok:
                return {"A": ok, "X": ok, "Y": ok, "by": "the KERNAL stub"}
            # (an `RTI` of its own: what the handler itself hands back, as its summary says)
        s = self.view.get(f"summary:{hx(root)}")
        regs = s.data["regs"] if s is not None else {}
        # A handler that pushes all three first and whose every exit pulls them back keeps
        # them, also where its summary cannot follow the stack (a jump through a table
        # between the two, as a sprite multiplexer makes).
        head = [
            self.dec.at(a).mnemonic if a in self.ins_auth else "?" for a in range(root, root + 5)
        ]
        framed = head == SAVE_HEAD
        for ex in exits:
            framed &= ex["kind"] == "rti" and self._tail(parse_hex(ex["site"])) == RESTORE_TAIL
        return {
            **{r: framed or regs.get(r) == "preserves" for r in ("A", "X", "Y")},
            "by": "the handler",
        }

    def _tail(self, rti: int) -> list[str]:
        """The mnemonics of the six instructions ending at `rti` (all one byte)."""
        return [
            self.dec.at(a).mnemonic if a in self.ins_auth else "?" for a in range(rti - 5, rti + 1)
        ]

    # ---- chains ---------------------------------------------------------------------------------

    def _preds(self, handlers: dict[int, dict[str, Any]]) -> dict[int, set[int]]:
        """Handler -> itself and every handler that (through any number of installs) installs
        it: where one of them can be taken, this one can be once it has been installed."""
        nxt = {r: {parse_hex(t) for t in d["installs_next"]} for r, d in handlers.items()}
        out: dict[int, set[int]] = {}
        for r in handlers:
            seen = {r}
            work = [r]
            while work:
                h = work.pop()
                for p, ts in nxt.items():
                    if h in ts and p not in seen:
                        seen.add(p)
                        work.append(p)
            out[r] = seen
        return out

    def _chains(
        self,
        handlers: dict[int, dict[str, Any]],
        installs: dict[int, set[int]],
        handler_code: set[int],
        main_arms: set[tuple[int, int | None]],
    ) -> Iterable[Record]:
        nxt = {
            r: {parse_hex(t) for t in d["installs_next"]} & set(handlers)
            for r, d in handlers.items()
        }
        # chains are the connected groups of the installs-next graph
        group: dict[int, int] = {r: r for r in handlers}

        def find(r: int) -> int:
            while group[r] != r:
                r = group[r]
            return r

        for r, ts in nxt.items():
            for t in ts:
                a, b = find(r), find(t)
                if a != b:
                    group[max(a, b)] = min(a, b)
        chains: dict[int, list[int]] = {}
        for r in sorted(handlers):
            chains.setdefault(find(r), []).append(r)
        main_lines = {ln for _s, ln in main_arms}
        # (a handler installed only by runs of setters that pair it with its own line)
        paired, covered = irq_contexts.paired_lines(self, set(handlers))
        for first, members in sorted(chains.items()):
            starts = sorted(
                {s for m in members for s in installs.get(m, set()) if s not in handler_code}
            )
            started = {m for m in members if installs.get(m, set()) - handler_code}
            lines: dict[int, set[int | None]] = {}
            for m in members:
                got: set[int | None] = set()
                for p in members:
                    if m in nxt[p] and p != m:
                        got |= {a["line"] for a in handlers[p]["arms"]}
                if m in nxt[m] or not nxt[m]:
                    got |= {a["line"] for a in handlers[m]["arms"]}
                if m in started:
                    got |= main_lines
                lines[m] = got
                if m in paired and installs.get(m) and installs[m] <= covered:
                    lines[m] = paired[m]
            unknown = any(None in ls for ls in lines.values())
            order = self._install_order(members, nxt, started)
            if not unknown:
                order = sorted(
                    order,
                    key=lambda m: (min((x for x in lines[m] if x is not None), default=1 << 16), m),
                )
            cyclic = any(self._reaches(m, m, nxt) for m in members)
            yield self.rec(
                "irq_chain",
                f"irq_chain:{hx(first)}",
                weakest(*(self.ins_auth.get(m, "derived") for m in members), "derived"),
                {
                    "members": [hx(m) for m in members],
                    "cycle": cyclic,
                    "starts": [hx(s) for s in starts],
                    "schedule": [
                        {
                            "handler": hx(m),
                            "lines": sorted(x for x in lines[m] if x is not None),
                            **({"line_unknown": True} if None in lines[m] else {}),
                        }
                        for m in order
                    ],
                    "order": "install" if unknown else "line",
                },
                [f"irq_handler:{hx(m)}" for m in members],
            )

    @staticmethod
    def _reaches(a: int, b: int, nxt: dict[int, set[int]]) -> bool:
        seen: set[int] = set()
        work = list(nxt[a])
        while work:
            h = work.pop()
            if h == b:
                return True
            if h not in seen:
                seen.add(h)
                work += nxt[h]
        return False

    @staticmethod
    def _install_order(
        members: list[int], nxt: dict[int, set[int]], started: set[int]
    ) -> list[int]:
        out: list[int] = []
        work = sorted(started) or members[:1]
        while work:
            h = work.pop(0)
            if h in out:
                continue
            out.append(h)
            work += sorted(nxt[h])
        return out + [m for m in members if m not in out]

    # ---- cells ----------------------------------------------------------------------------------

    def _cells(
        self, roots: list[int]
    ) -> tuple[dict[int, tuple[set[int], AV | None]], dict[int, set[int]]]:
        """Cell -> (writer sites, the join of the values written, None when one is not known)
        for the code reachable from `roots`, without the cells every such root preserves; and
        cell -> the roots whose code writes it."""
        from rc64.cpu import domain_abstract as d

        # (a handler's stores reach thousands of cells between them: one set and one value per
        # cell, changed in place, and each root's preserved cells read once)
        sites: dict[int, set[int]] = {}
        vals: dict[int, AV | None] = {}
        wrote: dict[int, set[int]] = {}  # cell -> the roots whose code writes it
        join = d.join
        for r in roots:
            for a in sorted(self.code[r]):
                ins = self.dec.at(a)
                cells = writes_of(ins, self.oracle.get(a))
                if ins.mode in ("izx", "izy") and ins.info.access in ("write", "modify"):
                    # (through a pointer: the cells its last run's addresses list; an address
                    # too wide to list is kept as what it can reach, `self.wild`)
                    for addr, sv, _post in self.stores.get(a, []):
                        m = addr.members(256)
                        cells |= m or frozenset()
                        got = self.env.reach(a, addr) if m is None and self.env else None
                        if got is not None:
                            sv = d.top() if sv.kind == "sym" else sv
                            was = self.wild.get(a, ((), False, set(), sv))
                            self.wild[a] = (
                                spans((*was[0], *got)),
                                was[1] or unbounded(addr),
                                was[2] | {r},
                                d.join(was[3], sv),
                            )
                cells -= {0x00, 0x01}
                if len(cells) > 16 and self.env is not None:
                    # (a sweep, or an indexed store with an unknown index, never lands on a
                    # walked instruction: as for the program's own stores, `ProgramEnv`)
                    cells -= self.env.code
                if not cells:
                    continue
                val: AV | None = None
                if ins.mnemonic not in RMW:
                    for _addr, v, _post in self.stores.get(a, []):
                        if v.members(8) is None:
                            val = None
                            break
                        val = v if val is None else join(val, v)
                    if val is not None and val.members(8) is None:
                        val = None
                for c in cells:
                    ws = sites.get(c)
                    if ws is None:
                        sites[c], vals[c], wrote[c] = {a}, val, {r}
                        continue
                    wrote[c].add(r)
                    if a in ws:
                        continue
                    ws.add(a)
                    old = vals[c]
                    if old is not None:
                        new = None if val is None else join(old, val)
                        vals[c] = None if new is None or new.members(8) is None else new
        kept = {r: self._preserving(r) for r in roots}
        out = {
            c: (ws, vals[c]) for c, ws in sites.items() if not all(c in kept[r] for r in wrote[c])
        }
        return out, wrote

    def _preserving(self, root: int) -> frozenset[int]:
        """The cells the root's summary says it leaves as they were."""
        s = self.view.get(f"summary:{hx(root)}")
        if s is None or s.data.get("havoc"):
            return frozenset()
        return frozenset(parse_hex(k) for k, v in s.data["cells"].items() if v == "preserves")

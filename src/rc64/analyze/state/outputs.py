"""The records `state_propagation` writes: states, entry states per context, summaries, the
infeasible branch arms, `RTS` dispatch values, and the open questions the caps leave.

Where runs saw values at an instruction (`trace_value`), the state record lists those the
oracle has no value for (`seen`) and every value the oracle excludes is a `contradiction` open
question; the oracle itself is never changed by them (`observed`)."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64.analyze import trace_use
from rc64.analyze.base import Pass, StoreView
from rc64.analyze.state import banking, call_resume, observed
from rc64.analyze.state.contexts import MAX_CONTEXTS, disagreements
from rc64.analyze.state.env import ProgramEnv
from rc64.analyze.state.havoc import cause_data, reach_text
from rc64.analyze.state.summaries import RunOut, Summary, describe_cell
from rc64.analyze.util import hx, parse_hex
from rc64.cpu import domain_abstract as d
from rc64.cpu import semantics
from rc64.cpu.decode import Instruction
from rc64.cpu.domain_abstract import AV
from rc64.cpu.state import AState
from rc64.store.records import Record


class Outputs(Pass):
    """The record half of `StatePropagation`; uses its run state."""

    env: ProgramEnv
    view: StoreView
    seed_cells: dict[int, int]
    inferred_ins: set[int]
    summaries: dict[int, Summary]
    ctx_widened: set[int]
    value_caps: dict[int, dict[str, list[int]]]

    def _ins(self, a: int) -> Instruction:
        raise NotImplementedError

    def _reach_records(self, routine_of: dict[int, list[int]]) -> Iterable[Record]:
        raise NotImplementedError

    # ---- records ------------------------------------------------------------------------------

    def _call_returns(
        self, routines: dict[int, Any], oracle: dict[int, AState]
    ) -> Iterable[Record]:
        """`call_return` per call to a routine that computes its return address (`call_resume`)."""
        data = {e: r.data for e, r in routines.items()}
        calls = [
            (a, int(i["op"]))
            for a, i in self.ins_addrs.items()  # type: ignore[attr-defined]
            if i["mn"] == "jsr" and i.get("op") is not None and a in oracle
        ]
        members: dict[int, set[int]] = getattr(self, "members", {})
        lost = getattr(self, "irq_lost", {})
        for site, t in call_resume.sites(data, calls):
            got = call_resume.resume(
                oracle[site],
                site,
                t,
                members.get(t, set()),
                self._ins,
                self.env,
                lambda st: self._interrupted(st, lost),  # type: ignore[attr-defined]
            )
            if got is None:
                continue
            nxt = (site + 3) & 0xFFFF
            yield self.rec(
                "call_return",
                f"call_return:{hx(site)}",
                "inferred" if site in self.inferred_ins else "derived",
                {
                    "site": hx(site),
                    "callee": hx(t),
                    "resume": hx(got),
                    "skips": (got - nxt) & 0xFFFF,
                },
                [f"state:{hx(site)}", f"r:{hx(t)}"],
            )

    @staticmethod
    def _writer_groups(
        vol: dict[int, tuple[str, AV]], writers: dict[int, list[str]]
    ) -> list[tuple[tuple[str, ...], bool, frozenset[str]]]:
        """The interrupt-written cells by who writes them: (handlers, an NMI's, the cells as a
        `state` record names them). `?` stands for interrupt code no model names yet."""
        by: dict[tuple[tuple[str, ...], bool], set[str]] = {}
        for c, (kind, _v) in vol.items():
            by.setdefault((tuple(writers.get(c) or ("?",)), kind == "nmi"), set()).add(f"${c:04X}")
        return [(hs, nmi, frozenset(cs)) for (hs, nmi), cs in sorted(by.items())]

    @staticmethod
    def _irq_writers(
        st: AState,
        told: dict[str, str],
        groups: list[tuple[tuple[str, ...], bool, frozenset[str]]],
        env: Any,
    ) -> dict[str, list[str]]:
        """Handler -> the cells of the record it may write. A `state` record holds the value the
        main line tracks; where an interrupt can come (an NMI anywhere, an IRQ unless I is known
        set: the condition of a read, `AMachine._read1`) a handler may have changed the cell,
        and a read there joins the handler's values."""
        i = st.flags["i"]
        masked = i.is_const and i.const == 1
        out: dict[str, list[str]] = {}
        for handlers, nmi, cells in groups:
            if masked and not nmi:
                continue
            got = cells.intersection(told)  # (walks the record's few names, not the cells)
            for h in handlers if got else ():
                out.setdefault(h, []).extend(got)
        for name in told if env.irq_wild else ():
            # (a cell a handler's unlisted store can land on)
            w = env.wild(int(name[1:], 16)) if name[0] == "$" else None
            for h in w[1] if w is not None and (w[0] == "nmi" or not masked) else ():
                if name not in out.setdefault(h, []):
                    out[h].append(name)
        return {h: sorted(v) for h, v in sorted(out.items())}

    def _held(self, routines: dict[int, Any]) -> set[int]:
        """The instructions of handlers the interrupt model has not seen (and of what they
        call). Such a handler still starts from the seed, which is not a state it is entered
        in: no new arm is called infeasible there until the model has given its entry (an arm
        called before stays while it still holds). Not in the first round, before the model
        has run at all: there the hold cost every snapshot a round or two and changed nothing."""
        seen: frozenset[int] | None = self.view.artifact("irq_seen")
        if seen is None:
            return set()
        work = [e for e, r in routines.items() if r.data["kind"] == "handler" and e not in seen]
        done: set[int] = set()
        while work:
            e = work.pop()
            if e in done or e not in routines:
                continue
            done.add(e)
            work += [
                parse_hex(c) for c in routines[e].data["calls"] + routines[e].data["tail_calls"]
            ]
        members: dict[int, Any] = getattr(self, "members", {})
        return {a for e in done for a in members.get(e, ())}

    def _records(
        self,
        routines: dict[int, Any],
        entry: dict[int, AState],
        contexts: dict[int, dict[tuple[int, ...], AState]],
        outs: dict[int, RunOut],
        oracle: dict[int, AState],
    ) -> Iterable[Record]:
        widened_done: set[int] = set()  # one record per address, however many routines widen it
        gave_up = _given_up(outs)
        ran = trace_use.values(self.view)
        more = trace_use.values_simulated(self.view) if ran else {}
        # (a routine whose run was kept hands on the state objects of the round before, and
        # a finished run's states never change: their text is kept with them)
        told_before: dict[int, tuple[AState, dict[str, str]]] = (
            self.view.artifact("described") or {}
        )
        texts: dict[int, tuple[AState, dict[str, str]]] = {}
        groups = self._writer_groups(self.env.irq_values, self.view.artifact("irq_writers") or {})
        self.view.artifacts["described"] = texts
        for a in sorted(oracle):
            was = told_before.get(id(oracle[a]))
            if was is None or was[0] is not oracle[a]:
                was = (oracle[a], oracle[a].describe())
            texts[id(oracle[a])] = was
            data: dict[str, Any] = {"addr": hx(a), "state": dict(was[1])}
            may = self._irq_writers(oracle[a], was[1], groups, self.env)
            if may:
                data["irq_writers"] = may
            told: set[str] = set()
            # what the record's own runs saw, then what simulated runs saw beyond an observed
            # record's values (`inferred`: never read at the record's authority)
            sources = ((ran.get(a), "seen", None), (more.get(a), "seen_simulated", "inferred"))
            for got, field, auth in sources:
                if got is None:
                    continue
                regs, by = got
                authority = auth or by.authority
                evidence = "simulated" if auth else by.data["evidence"]
                seen, excluded = observed.compare(oracle[a], self.env, regs)
                if seen:
                    data[field] = {"values": seen, "authority": authority, "runs": by.data["runs"]}
                for name, derived, saw in excluded:
                    if name in told:
                        continue
                    told.add(name)
                    yield self.unknown(
                        "contradiction",
                        f"{hx(a)}:{name}",
                        f"{name} at {hx(a)} is derived as {derived}, and a run saw {saw} there",
                        "the derived state is kept: find what the analysis does not see (a "
                        "store, an interrupt, a wrong edge), or drop the run if it is the one "
                        "that is wrong",
                        authority,
                        supports=[f"state:{hx(a)}", by.id],
                        detail={
                            "instruction": hx(a),
                            "name": name,
                            "derived": derived,
                            "observed": saw,
                            "runs": by.data["runs"],
                            "evidence": evidence,
                        },
                    )
            yield self.rec("state", f"state:{hx(a)}", "derived", data)
            # the effective port, recorded where its banking bits can differ from the seed's
            port = banking.effective(oracle[a].cell(1, self.env), oracle[a].cell(0, self.env))
            seed = self.seed_cells.get(1, 0x37) | ~self.seed_cells.get(0, 0x2F) & 0xFF
            if banking.patterns(port) != {seed & 7}:
                yield self.rec(
                    "state_port",
                    f"state_port:{hx(a)}",
                    "inferred" if a in self.inferred_ins else "derived",
                    {"addr": hx(a), "port": str(port)},
                    [f"state:{hx(a)}"],
                )
        # a store into the stack page through an index (after `TSX`): it can move a return
        # address, which nothing here follows (inline arguments stepped over on the stack)
        # (not where a routine stores constants into a known slot of its own frame and an exit
        # pulls them: its `exits` give that return target, `frames`)
        framed = {
            parse_hex(s)
            for r in routines.values()
            if any(x.get("target") for x in r.data.get("exits", ()))
            for s in r.data.get("frame_stores", ())
        }
        for a in sorted(self.ins_addrs):  # type: ignore[attr-defined]
            ins = self._ins(a)
            if a in framed:
                continue
            if (
                ins.mode in ("abx", "aby")
                and ins.info.access in ("write", "modify")
                and 0x100 <= (ins.operand or 0) <= 0x1FF
            ):
                yield self.unknown(
                    "stack_write",
                    hx(a),
                    f"{hx(a)} writes into the stack page through an index: it may change a "
                    "return address, and the code after the call that led here is then not "
                    "where it returns",
                    "an `inline_args` proposal for the routine, or a sandbox run (`rc64 run`)",
                    supports=[f"ins:{hx(a)}"],
                )
        for e in sorted(routines):
            rid = f"r:{hx(e)}"
            ctxs = contexts.get(e, {})
            if not ctxs:
                yield self.rec(
                    "entry_state",
                    f"entry_state:{hx(e)}:entry",
                    "derived",
                    {"routine": rid, "context": [], "state": entry[e].describe()},
                    [rid],
                )
            merged: dict[str, list[str]] = {}
            descs: dict[str, dict[str, str]] = {}
            for key, st in sorted(ctxs.items()):
                desc = st.describe()
                k = repr(sorted(desc.items()))
                # "$0812" (called at $0812) or "$0812<$0830" (... while its caller ran for $0830)
                merged.setdefault(k, [])
                if key:
                    merged[k].append("<".join(hx(s) for s in key))
                descs[k] = desc
            for k, sites in merged.items():
                yield self.rec(
                    "entry_state",
                    f"entry_state:{hx(e)}:{sites[0] if sites else 'joined'}",
                    "derived",
                    {"routine": rid, "context": sites, "state": descs[k]},
                    [rid] + sorted({f"ins:{p}" for s in sites for p in s.split("<")}),
                )
            if e in self.ctx_widened:
                yield self.unknown(
                    "context_widening",
                    hx(e),
                    f"more than {MAX_CONTEXTS} calling contexts: joined at depth 1",
                    "a directive for the disagreeing cells, or a trace of the callers",
                    supports=[rid],
                    detail={
                        "contexts": ["<".join(hx(s) for s in key) for key in sorted(ctxs)],
                        "disagree": disagreements(ctxs, self.env),
                    },
                )
            for name, vals in sorted(self.value_caps.get(e, {}).items()):
                yield self.unknown(
                    "value_cap",
                    f"{hx(e)}:{name}",
                    f"{name} on entry has more than {d.MAX_SET} values across callers "
                    f"(first {d.MAX_SET}: {', '.join(f'${v:02X}' for v in vals[: d.MAX_SET])})",
                    "a trace of the callers (which value each passes)",
                    supports=[rid],
                    detail={"count": len(vals), "values": [f"${v:02X}" for v in vals]},
                )
            s = self.summaries.get(e)
            if s is not None:
                yield self.rec(
                    "summary",
                    f"summary:{hx(e)}",
                    "derived",
                    {
                        "routine": rid,
                        "returns": s.returns,
                        "havoc": s.havoc,
                        **(
                            {
                                "havoc_from": cause_data(s.havoc_from),
                                "havoc_reach": reach_text(s.havoc_reach),
                            }
                            if s.havoc
                            else {}
                        ),
                        "cells": {hx(c): describe_cell(v, hx(c)) for c, v in s.cells.items()},
                        "regs": {
                            k.upper(): describe_cell(v, k.upper())
                            for k, v in s.regs.items()
                            if not v.is_top
                        },
                    },
                    [rid],
                )
            out = outs.get(e)
            if out is None:
                continue
            for a, why in sorted({(w[0], w[1]) for w in out.widened}):
                if a in widened_done:
                    continue
                widened_done.add(a)
                yield self.unknown(
                    "widening",
                    hx(a),
                    f"state widened after {why}",
                    "a trace of this loop, or a directive for the cell",
                    detail=gave_up[a],
                )

        # Shared tails run under several routines: an arm is infeasible only when no routine
        # takes it, and an RTS dispatch value is the join over all of them.
        arms_all: dict[int, set[bool]] = {}
        rts_all: dict[int, AV] = {}
        for out in outs.values():
            for site, arms in out.arms.items():
                arms_all.setdefault(site, set()).update(arms)
        # Feasibility is monotone within a run: an arm seen feasible in any round stays feasible.
        # Early rounds see an incomplete program (handlers found but not yet walked, so the cells
        # they write look constant); pruning on that and then restoring it oscillates for ever.
        ever: set[tuple[int, bool]] = self.view.artifacts.setdefault("feasible_arms", set())
        for site, arms in arms_all.items():
            ever.update((site, t) for t in arms)
            arms.update(t for t in (True, False) if (site, t) in ever)
        routine_of: dict[int, list[int]] = {}
        for e in sorted(getattr(self, "members", {})):
            for a in self.members[e]:  # type: ignore[attr-defined]
                routine_of.setdefault(a, []).append(e)
        yield from self._reach_records(routine_of)
        for out in outs.values():
            for site, v in out.rts.items():
                rts_all[site] = v if site not in rts_all else d.join(rts_all[site], v)
        held = self._held(routines)
        last: set[tuple[int, bool]] = self.view.artifact("infeasible_last") or set()
        now: set[tuple[int, bool]] = set()
        self.view.artifacts["infeasible_last"] = now
        for site, arms in sorted(arms_all.items()):
            ins = self._ins(site)
            if not ins.info.is_branch:
                continue
            for arm, taken in (("taken", True), ("fallthrough", False)):
                if taken not in arms and (site not in held or (site, taken) in last):
                    now.add((site, taken))
                    flag = semantics.BRANCH_FLAG[ins.mnemonic][0]
                    # (the deciding flag only: the whole state is the support, and naming every
                    # known cell here made the record change, and the walk run again, whenever
                    # any cell at the branch did, though the arm stayed infeasible)
                    known = f"{flag.upper()} = {oracle[site].flags[flag]}"
                    yield self.rec(
                        "infeasible",
                        f"infeasible:{hx(site)}:{arm}",
                        "derived",
                        {
                            "site": hx(site),
                            "arm": arm,
                            "why": f"flag {flag.upper()} known at the branch: {known}",
                        },
                        [f"state:{hx(site)}"],
                    )
        yield from self._call_returns(routines, oracle)
        for site, v in sorted(rts_all.items()):
            m = v.members(64)
            yield self.rec(
                "rts_target",
                f"rts_target:{hx(site)}",
                "derived",
                {
                    "site": hx(site),
                    "targets": [hx(t) for t in sorted(m)] if m is not None else [],
                    "value": str(v),
                },
                [f"state:{hx(site)}"],
            )


def _given_up(outs: dict[int, RunOut]) -> dict[int, dict[str, Any]]:
    """Per widened instruction, for the record: the routines whose runs met the cap there and,
    for every register, flag and cell given up, the values it had before the visit that met the
    cap (`before`), what that visit made of it (`seen`: everything met so far, joined) and what
    it is taken as afterwards (`now`). Up to 8 distinct values of each are listed."""
    got: dict[int, dict[str, Any]] = {}
    for e in sorted(outs):
        for a, _why, routine, lost in outs[e].widened:
            g = got.setdefault(a, {"routines": [], "given_up": {}})
            if f"r:{hx(routine)}" not in g["routines"]:
                g["routines"].append(f"r:{hx(routine)}")
            for name, before, seen, now in lost:
                row = g["given_up"].setdefault(name, {"before": [], "seen": [], "now": now})
                for key, v in (("before", before), ("seen", seen)):
                    if v not in row[key] and len(row[key]) < 8:
                        row[key].append(v)
    return got

"""The fixpoint runner (PLAN 2.4a).

Load runs once; the analysis stage repeats until no pass's output changes; finish runs once.
Change is decided by diffing each pass's complete output by id and content hash, so a same-value
rewrite is not a change. A pass re-runs only when a type in its `needs` or `uses` changed since
it last ran. A record that returns to an earlier state (A, B, A) is frozen at the stronger of
the two and parked in unknowns.json. The stage stops at `max_rounds` and then reports
"not converged" with what was still changing.
"""

from __future__ import annotations

import gc
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from rc64.analyze import cycles, provenance, steps
from rc64.analyze.base import Changes, Pass, RunContext, StoreView
from rc64.store.records import SUPPORTED_CLAIMS, Record, stronger

MAX_ROUNDS = 32
# collector thresholds while an analysis is on (the default is 700, 10, 10): `held_collector`
GC_THRESHOLD = (50_000, 20, 100)


class RegistryError(RuntimeError):
    pass


class PassError(RuntimeError):
    pass


def check_registry(stages: dict[str, list[Pass]]) -> None:
    """Refuse duplicate producers, needs that no earlier pass produces, and objects not from
    resolve."""
    producer: dict[str, str] = {}
    order: list[Pass] = [p for s in ("load", "analysis", "finish") for p in stages.get(s, [])]
    seen_types: set[str] = set()
    for p in order:
        for t in p.all_produces():
            if t in producer:
                raise RegistryError(
                    f"record type {t!r} produced by both {producer[t]} and {p.name}"
                )
            producer[t] = p.name
        if "object" in p.produces and p.name != "resolve":
            raise RegistryError(f"only resolve may produce objects (not {p.name})")
    for p in order:
        missing = p.needs - seen_types
        if missing:
            bad = sorted(missing)
            where = [producer.get(t, "nobody") for t in bad]
            raise RegistryError(
                f"{p.name} needs {bad} produced by {where}, which must come "
                "earlier (needs form a DAG)"
            )
        seen_types |= p.all_produces()


@dataclass
class RunResult:
    view: StoreView
    rounds: int = 0
    converged: bool = False
    # one entry per record added, removed or changed (`step` names the pass run in `steps`)
    journal: list[dict[str, Any]] = field(default_factory=list)
    # one line per pass run that changed records: round, pass, the changed input types and ids
    steps: list[dict[str, Any]] = field(default_factory=list)
    parked: list[dict[str, Any]] = field(default_factory=list)
    still_changing: list[str] = field(default_factory=list)
    log: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    seconds: float = 0.0
    # CPU time (process time) of the whole run and of each pass, summed over its rounds: timing,
    # not facts (no record reads them)
    cpu_seconds: float = 0.0
    pass_seconds: dict[str, float] = field(default_factory=dict)
    # why the run stopped after the load stage (the `after_load` hook's answer), else None
    stopped: str | None = None
    # a run that did not converge: one `not_converged` question per group still changing
    unsettled: list[dict[str, Any]] = field(default_factory=list)


Trace = Callable[[str], None]


@contextmanager
def held_collector() -> Iterator[None]:
    """Hold the cycle collector back for an analysis (the run and the writing of its facts).
    The analysis keeps millions of small values alive and frees its garbage by reference count,
    so the default thresholds only walk the live values again and again: a fifth to a third of
    the CPU time on a large program, for no memory given back."""
    was = gc.get_threshold()
    gc.set_threshold(*GC_THRESHOLD)
    try:
        yield
    finally:
        gc.set_threshold(*was)


# Only decision records freeze. Everything else (instructions, blocks, edges, routines, states,
# xrefs, the arbiter's partition) is recomputed from the decisions each round, so freezing one
# piece of it would break the invariants between them; it settles when the decisions do.
FREEZABLE = frozenset(
    {
        "entry",
        "vector_value",
        "vector_candidate",
        "infeasible",
        "rts_target",
        "call_return",
        "island_promotion",
        "cand",
        "handler_root",
        "proposal_claim",
    }
)


class Runner:
    def __init__(
        self,
        stages: dict[str, list[Pass]],
        ctx: RunContext,
        max_rounds: int = MAX_ROUNDS,
        trace: Trace | None = None,
        after_load: Callable[[StoreView], str | None] | None = None,
    ) -> None:
        check_registry(stages)
        self.after_load = after_load  # a reason to stop once the load stage has run
        self.stages = stages
        self.ctx = ctx
        self.max_rounds = max_rounds
        self.trace = trace
        self.view = StoreView()
        self.type_ver: dict[str, int] = {}
        self.seen: dict[str, dict[str, int]] = {}
        # per type, one entry per version: record id -> (hash before, hash after), None = absent
        self.type_log: dict[str, list[dict[str, tuple[str | None, str | None]]]] = {}
        self.history: dict[str, list[str | None]] = {}
        self.frozen: dict[str, Record | None] = {}
        # per record, its last states with the round and pass (`cycles`)
        self.trail: dict[str, cycles.Trail] = {}
        self.result = RunResult(self.view)

    # ---- one pass ----------------------------------------------------------------------------

    def _run_pass(self, p: Pass, round_: int, cause: list[str]) -> set[str]:
        # (a pass's cost includes the store taking in its output: the diff and the journal)
        t0 = time.process_time()
        try:
            return self._run_pass_timed(p, round_, cause)
        finally:
            spent = self.result.pass_seconds
            spent[p.name] = spent.get(p.name, 0.0) + time.process_time() - t0

    def _run_pass_timed(self, p: Pass, round_: int, cause: list[str]) -> set[str]:
        self.ctx.round = round_
        try:
            out = list(p.run(self.view, self.ctx))
        except Exception as exc:  # noqa: BLE001 (report which pass broke, then re-raise)
            raise PassError(f"pass {p.name} failed in round {round_}: {exc}") from exc
        allowed = p.all_produces()
        new: dict[str, dict[str, Record]] = {t: {} for t in allowed}
        for r in out:
            if r.type not in allowed:
                raise PassError(f"{p.name} emitted {r.type!r}, which it does not produce")
            if r.type in SUPPORTED_CLAIMS and not r.supports:
                raise PassError(f"{p.name} emitted {r.id} with no supports")
            if r.id in new[r.type]:
                raise PassError(f"{p.name} emitted {r.id} twice")
            new[r.type][r.id] = r
        changed_types: set[str] = set()
        adds = removes = changes = 0
        step = len(self.result.steps)
        causes: list[set[str]] = []  # the changed input ids, built at the first change
        for t in sorted(allowed):
            old = self.view.map(t)
            cur = new[t]
            diff: dict[str, tuple[str | None, str | None]] = {}
            for rid in list(self.frozen):
                if rid in old or rid in cur:
                    fz = self.frozen[rid]
                    if fz is None:
                        cur.pop(rid, None)
                    elif fz.type == t and self._grounded(fz, new, allowed):
                        cur[rid] = fz
                    elif fz.type == t and rid not in cur:
                        # frozen present, its support gone and the pass not giving it: what it
                        # rests on alternates with it (evidence that stands only on itself, a
                        # loop of rounds), so the other state is the one that can hold
                        self._unground(rid, round_)
                        cur.pop(rid, None)
                    # (a frozen state whose support is gone does not stand: the pass's own
                    # output does, so no record outlives what it rests on)
            for rid in sorted(old.keys() | cur.keys()):
                a, b = old.get(rid), cur.get(rid)
                if a is not None and b is not None and a.content_hash == b.content_hash:
                    continue
                was_frozen = rid in self.frozen
                self._note(rid, a, b, round_, p.name)
                kept = self.frozen.get(rid)
                if (
                    b is None
                    and kept is not None
                    and not was_frozen
                    and self._grounded(kept, new, allowed)
                ):
                    # frozen present in the round it went: it stays as it was (else it would be
                    # in neither the store nor the pass's output from now on, and the frozen
                    # state would never be put back)
                    self.history[rid][-1] = kept.content_hash
                    cur[rid] = kept
                    b = kept
                    if a is not None and a.content_hash == b.content_hash:
                        continue
                diff[rid] = (a.content_hash if a else None, b.content_hash if b else None)
                op = "add" if a is None else "remove" if b is None else "change"
                adds += op == "add"
                removes += op == "remove"
                changes += op == "change"
                self.result.journal.append(
                    {
                        "step": step,
                        "round": round_,
                        "pass": p.name,
                        "op": op,
                        "id": rid,
                        "type": t,
                        "cause": steps.cause(self.ctx.changes, a, b, causes),
                    }
                )
                changed_types.add(t)
            if t in changed_types or t not in self.view.types():
                self.view.replace(t, cur)
            if diff:
                self.type_log.setdefault(t, []).append(diff)
        if adds or removes or changes:
            self.result.steps.append(steps.line(step, round_, p.name, cause, self.ctx.changes))
        if self.trace and (adds or removes or changes or round_ == 1):
            self.trace(f"  round {round_:2} {p.name:18} +{adds} -{removes} ~{changes}")
        return changed_types

    def _grounded(
        self, rec: Record, new: dict[str, dict[str, Record]], allowed: frozenset[str]
    ) -> bool:
        """Every support of `rec` exists: in this run of its pass for the types the pass
        produces, else in the store."""
        for sup in rec.supports:
            if sup.startswith(("seed:", "pinned:")) or any(sup in m for m in new.values()):
                continue
            got = self.view.get(sup)
            if got is None or got.type in allowed:
                return False
        return True

    def _unground(self, rid: str, round_: int) -> None:
        """A record frozen present whose support went again: frozen absent from now on."""
        self.frozen[rid] = None
        for p in self.result.parked:
            if p["where"] == rid:
                p["why"] = (
                    f"{rid} alternated between two states, and with it what it rests on "
                    f"(round {round_}); frozen at absent"
                )

    def _note(self, rid: str, a: Record | None, b: Record | None, round_: int, pname: str) -> None:
        hist = self.history.setdefault(rid, [a.content_hash if a else None])
        hist.append(b.content_hash if b else None)
        rec = b or a
        assert rec is not None
        tr = self.trail.setdefault(rid, [])
        tr.append((round_, pname, b, rec.type))
        if len(tr) > cycles.TRAIL:
            del tr[0]
        if rid in self.frozen or rec.type not in FREEZABLE:
            return
        if len(hist) < 3 or hist[-1] != hist[-3] or hist[-1] == hist[-2]:
            self._cycle(rid, hist, round_, pname)  # (A, B, A is handled below)
            return
        if rec.type == "proposal_claim":
            # A claim follows its citations, and evidence found in an early round can go and
            # come back once while the analysis settles; that is not the claim's doing. Only a
            # claim that keeps flipping (its own effect removes what it cites) is frozen, and
            # frozen absent: an inferred change with no stable evidence is not applied.
            if len(hist) < 6 or hist[-1] != hist[-5] or hist[-2] != hist[-4]:
                return
            self.frozen[rid] = None
            self.ctx.frozen = self.ctx.frozen | {rid}
            self.result.parked.append(
                {
                    "id": f"parked:{rid}",
                    "kind": "parked",
                    "where": rid,
                    "by": pname,
                    "why": f"{rid} alternated between accepted and lapsed (round {round_}): "
                    "applying it removes the evidence it cites; frozen at absent",
                    "settle": "evidence the claim does not remove, or a directive",
                }
            )
            return
        if None in (hist[-1], hist[-2]) and (len(hist) < 5 or hist[-2] != hist[-4]):
            # absent, X, absent is a record superseded once (a placeholder replaced by what the
            # next round found), not an oscillation; it is one only when X comes back again.
            # X, absent, X likewise is a record whose ground went for one round (its instruction
            # dropped and walked again): one only when it goes once more.
            return
        # A, B, A: freeze at the stronger of the two states (the current one on a tie).
        keep = b
        if a is not None and (b is None or stronger(a.authority, b.authority)):
            keep = a
        self.frozen[rid] = keep
        self.result.parked.append(
            {
                "id": f"parked:{rid}",
                "kind": "parked",
                "where": rid,
                "by": pname,
                "why": f"{rid} alternated between two states (round {round_}); frozen at "
                f"{'absent' if keep is None else keep.authority}",
                "settle": "an observed record (trace), a directive or new evidence for one state",
            }
        )

    def _cycle(self, rid: str, hist: list[str | None], round_: int, pname: str) -> None:
        """A cycle of three or more states that has gone round twice (A, B, C, A, B, C):
        frozen at its strongest present state (the latest on a tie) and parked."""
        k = cycles.period(hist, least=3)
        # (two turns after its first state: absent, A, B, absent, A, B is a record that appeared,
        # changed and went once before settling, as absent, X, absent is for A, B, A)
        if k is None or len(hist) <= 2 * k or len(self.trail[rid]) < k:
            return
        keep = cycles.keep(self.trail[rid], k)
        if keep is None:
            return
        self.frozen[rid] = keep
        if keep.type == "proposal_claim":
            self.frozen[rid] = None  # (a claim is only ever frozen absent)
            self.ctx.frozen = self.ctx.frozen | {rid}
        st = cycles.states(self.trail[rid], k)
        self.result.parked.append(
            {
                "id": f"parked:{rid}",
                "kind": "parked",
                "where": rid,
                "by": pname,
                "why": f"{rid} went round a cycle of {k} states twice (to round {round_}); "
                f"frozen at {'absent' if self.frozen[rid] is None else keep.authority}",
                "settle": cycles.settle(rid),
                "detail": {
                    "period": k,
                    "states": st,
                    "passes": sorted({s["pass"] for s in st}),
                    "rounds": [st[0]["round"] - k, round_],
                },
            }
        )

    def _provenance(self) -> None:
        """Every record's `prov`, from the final records and the passes' notes (timed as a
        pass, after the fixpoint: nothing it writes is read by a pass)."""
        t0 = time.process_time()
        provenance.annotate(self.view, self.ctx.notes)
        self.result.pass_seconds["provenance"] = time.process_time() - t0

    # ---- stages ------------------------------------------------------------------------------

    def _changed_inputs(self, p: Pass) -> list[str] | None:
        """Input types changed since p last ran (None when p never ran)."""
        if p.name not in self.seen:
            return None
        last = self.seen[p.name]
        return sorted(t for t in p.needs | p.uses if self.type_ver.get(t, 0) != last.get(t, 0))

    def _changes(self, p: Pass) -> dict[str, Changes] | None:
        """Per input type, the ids that differ between what p saw last time and now."""
        if p.name not in self.seen:
            return None
        out: dict[str, Changes] = {}
        for t, last in self.seen[p.name].items():
            log = self.type_log.get(t, [])[last:]
            if not log:
                continue
            span: dict[str, tuple[str | None, str | None]] = {}
            for diff in log:
                for rid, (a, b) in diff.items():
                    span[rid] = (span[rid][0], b) if rid in span else (a, b)
            out[t] = Changes(
                frozenset(r for r, (a, b) in span.items() if a is None and b is not None),
                frozenset(r for r, (a, b) in span.items() if a is not None and b is None),
                frozenset(r for r, (a, b) in span.items() if None not in (a, b) and a != b),
            )
        return out

    def _run_stage_once(self, stage: str) -> None:
        for p in self.stages.get(stage, []):
            self.ctx.changes = self._changes(p)
            self.seen[p.name] = {t: self.type_ver.get(t, 0) for t in p.needs | p.uses}
            for t in self._run_pass(p, self.result.rounds, ["first run"]):
                self.type_ver[t] = self.type_ver.get(t, 0) + 1

    def run(self) -> RunResult:
        t0 = time.monotonic()
        c0 = time.process_time()
        self._run_stage_once("load")
        res = self.result
        if self.after_load is not None:
            res.stopped = self.after_load(self.view)
            if res.stopped is not None:
                self._provenance()
                res.seconds = time.monotonic() - t0
                res.cpu_seconds = time.process_time() - c0
                return res
        for round_ in range(1, self.max_rounds + 1):
            res.rounds = round_
            changed_round: set[str] = set()
            for p in self.stages.get("analysis", []):
                cause = self._changed_inputs(p)
                if cause is not None and not cause:
                    continue
                self.ctx.changes = self._changes(p)
                self.seen[p.name] = {t: self.type_ver.get(t, 0) for t in p.needs | p.uses}
                changed = self._run_pass(p, round_, cause if cause is not None else ["first run"])
                for t in changed:
                    self.type_ver[t] = self.type_ver.get(t, 0) + 1
                changed_round |= changed
            res.log.append(f"round {round_}: {len(changed_round)} record types changed")
            if not changed_round:
                res.converged = True
                break
            if round_ == self.max_rounds:
                res.still_changing = sorted(changed_round)
                res.unsettled = cycles.unsettled(self.history, self.trail, round_, FREEZABLE)
        self._run_stage_once("finish")
        self._provenance()
        res.seconds = time.monotonic() - t0
        res.cpu_seconds = time.process_time() - c0
        return res

"""Incremental propagation (any schedule): a routine whose inputs did not
change keeps the previous sweep's results; a changed callee summary recomputes every caller up
the SCC order. The records equal a run that recomputes everything."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

import pytest

from conftest import needs_kickass
from programs import run
from rc64.analyze.state import sweep
from rc64.analyze.state.propagation import StatePropagation

pytestmark = needs_kickass


@pytest.fixture
def computed(monkeypatch: pytest.MonkeyPatch) -> dict[str, dict[int, set[int]]]:
    """Per phase, routine entry -> the rounds in which it was computed (not kept)."""
    got: dict[str, dict[int, set[int]]] = {"summary": defaultdict(set), "entry": defaultdict(set)}
    rnd = {"n": 0}
    o_run, o_unit, o_entry = (
        StatePropagation.run,
        sweep.Sweep._summaries_unit,
        sweep.Sweep._entry_compute,
    )

    def run_(self: Any, view: Any, ctx: Any) -> Any:
        rnd["n"] = ctx.round
        return o_run(self, view, ctx)

    def unit(self: Any, comp: list[int]) -> None:
        for e in comp:
            got["summary"][e].add(rnd["n"])
        o_unit(self, comp)

    def entry(self: Any, e: int, contexts: Any) -> Any:
        got["entry"][e].add(rnd["n"])
        return o_entry(self, e, contexts)

    monkeypatch.setattr(StatePropagation, "run", run_)
    monkeypatch.setattr(sweep.Sweep, "_summaries_unit", unit)
    monkeypatch.setattr(sweep.Sweep, "_entry_compute", entry)
    return got


def _fresh(name: str) -> Any:
    return run.__wrapped__(name)


def test_an_unrelated_routine_is_not_recomputed(computed: Any) -> None:
    r = _fresh("incremental")
    assert r.gate == "PASS" and r.res.converged
    assert r.get(f"r:${r.sym('worker'):04X}") is not None, "worker is walked in a later round"
    steady = r.sym("steady")
    assert computed["summary"][steady] == {1}
    assert computed["entry"][steady] == {1}
    assert max(computed["summary"][r.sym("worker")]) >= 2


def test_a_changed_callee_recomputes_its_callers(computed: Any) -> None:
    r = _fresh("incremental")
    late = max(computed["summary"][r.sym("worker")])
    assert late in computed["summary"][r.sym("outer")]  # its call target became known
    assert late in computed["summary"][r.sym("start")]  # outer's summary changed


def test_kept_results_give_the_records_of_a_full_recomputation(
    computed: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    kept = _fresh("incremental")
    monkeypatch.setattr(sweep.Sweep, "_still", lambda self, tr, own=frozenset(): False)
    full = _fresh("incremental")

    def recs(r: Any) -> dict[str, Any]:
        return {x.id: (x.type, x.authority, x.data, x.supports) for x in r.res.view.all()}

    assert recs(kept) == recs(full)


def test_a_run_under_reach_all_is_kept_only_while_every_store_reaches_every_cell() -> None:
    """When the reaches do not settle, every unlisted store reaches every cell (`reach_all`).
    That answer is a traced one like any other: a run computed under it is not kept in a sweep
    (or a later round) where the store's reach is bounded, nor the other way round."""
    from types import SimpleNamespace

    from rc64.analyze.state.env import ProgramEnv
    from rc64.cpu import domain_abstract as d
    from rc64.cpu.spans import EVERY

    env = ProgramEnv(None, {}, set(), set())  # type: ignore[arg-type]
    env.reaches = {0x1000: ((0x2000, 0x20FF),)}
    me = SimpleNamespace(env=env)
    env.rec = {}
    assert env.reach(0x1000, d.top(16)) == ((0x2000, 0x20FF),)
    bounded = dict(env.rec)
    env.reach_all, env.rec = True, {}
    assert env.reach(0x1000, d.top(16)) == EVERY
    every = dict(env.rec)
    assert every == {("reach", 0x1000): EVERY}
    # under reach_all the bounded run's answer no longer holds, the run under it does
    assert all(sweep.Sweep._answer(me, k) == v for k, v in every.items())  # type: ignore[arg-type]
    assert any(sweep.Sweep._answer(me, k) != v for k, v in bounded.items())  # type: ignore[arg-type]
    env.reach_all = False
    assert any(sweep.Sweep._answer(me, k) != v for k, v in every.items())  # type: ignore[arg-type]

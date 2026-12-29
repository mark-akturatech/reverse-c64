"""Per-pass CPU time in a run (performance-budget: a run records what each pass cost)."""

from __future__ import annotations

import time
from collections.abc import Iterable

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.runner import Runner
from rc64.store.records import Record


class _Busy(Pass):
    name = "busy"
    stage = "analysis"
    needs = frozenset()
    produces = frozenset({"busy_mark"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        end = time.process_time() + 0.05
        while time.process_time() < end:
            pass
        yield self.rec("busy_mark", "busy_mark:1", "derived", {"n": 1})


class _Idle(Pass):
    name = "idle"
    stage = "analysis"
    needs = frozenset({"busy_mark"})
    produces = frozenset({"idle_mark"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        yield self.rec("idle_mark", "idle_mark:1", "derived", {"n": 1})


def test_each_pass_that_ran_is_timed() -> None:
    stages = {"load": [], "analysis": [_Busy(), _Idle()], "finish": []}
    res = Runner(stages, RunContext(b"", "t.prg", {"entries": []}, {}, {})).run()
    # (the provenance step after the fixpoint is timed as a pass too)
    assert set(res.pass_seconds) == {"busy", "idle", "provenance"}
    assert res.pass_seconds["busy"] >= 0.05
    assert abs(sum(res.pass_seconds.values()) - res.cpu_seconds) <= 0.05 * res.cpu_seconds + 0.01


class _Once(Pass):
    """Needs nothing that changes after round 1, so the runner skips it from round 2 on."""

    name = "once"
    stage = "analysis"
    needs = frozenset({"busy_mark"})
    produces = frozenset({"once_mark"})
    calls = 0

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        type(self).calls += 1
        yield self.rec("once_mark", "once_mark:1", "derived", {"n": 1})


def test_time_is_summed_over_the_rounds_a_pass_ran() -> None:
    stages = {"load": [], "analysis": [_Busy(), _Once()], "finish": []}
    res = Runner(stages, RunContext(b"", "t.prg", {"entries": []}, {}, {})).run()
    assert res.rounds >= 2 and _Once.calls == 1  # skipped in the later rounds
    assert set(res.pass_seconds) == {"busy", "once", "provenance"}

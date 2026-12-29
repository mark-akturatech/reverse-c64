"""Parallel propagation computes the same records as the serial loop (any
schedule). Every SCC is forced through the worker pool, and a schedule that ignores the
dependency order still gives the serial records: the merge-time input check reruns any SCC that
was computed from inputs the serial loop would not have given it."""

from __future__ import annotations

import shutil
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run, run_snapshot
from rc64 import pipeline
from rc64.analyze.state import sweep
from rc64.load import roms
from rc64.store.workspace import Workspace

pytestmark = needs_kickass

PROGRAMS = ["mutual_recursion", "calls_three", "counter_many_callers", "table_dispatch_six"]


def _records(res: Any) -> dict[str, tuple[Any, ...]]:
    return {r.id: (r.type, r.authority, r.data, r.supports) for r in res.view.all()}


def _again(r: Ran, tmp: Path, jobs: int) -> dict[str, tuple[Any, ...]]:
    shutil.copytree(r.ws.root, tmp / "ws")
    saved = roms.search_dirs
    roms.search_dirs = list
    try:
        res = pipeline.analyze(Workspace(tmp / "ws"), settings={"jobs": jobs})
    finally:
        roms.search_dirs = saved
    return _records(res)


@pytest.fixture
def every_scc_in_the_pool(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    monkeypatch.setattr(sweep, "PARALLEL_MIN_INS", 0)
    stats = {"parallel": 0, "rerun": 0}
    orig = sweep.Sweep._schedule

    def counted(self: Any, *a: Any) -> None:
        self.sweep_stats = Counter()
        orig(self, *a)
        for k in stats:
            stats[k] += self.sweep_stats[k]

    monkeypatch.setattr(sweep.Sweep, "_schedule", counted)
    return stats


@pytest.mark.parametrize("name", PROGRAMS)
def test_parallel_equals_serial(name: str, tmp_path: Path, every_scc_in_the_pool: Any) -> None:
    r = run(name)
    assert _again(r, tmp_path, 4) == _records(r.res)
    assert every_scc_in_the_pool["parallel"] > 0


def test_parallel_equals_serial_on_a_snapshot(tmp_path: Path, every_scc_in_the_pool: Any) -> None:
    r = run_snapshot("snap_banks_basic")
    assert _again(r, tmp_path, 4) == _records(r.res)


def test_a_schedule_that_ignores_dependencies_is_corrected(
    tmp_path: Path, every_scc_in_the_pool: dict[str, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    patched = sweep.Sweep._schedule

    def eager(self: Any, units: Any, need: list[int], *rest: Any) -> None:
        patched(self, units, [-1] * len(need), *rest)  # dispatch everything at once

    monkeypatch.setattr(sweep.Sweep, "_schedule", eager)
    r = run("calls_three")
    assert _again(r, tmp_path, 4) == _records(r.res)
    assert every_scc_in_the_pool["rerun"] > 0


def _dies(comp: list[int], given: Any) -> Any:
    import os

    os._exit(1)  # a worker killed in the middle of its task (out of memory, a signal)


def test_a_dead_worker_does_not_hang_the_sweep() -> None:
    class Bare:
        sweep_stats: Counter[str] = Counter()

    done: list[list[int]] = []
    units = [[1], [2], [3]]
    sweep.Sweep._schedule(
        Bare(),  # type: ignore[arg-type]
        units,
        [-1, -1, -1],
        [True, True, True],
        2,
        _dies,
        lambda comp: None,
        done.append,
        lambda comp, g, res: True,
        lambda comp: False,
    )
    assert done == units and Bare.sweep_stats["rerun"] == 3

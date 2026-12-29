"""Runs come and go: after `rc64 trace --drop` and a new analysis no record remains
that only the dropped run supported, and with traces present a `--cache` warm start writes the
records a cold run does (also when the trace was added after the cache was written)."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import run
from rc64 import pipeline
from rc64.analyze import cache
from rc64.cli import main
from rc64.load import roms
from rc64.store.workspace import Workspace
from rc64.trace import tracefile
from rc64.trace.tracefile import Trace, Transfer
from tracehelp import addr, hand_trace, machine_trace

pytestmark = needs_kickass
RAN = ("start", "start+3", "start+4", "over", "odd+2", "odd+5", "odd+8")
HIDDEN = ("hidden", "again", "again+3", "again+4", "again+6")


@pytest.fixture(autouse=True)
def _no_roms(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(roms, "search_dirs", list)


def _records(res: Any) -> dict[str, tuple[Any, ...]]:
    return {
        r.id: (r.type, r.authority, r.data, r.supports)
        for r in res.view.all()
        if r.type != "lineage"  # (what changed since the analysis before: not a fact of this one)
    }


def _ws(base: Any, root: Path, traces: dict[str, Trace]) -> Workspace:
    shutil.copytree(base.ws.root, root)
    ws = Workspace(root)
    for name, tr in traces.items():
        tracefile.save(tr, ws.trace_dir / f"{name}{tracefile.SUFFIX}")
    return ws


def _names(value: Any) -> set[str]:
    """Every run a record's data names (`runs` lists, at any depth)."""
    out: set[str] = set()
    if isinstance(value, dict):
        for k, v in value.items():
            out |= set(v) if k == "runs" else _names(v)
    elif isinstance(value, list):
        for v in value:
            out |= _names(v)
    return out


def test_a_dropped_run_leaves_no_record_only_it_supported(tmp_path: Path) -> None:
    base = run("trace_hidden")
    hidden = base.sym("hidden")
    first = hand_trace(base, "vice", RAN)
    second = hand_trace(base, "vice", RAN + HIDDEN)
    second.phases[0].transfers[addr(base, "odd+8")] = Transfer("jmp_ind", 0xFB, {hidden})
    ws = _ws(base, tmp_path / "ws", {"a": first, "b": second})
    both = pipeline.analyze(ws)
    assert "b" in {n for r in both.view.all() for n in _names(r.data)}
    assert any(r.data["addr"] == f"${hidden:04X}" for r in both.view.of("ins"))
    assert main(["trace", str(ws.root), "--drop", "b"]) == 0
    after = pipeline.analyze(ws)
    assert {n for r in after.view.all() for n in _names(r.data)} == {"a"}
    covered = [
        r
        for r in after.view.of("trace_exec")
        if int(r.data["start"][1:], 16) <= hidden < int(r.data["end"][1:], 16)
    ]
    assert covered == []
    ids = {r.id for r in after.view.all()}
    assert all(s in ids for r in after.view.all() for s in r.supports if s.startswith("trace_"))
    # exactly the analysis of a workspace that never had the run: the static verdict is back
    never = pipeline.analyze(_ws(base, tmp_path / "never", {"a": first}))
    assert _records(after) == _records(never)
    (o,) = [
        r
        for r in after.view.of("object")
        if int(r.data["start"][1:], 16) <= hidden < int(r.data["end"][1:], 16)
    ]
    assert (o.data["class"], o.data.get("kind")) == ("data", base.obj(hidden).data.get("kind"))
    # and with the last run dropped, the analysis of a workspace with no trace at all
    assert main(["trace", str(ws.root), "--drop", "a"]) == 0
    assert _records(pipeline.analyze(ws)) == _records(base.res)
    pipeline.build(ws)
    assert pipeline.verify_workspace(ws).result.status.name == "PASS"


def test_a_warm_start_with_traces_equals_a_cold_one(tmp_path: Path) -> None:
    base = run("trace_dispatch")
    events = [{"frame": 1 + 2 * i, "joy2": [m]} for i, m in enumerate(("up", "left"))]
    tr = machine_trace(base, 6, events)
    cold = pipeline.analyze(_ws(base, tmp_path / "cold", {"m": tr}))
    assert not (tmp_path / "cold" / ".rc64" / cache.FILE).exists()
    assert cold.view.of("trace_exec") and cold.view.of("exec_head") == []
    # the cache written with the trace present, then a rerun with no change
    ws = _ws(base, tmp_path / "warm", {"m": tr})
    assert pipeline.analyze(ws, use_cache=True).log[0] == "cold run: no cache"
    warm = pipeline.analyze(ws, use_cache=True)
    assert warm.log[0].startswith("warm start")
    assert _records(warm) == _records(cold)
    # the cache written before any trace, then the trace added: kept results still hold only
    # where they answer the same questions
    late = _ws(base, tmp_path / "late", {})
    pipeline.analyze(late, use_cache=True)
    tracefile.save(tr, late.trace_dir / f"m{tracefile.SUFFIX}")
    added = pipeline.analyze(late, use_cache=True)
    assert added.log[0].startswith("warm start")
    assert _records(added) == _records(cold)
    assert _records(added) != _records(base.res)


def test_a_warm_start_with_an_observed_trace_equals_a_cold_one(tmp_path: Path) -> None:
    base = run("trace_hidden")
    tr = hand_trace(base, "vice", RAN + HIDDEN)
    cold = pipeline.analyze(_ws(base, tmp_path / "cold", {"v": tr}))
    late = _ws(base, tmp_path / "late", {})
    pipeline.analyze(late, use_cache=True)
    tracefile.save(tr, late.trace_dir / f"v{tracefile.SUFFIX}")
    warm = pipeline.analyze(late, use_cache=True)
    assert warm.log[0].startswith("warm start")
    assert _records(warm) == _records(cold)
    assert cold.view.of("exec_head") and cold.view.get(f"exec_head:${base.sym('hidden'):04X}")

"""Warm start: with --cache a rerun keeps earlier computations only where
they still hold, so its records equal a cold run's, after a new directive as well as with no
change. Without --cache nothing is read or written."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from conftest import needs_kickass
from programs import run_snapshot
from rc64 import pipeline
from rc64.analyze import cache
from rc64.analyze.util import hx
from rc64.load import roms
from rc64.store.workspace import Workspace

pytestmark = needs_kickass


def _analyze(ws: Workspace, use_cache: bool = True) -> Any:
    saved = roms.search_dirs
    roms.search_dirs = list
    try:
        return pipeline.analyze(ws, use_cache=use_cache)
    finally:
        roms.search_dirs = saved


def _records(res: Any) -> dict[str, tuple[Any, ...]]:
    return {r.id: (r.type, r.authority, r.data, r.supports) for r in res.view.all()}


def _copy(src: Workspace, dst: Path) -> Workspace:
    shutil.copytree(src.root, dst)
    return Workspace(dst)


def _pin_entry(ws: Workspace, addr: int) -> None:
    ws.directives_path.write_text(json.dumps({"entries": [hx(addr)]}))


def test_without_cache_nothing_is_written(tmp_path: Path) -> None:
    r = run_snapshot("snap_warm")
    assert not (r.ws.dir / cache.FILE).exists()
    assert not any(line.startswith(("warm start", "cold run")) for line in r.res.log)


def test_a_rerun_with_no_change_is_warm_and_identical(tmp_path: Path) -> None:
    r = run_snapshot("snap_warm")
    ws = _copy(r.ws, tmp_path / "ws")
    assert _analyze(ws).log[0] == "cold run: no cache"
    res = _analyze(ws)
    assert res.log[0].startswith("warm start")
    assert _records(res) == _records(r.res)


def test_a_new_directive_warm_equals_cold(tmp_path: Path) -> None:
    r = run_snapshot("snap_warm")
    orphan = r.sym("orphan")
    warm_ws = _copy(r.ws, tmp_path / "warm")
    cold_ws = _copy(r.ws, tmp_path / "cold")
    _analyze(warm_ws)  # writes the cache, before the directive
    _pin_entry(warm_ws, orphan)
    _pin_entry(cold_ws, orphan)
    warm = _analyze(warm_ws)
    cold = _analyze(cold_ws, use_cache=False)
    assert warm.log[0].startswith("warm start")
    assert not (cold_ws.dir / cache.FILE).exists()
    assert f"r:{hx(orphan)}" in {x.id for x in warm.view.of("routine")}
    assert _records(warm) == _records(cold)
    assert _records(warm) != _records(r.res)


def _propose(ws: Workspace, entries: list[dict[str, Any]]) -> None:
    from rc64.proposals.commands import proposal_id  # noqa: PLC0415

    filed = []
    for e in entries:
        e = {"args": {}, "evidence": [], **e}
        filed.append({"id": proposal_id(e), **e})
    ws.write_json(ws.semantics_path, {"_version": 2, "_proposals": filed}, "semantics")


def test_a_new_proposal_warm_equals_cold(tmp_path: Path) -> None:
    r = run_snapshot("snap_warm")
    orphan = hx(r.sym("orphan"))
    code = {"command": "code", "addr": orphan, "evidence": [f"island:{orphan}"], "author": "t"}
    warm_ws = _copy(r.ws, tmp_path / "warm")
    cold_ws = _copy(r.ws, tmp_path / "cold")
    _analyze(warm_ws)  # writes the cache, before the proposal
    _propose(warm_ws, [code])
    _propose(cold_ws, [code])
    warm = _analyze(warm_ws)
    cold = _analyze(cold_ws, use_cache=False)
    assert warm.log[0].startswith("warm start")
    (out,) = warm.view.of("proposal_outcome")
    assert out.data["outcome"] == "accepted"
    entry = warm.view.get(f"entry:{orphan}")
    assert entry is not None and entry.authority == "inferred"
    assert _records(warm) == _records(cold)
    assert _records(warm) != _records(r.res)
    # retracted: the third warm run equals the first cold run, but for the two outcomes
    pid = out.data["proposal"]
    _propose(warm_ws, [code, {"command": "retract", "ref": pid, "author": "t"}])
    third = _records(_analyze(warm_ws))
    outcomes = {k for k, v in third.items() if v[0] == "proposal_outcome"}
    assert len(outcomes) == 2 and third[f"outcome:{pid}"][2]["reason"] == "retracted"
    assert {k: v for k, v in third.items() if k not in outcomes} == _records(r.res)


def test_a_replaced_input_is_a_cold_run(tmp_path: Path) -> None:
    r = run_snapshot("snap_warm")
    ws = _copy(r.ws, tmp_path / "ws")
    _analyze(ws)
    proj = json.loads((ws.dir / "project.json").read_text())
    proj["sha256"] = "0" * 64
    (ws.dir / "project.json").write_text(json.dumps(proj))
    assert _analyze(ws).log[0] == "cold run: input changed"

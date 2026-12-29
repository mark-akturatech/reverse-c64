"""`rc64 run` in a workspace: refuses stale facts, never writes the store, saves stably."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

import pytest

from conftest import needs_kickass
from programs import run
from rc64.analyze.util import hx
from rc64.cli import main
from rc64.load import roms
from rc64.store.workspace import Workspace

pytestmark = needs_kickass


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Workspace:
    monkeypatch.setattr(roms, "search_dirs", list)
    r = run("callee_sets_01")
    shutil.copytree(r.ws.root, tmp_path / "ws")
    return Workspace(tmp_path / "ws")


def _hashes(ws: Workspace) -> dict[str, str]:
    return {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in (ws.facts_path, ws.semantics_path, ws.unknowns_path)
        if p.is_file()
    }


def test_check_agrees_and_exits_zero(ws: Workspace, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["run", "r:$080E", "--check", "-w", str(ws.root)]) == 0
    out = capsys.readouterr().out
    assert "exit: returned" in out and out.rstrip().endswith("check: agrees")


def test_stale_facts_are_refused(ws: Workspace, capsys: pytest.CaptureFixture[str]) -> None:
    later = ws.facts_path.stat().st_mtime + 10
    os.utime(ws.input_path, (later, later))
    assert main(["run", "r:$080E", "-w", str(ws.root)]) != 0
    assert "rc64 analyze" in capsys.readouterr().err


def test_save_writes_only_the_run_file(ws: Workspace, capsys: pytest.CaptureFixture[str]) -> None:
    before = _hashes(ws)
    args = ["run", "r:$080E", "--save", "--json", "-w", str(ws.root)]
    assert main(args) == 0
    rep = json.loads(capsys.readouterr().out)
    assert (rep["authority"], rep["source"]) == ("observed", "sandbox")
    (saved,) = sorted((ws.dir / "runs").iterdir())
    assert saved.name.startswith("080E-") and saved.suffix == ".json"
    first = saved.read_bytes()
    assert main(args) == 0
    capsys.readouterr()
    assert [p.name for p in (ws.dir / "runs").iterdir()] == [saved.name]
    assert saved.read_bytes() == first and _hashes(ws) == before


def test_unknown_context_exits_non_zero(ws: Workspace, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["run", "r:$080E", "--context", "nope", "-w", str(ws.root)]) != 0
    assert "its contexts" in capsys.readouterr().err


def test_set_and_then(ws: Workspace, capsys: pytest.CaptureFixture[str]) -> None:
    r = run("callee_sets_01")
    bank = hx(r.sym("bank_out"))
    args = ["run", bank, "--then", bank, "--times", "3", "--set", "A=$12", "--json"]
    assert main([*args, "-w", str(ws.root)]) == 0
    rep = json.loads(capsys.readouterr().out)
    assert len(rep["runs"]) == 4
    assert {"what": "A", "abstract": None, "value": "$12", "reason": "command line"} in (
        rep["seeding"]
    ) or any(c["what"] == "A" and c["reason"] == "command line" for c in rep["seeding"])

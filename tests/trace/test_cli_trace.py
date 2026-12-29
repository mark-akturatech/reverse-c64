"""`rc64 trace`: a run writes one trace file and leaves the facts alone, `--list`
shows it, `--drop` removes it, and the same seed twice gives files equal but for the date."""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import pytest

from conftest import needs_kickass
from programs import run
from rc64.cli import main
from rc64.load import roms
from rc64.store.workspace import Workspace
from rc64.trace import tracefile

pytestmark = needs_kickass


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Workspace:
    monkeypatch.setattr(roms, "search_dirs", list)
    r = run("trace_dispatch")
    shutil.copytree(r.ws.root, tmp_path / "ws")
    return Workspace(tmp_path / "ws")


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_a_run_writes_one_file_and_leaves_the_facts(
    ws: Workspace, capsys: pytest.CaptureFixture[str]
) -> None:
    before = _sha(ws.facts_path)
    assert main(["trace", str(ws.root), "--backend", "machine", "--frames", "6"]) == 0
    out = capsys.readouterr().out
    assert "machine-1: 6 of 6 frames" in out and "rc64 analyze" in out
    (p,) = tracefile.files(ws.trace_dir)
    assert p.name == f"machine-1{tracefile.SUFFIX}"
    assert _sha(ws.facts_path) == before
    tr = tracefile.load(p)
    assert tr.recorder == "machine" and tr.evidence == "simulated"
    assert tr.input_sha256 == ws.project()["sha256"]
    assert main(["trace", str(ws.root), "--list"]) == 0
    listed = capsys.readouterr().out
    assert "machine-1" in listed and "6/6" in listed and "none" in listed
    assert main(["trace", str(ws.root), "--drop", "machine-1"]) == 0
    assert tracefile.files(ws.trace_dir) == []
    assert main(["trace", str(ws.root), "--drop", "machine-1"]) == 1


def test_the_same_seed_twice_gives_files_equal_but_for_the_date(ws: Workspace) -> None:
    for name in ("a", "b"):
        args = ["trace", str(ws.root), "--random", "7", "--frames", "8", "--name", name]
        assert main(args) == 0
    a, b = (tracefile.load(p).to_json() for p in tracefile.files(ws.trace_dir))
    a.pop("date"), b.pop("date")
    assert a == b
    assert a["script"]["source"] == "random:7"
    assert main(["trace", str(ws.root), "--name", "a", "--frames", "2"]) == 2  # (taken)


def test_a_bad_script_saves_nothing(
    ws: Workspace, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "s.json"
    bad.write_text('{"events": [{"frame": 9}, {"frame": 3}]}')
    assert main(["trace", str(ws.root), "--input", str(bad)]) == 2
    assert "comes after frame 9" in capsys.readouterr().err
    assert tracefile.files(ws.trace_dir) == []

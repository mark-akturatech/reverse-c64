"""`rc64 workspace move`: the workspace and the paths inside it go together."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from rc64 import cli


def _workspace(root: Path) -> None:
    (root / ".rc64/run").mkdir(parents=True)
    (root / ".rc64/ai").mkdir()
    (root / ".rc64/project.json").write_text("{}")
    rows = {"ws": str(root), "in": f"{root}/input/a.prg", "other": f"{root}-old/x"}
    (root / ".rc64/run/events.jsonl").write_text(json.dumps(rows) + "\n")
    (root / ".rc64/ai/link").symlink_to(root / ".rc64/run")


def test_the_paths_inside_follow(tmp_path: Path) -> None:
    old, new = tmp_path / "output/f", tmp_path / "work/f"
    _workspace(old)
    assert cli.main(["workspace", "move", str(old), str(new)]) == 0
    got = json.loads((new / ".rc64/run/events.jsonl").read_text())
    assert got == {"ws": str(new), "in": f"{new}/input/a.prg", "other": f"{old}-old/x"}
    assert (new / ".rc64/ai/link/events.jsonl").is_file() and not old.exists()


def test_what_is_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    old = tmp_path / "f"
    _workspace(old)
    (old / ".rc64/run/lock").write_text(json.dumps({"pid": os.getpid(), "at": "now"}))
    assert cli.main(["workspace", "move", str(old), str(tmp_path / "g")]) == 1
    assert "holds" in capsys.readouterr().err and old.is_dir()
    (old / ".rc64/run/lock").unlink()
    (tmp_path / "g").mkdir()
    assert cli.main(["workspace", "move", str(old), str(tmp_path / "g")]) == 1
    assert cli.main(["workspace", "move", str(tmp_path / "g"), str(tmp_path / "h")]) == 1

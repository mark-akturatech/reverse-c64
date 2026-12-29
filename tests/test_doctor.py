from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import fake_tool
from rc64 import toolchain
from rc64.cli import main

REQUIRED = [n for n, (req, _) in toolchain.TOOLS.items() if req]
OPTIONAL = [n for n, (req, _) in toolchain.TOOLS.items() if not req]


def _bin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, names: list[str]) -> None:
    for name in names:
        fake_tool(tmp_path, name, f"{name} version 1.2")
    monkeypatch.setenv("PATH", str(tmp_path))


def test_all_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _bin(tmp_path, monkeypatch, REQUIRED + OPTIONAL)
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert len(out) == len(toolchain.TOOLS)
    assert all("version 1.2" in line for line in out)


def test_required_missing_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _bin(tmp_path, monkeypatch, [n for n in REQUIRED + OPTIONAL if n != "kickass"])
    assert main(["doctor"]) != 0
    line = next(ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("kickass"))
    assert "required" in line and "missing" in line


def test_optional_missing_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _bin(tmp_path, monkeypatch, REQUIRED)
    assert main(["doctor"]) == 0
    line = next(ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("64tass"))
    assert "optional" in line and "missing" in line


def test_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _bin(tmp_path, monkeypatch, REQUIRED)
    assert main(["doctor", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert set(data) == set(toolchain.TOOLS)
    assert data["kickass"] == {
        "present": True,
        "required": True,
        "path": str(tmp_path / "kickass"),
        "version": "kickass version 1.2",
    }
    assert data["acme"] == {"present": False, "required": False, "path": None, "version": None}

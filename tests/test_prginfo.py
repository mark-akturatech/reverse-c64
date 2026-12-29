from __future__ import annotations

import sys
from pathlib import Path

import pytest

from conftest import DATA

sys.path.insert(0, str(Path(__file__).parents[1] / "tools"))
import prginfo  # noqa: E402


def test_basic_stub_and_sys_target() -> None:
    r = prginfo.info(DATA / "verify" / "hello.prg")
    assert (r.load, r.end, r.size) == (0x0801, 0x0821, 35)
    assert [(ln.number, ln.sys_target) for ln in r.basic] == [(10, 2064)]
    assert r.sys_target == 0x0810


def test_load_at_0800_with_leading_zero(tmp_path: Path) -> None:
    stub = bytes([0x0E, 0x08, 0x0A, 0x00, 0x9E, 0x20, 0x28]) + b"4096)" + bytes([0, 0, 0])
    (tmp_path / "p.prg").write_bytes(bytes([0x00, 0x08, 0x00]) + stub)
    assert prginfo.info(tmp_path / "p.prg").sys_target == 4096


def test_machine_code_has_no_basic(tmp_path: Path) -> None:
    (tmp_path / "m.prg").write_bytes(bytes([0x00, 0xC0, 0x60]))
    r = prginfo.info(tmp_path / "m.prg")
    assert r.basic == [] and r.sys_target is None


def test_cli_prints_entry(capsys: pytest.CaptureFixture[str]) -> None:
    assert prginfo.main([str(DATA / "verify" / "hello.prg")]) == 0
    out = capsys.readouterr().out
    assert "load    $0801-$0821" in out and "entry   $0810" in out

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import DATA, needs_kickass
from rc64 import verify
from rc64.cli import main

HELLO_ASM = DATA / "verify" / "hello.asm"
HELLO_PRG = DATA / "verify" / "hello.prg"


def test_diff_maps_offsets_to_addresses() -> None:
    expected = bytes([0x00, 0xC0, 1, 2, 3])
    actual = bytes([0x01, 0xC0, 1, 9])
    diffs = verify.diff(expected, actual)
    assert diffs == [
        verify.Diff(0, "load+0", 0x00, 0x01),
        verify.Diff(3, "$C001", 2, 9),
        verify.Diff(4, "$C002", 3, None),
    ]


def test_diff_stops_at_ten() -> None:
    assert len(verify.diff(bytes(40), bytes([0, 0]) + bytes([1]) * 38)) == verify.MAX_DIFFS


def test_report_fail_lists_addresses() -> None:
    text = verify.report(verify.compare(bytes([0, 0xC0, 1]), bytes([0, 0xC0, 2])))
    assert text.startswith("FAIL")
    assert "$C000  01 -> 02" in text


def test_exit_codes_are_distinct() -> None:
    codes = {s.exit_code for s in verify.Status}
    assert len(codes) == 3 and verify.Status.PASS.exit_code == 0


@needs_kickass
def test_pass(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["verify", str(HELLO_ASM), "--against", str(HELLO_PRG)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("PASS") and verify.sha256(HELLO_PRG.read_bytes()) in out


@needs_kickass
def test_pass_with_source_directory(tmp_path: Path) -> None:
    (tmp_path / "main.asm").write_bytes(HELLO_ASM.read_bytes())
    assert main(["verify", str(tmp_path), "--against", str(HELLO_PRG)]) == 0


@needs_kickass
def test_fail(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ref = bytearray(HELLO_PRG.read_bytes())
    ref[0x12] ^= 0xFF  # inside the routine at $0810 + 1
    (tmp_path / "ref.prg").write_bytes(bytes(ref))
    code = main(["verify", str(HELLO_ASM), "--against", str(tmp_path / "ref.prg")])
    out = capsys.readouterr().out
    assert code == verify.Status.FAIL.exit_code
    assert out.startswith("FAIL")
    assert "$0811" in out


@needs_kickass
def test_error(capsys: pytest.CaptureFixture[str]) -> None:
    broken = DATA / "verify" / "broken.asm"
    code = main(["verify", str(broken), "--against", str(HELLO_PRG)])
    out = capsys.readouterr().out
    assert code == verify.Status.ERROR.exit_code
    assert out.startswith("ERROR") and "Error" in out


def test_missing_reference_is_an_error(tmp_path: Path) -> None:
    code = main(["verify", str(HELLO_ASM), "--against", str(tmp_path / "none.prg")])
    assert code == verify.Status.ERROR.exit_code


@needs_kickass
def test_raw_pass(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["verify", "--raw", str(HELLO_PRG)]) == 0
    assert capsys.readouterr().out.startswith("PASS")


def test_raw_refuses_header_only(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "empty.prg").write_bytes(b"\x01\x08")
    assert main(["verify", "--raw", str(tmp_path / "empty.prg")]) == verify.Status.ERROR.exit_code
    assert capsys.readouterr().out.startswith("ERROR")


def test_usage_errors() -> None:
    assert main(["verify"]) == verify.Status.ERROR.exit_code
    assert main(["verify", "x.asm"]) == verify.Status.ERROR.exit_code
    assert main(["verify", "x.asm", "--raw", "y.prg"]) == verify.Status.ERROR.exit_code

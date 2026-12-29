from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from conftest import DATA, fake_tool, needs_kickass
from rc64 import toolchain


def test_command_line_is_pinned() -> None:
    assert toolchain.command_for("main.asm", "/usr/bin/kickass") == [
        "/usr/bin/kickass",
        "main.asm",
        "-o",
        "rc64-out/main.prg",
        "-symbolfile",
        "-symbolfiledir",
        "rc64-out",
        "-debugdump",
        "-vicesymbols",
    ]


def test_error_lines_drop_chatter_and_keep_five() -> None:
    output = "\n".join(
        [
            "//------",
            "//   Kick Assembler v5.25 by Mads Nielsen",
            "Output dir: /tmp/x",
            "parsing",
            "",
            "*=$c000",
            " lda #",
            "      ^",
            "",
            "Error: Syntax error",
            "at line 2, column 7 in bad.asm",
            "one line too many",
        ]
    )
    assert toolchain._error_lines(output) == [
        "*=$c000",
        " lda #",
        "      ^",
        "Error: Syntax error",
        "at line 2, column 7 in bad.asm",
    ]


def test_version_line_extraction() -> None:
    assert toolchain._version_from("OPENCBM: failed!\nc1541 (VICE 3.10)\n") == "c1541 (VICE 3.10)"
    assert toolchain._version_from("//   Kick Assembler v5.25   \n") == "Kick Assembler v5.25"
    assert toolchain._version_from("no version here") is None


def test_probe_reports_path_and_version(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_tool(tmp_path, "64tass", "64tass Turbo Assembler Macro V1.59")
    monkeypatch.setenv("PATH", str(tmp_path))
    status = toolchain.probe("64tass")
    assert status.present and not status.required
    assert status.path == str(tmp_path / "64tass")
    assert status.version == "64tass Turbo Assembler Macro V1.59"
    assert toolchain.probe("kickass") == toolchain.ToolStatus("kickass", True, False, None, None)


def test_assemble_without_kickass_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(toolchain.ToolchainError):
        toolchain.assemble(DATA / "verify" / "hello.asm", tmp_path / "out")


@needs_kickass
def test_assemble_builds_prg_and_symbols(tmp_path: Path) -> None:
    result = toolchain.assemble(DATA / "verify" / "hello.asm", tmp_path)
    assert result.ok, result.errors
    assert result.version == toolchain.version()
    assert result.prg == tmp_path / "hello.prg"
    assert result.sym == tmp_path / "hello.sym"
    assert result.prg.read_bytes() == (DATA / "verify" / "hello.prg").read_bytes()
    assert "start" in result.sym.read_text()
    assert result.errors == []


@needs_kickass
def test_recorded_command_reproduces_the_prg(tmp_path: Path) -> None:
    result = toolchain.assemble(DATA / "verify" / "hello.asm", tmp_path / "first")
    assert result.ok and result.prg is not None
    copy = tmp_path / "copy"
    copy.mkdir()
    (copy / "hello.asm").write_bytes((DATA / "verify" / "hello.asm").read_bytes())
    (copy / toolchain.OUT_DIR).mkdir()
    subprocess.run(result.command, cwd=copy, check=True, capture_output=True)
    again = copy / toolchain.OUT_DIR / "hello.prg"
    assert again.read_bytes() == result.prg.read_bytes()


@needs_kickass
def test_broken_source_fails_loudly(tmp_path: Path) -> None:
    (tmp_path / "broken.prg").write_bytes(b"stale")
    result = toolchain.assemble(DATA / "verify" / "broken.asm", tmp_path)
    assert not result.ok
    assert result.returncode != 0
    assert result.prg is None
    assert 0 < len(result.errors) <= toolchain.ERROR_LINES
    assert any("Error" in line for line in result.errors)
    assert not (tmp_path / "broken.prg").exists()
    assert "rc64-kick-" not in "".join(result.errors)


@needs_kickass
def test_missing_source_is_a_failed_build(tmp_path: Path) -> None:
    result = toolchain.assemble(tmp_path / "nope.asm", tmp_path / "out")
    assert not result.ok
    assert result.errors and "not found" in result.errors[0]


@needs_kickass
def test_label_flags_do_not_change_the_bytes(tmp_path: Path) -> None:
    src = tmp_path / "t.asm"
    src.write_text("*=$c000\nstart: lda #1\n    sta $d020\n    jmp start\n")
    b = toolchain.assemble(src, tmp_path / "with")
    assert b.ok and b.prg and b.dbg and b.vs
    plain = [toolchain.kickass_path(), "t.asm", "-o", "plain.prg"]
    subprocess.run(plain, cwd=tmp_path, check=True, capture_output=True)
    assert (tmp_path / "plain.prg").read_bytes() == b.prg.read_bytes()
    dbg = b.dbg.read_text()
    assert str(tmp_path / "t.asm") in dbg and "rc64-kick-" not in dbg
    assert "al C:c000 .start" in b.vs.read_text()

"""P00 input: the program behind PC64's header, its C64 name, what is refused."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rc64.cli import main
from rc64.load import formats, p00
from rc64.store.workspace import Workspace

# 10 SYS2061, then: inc $d020 / jmp *-3
PRG = bytes.fromhex("0108 0b08 0a00 9e 32303631 00 0000 ee20d0 4c0d08".replace(" ", ""))


def wrap(prg: bytes = PRG, name: bytes = b"MY GAME", record: int = 0) -> bytes:
    return b"C64File\0" + name.ljust(16, b"\0") + b"\0" + bytes([record]) + prg


def test_the_program_starts_behind_the_header() -> None:
    img = formats.load(Path("a.p00"), wrap())
    assert (img.format, img.load_address, img.raw) == ("prg", 0x0801, PRG)
    assert formats.detect(Path("anything.bin"), wrap()) == "p00"  # (by magic, whatever its name)
    assert p00.read("a.p00", wrap()).name == "my game"


@pytest.mark.parametrize(
    ("name", "data", "said"),
    [
        ("a.p00", PRG, "does not begin with `C64File`"),
        ("a.p00", wrap(record=20), "REL file"),
        ("a.r00", wrap(), "REL file"),
        ("a.s00", wrap(), "SEQ file"),
        ("a.p00", wrap()[:20], "header is cut short"),
        ("a.p00", wrap(b"\x01\x08"), "no program after its header"),
        ("a.p00", wrap()[:24] + b"\x01\x00" + PRG, "header is damaged"),
    ],
)
def test_what_is_no_program_is_refused(
    name: str, data: bytes, said: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / name).write_bytes(data)
    assert main(["init", str(tmp_path / "ws"), str(tmp_path / name)]) == 2
    assert said in capsys.readouterr().err
    assert not (tmp_path / "ws").exists()


def test_the_workspace_holds_the_program_and_the_name(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from rc64.start import search  # noqa: PLC0415

    (tmp_path / "game.p00").write_bytes(wrap())
    assert main(["init", str(tmp_path / "ws"), str(tmp_path / "game.p00")]) == 0
    ws = Workspace.find(tmp_path / "ws")
    proj = ws.project()
    assert proj["format"] == "prg" and proj["input"] == "input/game.prg"
    assert ws.input_path.read_bytes() == PRG
    prov = proj["provenance"]
    assert prov["c64_name"] == "my game" and prov["original"]["file"] == "game.p00"
    assert (ws.dir / prov["original"]["path"]).read_bytes() == wrap()
    name, data = search.original(ws)
    assert search._program(ws, name, data)[:3] == ("prg", None, PRG)
    assert main(["analyze", str(ws.root)]) == 0
    capsys.readouterr()
    assert main(["status", str(ws.root)]) == 0
    assert "C64 file name my game" in capsys.readouterr().out


def test_a_load_keeps_the_name(tmp_path: Path) -> None:
    (tmp_path / "game.p00").write_bytes(wrap())
    args = ["load", str(tmp_path / "ws"), str(tmp_path / "game.p00"), "--profile-frames", "0"]
    assert main(args) == 0
    prov = json.loads((tmp_path / "ws" / ".rc64" / "project.json").read_text())["provenance"]
    assert prov["route"] == "as_is" and prov["why"] == "nothing to unpack"
    assert prov["c64_name"] == "my game" and prov["original"]["file"] == "game.p00"

"""A zip as the input: which member is taken, the workspace made from it,
resume with the zip or the bare member, and every refusal. The zips are built here."""

from __future__ import annotations

import json
import random
import zipfile
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from disk_writer import F, image, t64
from programs import assemble
from rc64.cli import main
from rc64.fullrun import runner
from rc64.load import formats, zipped
from rc64.store.workspace import Workspace
from test_crt import _crt, _rom


def prg(load: int, n: int) -> bytes:
    return bytes([load & 0xFF, load >> 8]) + bytes(i * 7 & 0xFF for i in range(n))


def make(path: Path, members: dict[str, bytes], shuffle: int | None = None) -> Path:
    names = list(members)
    if shuffle is not None:
        random.Random(shuffle).shuffle(names)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for n in names:
            z.writestr(n, members[n])
    return path


D64 = image([F("loader", prg(0x0801, 900))])
P00 = b"C64File\0" + b"GAME".ljust(16, b"\0") + bytes(2) + prg(0x0801, 500)
CRT = _crt([(0x8000, _rom(0x2000))], exrom=0, game=1)
STRAY = {
    "readme.txt": b"HELLO, this is the manual of the game.\r\n" * 9,
    "file_id.diz": b"A nice game for your C64\n",
    "crew.nfo": bytes(range(1, 200)),  # a "plausible load address", but no C64 name
    "docs/cover.png": b"\x89PNG\r\n\x1a\n" + bytes(300),
    "README": b"no extension, and only text\n" * 5,
    "__MACOSX/._game.prg": bytes([0, 5, 22, 7]) + bytes(90),
}


@pytest.mark.parametrize(
    ("name", "data", "fmt"),
    [("game.prg", prg(0x0801, 500), "prg"), ("game.crt", CRT, "crt"), ("game.d64", D64, "d64"),
     ("game.t64", t64([("loader", prg(0x0801, 90))]), "t64"),
     ("game.p00", P00, "p00"), ("GAME V1.2", prg(0x0801, 500), "prg"),
     ("sub/game", prg(0xC000, 500), "prg")],
)  # fmt: skip
def test_one_program_beside_stray_files(tmp_path: Path, name: str, data: bytes, fmt: str) -> None:
    z = make(tmp_path / "x.ZIPPED", {**STRAY, name: data})  # (by magic, not by extension)
    assert zipped.is_zip(z)
    got = zipped.pick(z)
    assert (got.member.name, got.member.format, got.data) == (name, fmt, data)
    assert "1 C64 program(s) among 6 member(s)" in got.lines[0] and len(got.lines) == 2


def test_the_choice_is_fixed_and_not_the_zips_order(tmp_path: Path) -> None:
    many = {**STRAY, "z.d64": D64, "a.crt": CRT, "deep/longest.prg": prg(0x0801, 9000),
            "intro.prg": prg(0x0801, 50), "main.prg": prg(0x0801, 5000)}  # fmt: skip
    for seed in range(6):
        got = zipped.pick(make(tmp_path / f"{seed}.zip", many, seed))
        assert got.member.name == "main.prg"
        marked = [ln for ln in got.lines if "->" in ln]
        assert len(marked) == 1 and "main.prg" in marked[0]
        assert all(any(n in ln for ln in got.lines) for n in ("z.d64", "a.crt", "intro.prg"))
        assert any("--member" in ln for ln in got.lines)
    z = tmp_path / "0.zip"
    assert zipped.pick(z, "z.d64").data == D64
    assert zipped.pick(z, "LONGEST.PRG").member.name == "deep/longest.prg"


@pytest.mark.parametrize(
    "names",
    [("Game (Disk 1 Side A).d64", "Game (Disk 1 Side B).d64", "Game (Disk 2 Side A).d64"),
     ("game2.d64", "game10.d64"), ("game.d64", "game_b.d64"), ("s1.d64", "s2.d64")],
)  # fmt: skip
def test_the_first_side_and_the_others_named_as_not_read(
    tmp_path: Path, names: tuple[str, ...]
) -> None:
    disks = {n: image([F(f"file{i}", prg(0x0801, 90 + i))]) for i, n in enumerate(names)}
    for seed in range(4):
        got = zipped.pick(make(tmp_path / f"{seed}.zip", disks, seed))
        assert got.member.name == names[0]
        said = got.lines[-1]
        assert said.startswith("NOT READ") and all(n in said for n in names[1:])


def _encrypted(path: Path) -> Path:
    make(path, {"game.prg": prg(0x0801, 50)})
    b = bytearray(path.read_bytes())
    b[6] |= 1  # the local header's flag, and the central directory's
    b[b.index(b"PK\x01\x02") + 8] |= 1
    path.write_bytes(b)
    return path


def _broken(path: Path, how: str) -> Path:
    data = bytearray(random.Random(1).randbytes(4000))
    data[:2] = b"\x01\x08"
    make(path, {"disk 1.prg": bytes(data), "disk 2.prg": prg(0x0801, 50)})
    b = bytearray(path.read_bytes())
    if how == "cut":
        b = b[: len(b) // 2]
    else:  # a byte inside the first member: its checksum fails
        b[2000] ^= 0xFF
    path.write_bytes(b)
    return path


def _bad(tmp: Path, case: str) -> tuple[Path, str]:
    z = tmp / "in.zip"
    if case == "none":
        return make(z, STRAY), "no C64 program"
    if case == "empty":
        return make(z, {}), "no C64 program"
    if case == "nested":
        inner = make(tmp / "inner.zip", {"game.prg": prg(0x0801, 50)})
        return make(z, {"inner.zip": inner.read_bytes()}), "inside it are not opened"
    if case == "encrypted":
        return _encrypted(z), "encrypted"
    return _broken(z, case), "damaged"


@pytest.mark.parametrize("case", ["none", "empty", "nested", "encrypted", "cut", "flipped"])
def test_refusals_leave_no_workspace(
    tmp_path: Path, case: str, capsys: pytest.CaptureFixture[str]
) -> None:
    z, said = _bad(tmp_path, case)
    ws = tmp_path / "ws"
    for cmd in (["init", str(ws), str(z)], ["pipeline", "plan", str(z), "-w", str(ws)],
                ["pipeline", "run", str(z), "-w", str(ws)],
                ["pipeline", "run", str(z), "-w", str(ws), "--detach"]):  # fmt: skip
        assert main(cmd) == 2, cmd
        assert said in capsys.readouterr().err, cmd
        assert not ws.exists(), cmd


def test_unknown_member_and_member_without_a_zip(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    z = make(tmp_path / "in.zip", {"a/x.prg": prg(0x0801, 50), "b/x.prg": prg(0x0801, 60)})
    ws = tmp_path / "ws"
    assert main(["init", str(ws), str(z), "--member", "nope.prg"]) == 2
    err = capsys.readouterr().err
    assert "no member 'nope.prg'" in err and "a/x.prg" in err
    assert main(["init", str(ws), str(z), "--member", "x.prg"]) == 2
    assert "names 2 members" in capsys.readouterr().err
    bare = tmp_path / "x.prg"
    bare.write_bytes(prg(0x0801, 50))
    assert main(["init", str(ws), str(bare), "--member", "x.prg"]) == 2
    assert "--member applies to a zip" in capsys.readouterr().err
    assert not ws.exists()


def test_a_hostile_zip_fills_no_memory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(zipped, "MAX_INPUT", 100_000)
    z = make(tmp_path / "big.zip", {"big.prg": bytes(200_000)})
    with pytest.raises(zipped.ZipError, match="larger than any C64 input"):
        zipped.pick(z)
    # the stated size a lie: 40 bytes stated, 90,000 packed
    make(z, {"lie.prg": bytes(90_000)})
    b = z.read_bytes().replace((90_000).to_bytes(4, "little"), (40).to_bytes(4, "little"))
    z.write_bytes(b)
    with pytest.raises(zipped.ZipError, match="damaged|not the size"):
        zipped.pick(z)
    monkeypatch.setattr(zipped, "MAX_TOTAL", 150_000)
    make(z, {f"{i}.prg": bytes(60_000) for i in range(3)})
    with pytest.raises(zipped.ZipError, match="unpack to more"):
        zipped.pick(z)


def test_a_path_in_the_zip_is_never_written(tmp_path: Path) -> None:
    data = prg(0xC000, 50)
    z = make(tmp_path / "in.zip", {"../../evil\n.prg": data})
    ws = tmp_path / "deep" / "er" / "ws"
    assert main(["init", str(ws), str(z), "--entry", "$C000"]) == 0
    assert Workspace(ws).input_path.parent == ws / ".rc64" / "input"
    assert Workspace(ws).input_path.name == "evil_.prg"
    assert not list(tmp_path.glob("**/evil\n.prg"))


def test_boot_applies_inside_the_disk(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    two = image([F("one", prg(0x0801, 50)), F("two", prg(0x2000, 60))])
    z = make(tmp_path / "in.zip", {"game.d64": two, "readme.txt": b"hi"})
    ws = tmp_path / "ws"
    assert main(["init", str(ws), str(z), "--boot", "two"]) == 0
    p = Workspace(ws).project()
    assert p["container"]["boot"] == "two" and p["format"] == "d64"
    assert p["zip"]["member"] == "game.d64" and "-> game.d64" in capsys.readouterr().out


def test_other_commands_say_what_a_zip_is(tmp_path: Path) -> None:
    z = make(tmp_path / "in.zip", {"game.prg": prg(0x0801, 50)})
    with pytest.raises(formats.FormatError, match="is a zip"):
        formats.load(z)


def test_resume_with_the_zip_or_the_bare_member(tmp_path: Path) -> None:
    a, b = prg(0x0801, 500), prg(0x0801, 90)
    z = make(tmp_path / "in.zip", {"a.prg": a, "b.prg": b})
    bare, other = tmp_path / "copy.prg", tmp_path / "b.prg"
    bare.write_bytes(a)
    other.write_bytes(b)
    packed_again = make(tmp_path / "again.zip", {"a.prg": a, "new.txt": b"x"})
    ws = tmp_path / "ws"
    assert main(["init", str(ws), str(z)]) == 0

    def check(path: Path, member: str | None = None, at: Path = ws) -> None:
        runner.check_input(runner.Options(ws=at, input=path, member=member))

    check(z)
    check(bare)
    check(packed_again)
    check(z, "a.prg")
    for path, member in ((other, None), (z, "b.prg")):
        with pytest.raises(runner.RunError, match="another input"):
            check(path, member)
    # and a workspace made from the bare file takes the zip; one of another member, its own zip
    ws2, ws3 = tmp_path / "ws2", tmp_path / "ws3"
    assert main(["init", str(ws2), str(bare)]) == 0
    check(z, at=ws2)
    assert main(["init", str(ws3), str(z), "--member", "b.prg"]) == 0
    check(z, at=ws3)
    check(other, at=ws3)


def test_the_run_passes_the_member_and_takes_the_zips_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    z = make(tmp_path / "My Game.zip", {"a.prg": prg(0x0801, 500), "b.prg": prg(0x0801, 90)})
    seen: dict[str, Any] = {}
    monkeypatch.setattr(runner, "run", lambda o, **_k: seen.update(o=o) or 0)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("RC64_RUN_QUEUE", "x")
    assert main(["pipeline", "run", str(z), "--member", "b.prg"]) == 0
    o = seen["o"]
    assert o.ws == tmp_path / "work" / "My_Game"
    assert o.init_args == ["--member", "b.prg"] and o.member == "b.prg"


@needs_kickass
def test_facts_are_those_of_the_bare_file(tmp_path: Path) -> None:
    data = assemble("digest_game")
    (tmp_path / "game.prg").write_bytes(data)
    z = make(tmp_path / "in.zip", {**STRAY, "sub/game.prg": data})
    facts, projects = [], []
    for name, src in (("bare", tmp_path / "game.prg"), ("zip", z)):
        ws = tmp_path / name
        assert main(["init", str(ws), str(src)]) == 0
        assert main(["analyze", str(ws)]) in (0, 1)
        assert main(["build", str(ws)]) == 0
        assert main(["verify", str(ws)]) == 0
        got = json.loads((ws / ".rc64" / "facts.json").read_text())
        for clock in ("seconds", "cpu_seconds", "pass_seconds"):
            got["meta"].pop(clock)
        facts.append(got)
        projects.append({k: v for k, v in Workspace(ws).project().items() if k != "created"})
    assert facts[0] == facts[1]
    zipped_as = projects[1].pop("zip")
    assert projects[0] == projects[1]
    assert zipped_as == {"name": "in.zip", "member": "sub/game.prg",
                         "sha256": zipped.file_sha256(z)}  # fmt: skip
    trees = [{p.relative_to(tmp_path / n): p.read_bytes() for p in (tmp_path / n / "src").rglob("*")
              if p.is_file()} for n in ("bare", "zip")]  # fmt: skip
    assert trees[0] == trees[1] and trees[0]


def test_resume_after_the_input_became_a_snapshot(tmp_path: Path) -> None:
    """The program start replaces the input by a snapshot and keeps the file it began with in
    `provenance.original`: the first file, bare or zipped, is still the workspace's."""
    a = prg(0x0801, 500)
    z = make(tmp_path / "in.zip", {"a.prg": a, "b.prg": prg(0x0801, 90)})
    bare, other = tmp_path / "a.prg", tmp_path / "b.prg"
    bare.write_bytes(a)
    other.write_bytes(prg(0x0801, 90))
    sha = zipped.file_sha256(bare)
    proj = {"sha256": "0" * 64, "provenance": {"original": {"sha256": sha}}}
    assert zipped.same_input(proj, bare, None)
    assert zipped.same_input(proj, z, "a.prg")
    assert not zipped.same_input(proj, other, None)
    assert not zipped.same_input({"sha256": "0" * 64, "provenance": None}, bare, None)

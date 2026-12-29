"""A disk or tape image as the input: the registry, the boot file, the `disk` record, the
autostart through covered RAM vectors, `rc64 init` on an image, the gate on the boot file and
`rc64 unpack` on a packed boot file."""

from __future__ import annotations

import json
import shlex
from pathlib import Path

import pytest

from conftest import DATA, needs_kickass
from disk_writer import F, image, t64
from programs import assemble, run_disk
from rc64.cli import main
from rc64.load import formats


def prg(load: int, n: int) -> bytes:
    return bytes([load & 0xFF, load >> 8]) + bytes(i & 0xFF for i in range(n))


def test_a_disk_named_prg_is_a_disk(tmp_path: Path) -> None:
    path = tmp_path / "game.prg"
    path.write_bytes(image([F("loader", prg(0x0801, 2000))]))
    assert formats.detect(path, path.read_bytes()) == "d64"
    img = formats.load(path)
    assert img.format == "prg" and img.container is not None
    assert img.container["format"] == "d64"
    # the image is the boot file: loaded exactly as that PRG on its own
    assert img.regions() == [(0x0801, 0x0801 + 2000)]


def test_the_boot_file_is_the_first_prg_and_no_prg_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "d.d64"
    path.write_bytes(
        image([F("intro", b"text", "SEQ"), F("one", prg(0x1000, 5)), F("two", prg(0x2000, 5))])
    )
    img = formats.load(path)
    assert img.container is not None and img.container["boot"] == "one"
    assert img.load_address == 0x1000
    assert formats.load(path, boot="two").load_address == 0x2000
    path.write_bytes(image([F("lvl1", b"1234", "SEQ"), F("lvl2", b"5678", "SEQ")]))
    with pytest.raises(formats.FormatError, match="no readable PRG"):
        formats.load(path)


def test_a_t64_boots_its_first_entry(tmp_path: Path) -> None:
    path = tmp_path / "t.t64"
    path.write_bytes(t64([("game", prg(0x0801, 100)), ("more", prg(0xC000, 10))]))
    img = formats.load(path)
    assert img.container is not None and img.container["format"] == "t64"
    assert img.load_address == 0x0801 and img.raw == prg(0x0801, 100)


@needs_kickass
def test_the_disk_record_lists_every_file() -> None:
    r = run_disk(
        (
            ("loader", "PRG", "disk_load_const"),
            ("part1", "PRG", prg(0x0950, 30)),
            ("part2", "PRG", prg(0x0950, 300)),
        )
    )
    assert r.gate == "PASS"
    (d,) = r.of("disk")
    assert d.authority == "observed" and d.data["boot"] == "loader"
    got = {f["name"]: f for f in d.data["files"]}
    assert list(got) == ["loader", "part1", "part2"]
    assert got["part2"]["load_address"] == "$0950" and got["part2"]["length"] == 302
    assert got["loader"]["sha256"] and got["loader"]["basic_sys"] == "$080E"


@needs_kickass
def test_a_boot_file_over_the_ram_vectors_starts_through_them() -> None:
    r = run_disk((("boot", "PRG", "disk_autostart"),))
    assert r.gate == "PASS"
    start = r.sym("start")
    e = r.get(f"entry:${start:04X}")
    assert e is not None and e.authority == "derived"
    assert e.data["sources"] == ["autostart_vector_$0302"]
    assert not r.of("sys_entry")
    # the vectors that keep the KERNAL's values start nothing
    assert {x.data["addr"] for x in r.of("entry")} == {f"${start:04X}"}


@needs_kickass
def test_init_on_a_disk_lists_the_parts_and_takes_boot(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    disk = tmp_path / "demo.d64"
    disk.write_bytes(
        image(
            [
                F("loader", assemble("disk_load_const")),
                F("part1", prg(0x0950, 40)),
                F("part2", prg(0x2000, 40)),
            ]
        )
    )
    ws = tmp_path / "ws"
    assert main(["init", str(ws), str(disk)]) == 0
    out = capsys.readouterr().out
    assert "boot" in out and "part1" in out and "$0950" in out and "$2000" in out
    proj = json.loads((ws / ".rc64" / "project.json").read_text())
    assert proj["format"] == "d64" and proj["container"]["boot"] == "loader"
    assert [f["name"] for f in proj["container"]["files"]] == ["loader", "part1", "part2"]
    assert main(["analyze", str(ws)]) == 0
    assert main(["build", str(ws)]) == 0
    assert main(["verify", str(ws)]) == 0  # the gate on the boot file's bytes
    ws2 = tmp_path / "ws2"
    assert main(["init", str(ws2), str(disk), "--boot", "part1"]) == 0
    proj2 = json.loads((ws2 / ".rc64" / "project.json").read_text())
    assert proj2["container"]["boot"] == "part1"
    assert main(["init", str(tmp_path / "ws3"), str(disk), "--boot", "nothere"]) == 2


@needs_kickass
def test_a_packed_boot_file_names_an_unpack_that_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("RC64_SIGNATURES", str(DATA / "packed" / "signatures.json"))
    disk = tmp_path / "packed.d64"
    disk.write_bytes(image([F("intro", b"x", "SEQ"), F("packed game", assemble("packed_reloc"))]))
    ws = tmp_path / "ws"
    assert main(["init", str(ws), str(disk)]) == 0
    capsys.readouterr()
    assert main(["analyze", str(ws)]) == 3
    err = capsys.readouterr().err
    cmd = err.split("run ", 1)[1].strip()
    argv = shlex.split(cmd)
    assert argv[:2] == ["rc64", "unpack"] and "--boot" in argv
    monkeypatch.chdir(tmp_path)
    assert main(argv[1:]) == 0
    assert (tmp_path / argv[-1]).is_file()

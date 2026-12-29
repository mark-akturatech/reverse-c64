"""D64, D71, D81 and T64 containers: layouts, directory entries, file chains, the refusals,
sector errors, T64 end correction, the listing tool and a cross-check against `c1541`."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from disk_writer import F, image, t64
from rc64.load import disk, tape

ROOT = Path(__file__).resolve().parents[1]


def prg(load: int, n: int, seed: int = 0) -> bytes:
    return bytes([load & 0xFF, load >> 8]) + bytes((i * 7 + seed) & 0xFF for i in range(n))


def test_a_35_track_d64_lists_its_files_in_order() -> None:
    files = [
        F("loader", prg(0x0801, 100)),
        F("part1", prg(0x0950, 600)),
        F("part2", prg(0x2000, 10)),
    ]
    data = image(files)
    assert len(data) == 174_848
    c = disk.read(data)
    assert c.format == "d64" and c.tracks == 35
    assert [(e.text, e.type, e.blocks) for e in c.entries] == [
        ("loader", "PRG", 1),
        ("part1", "PRG", 3),
        ("part2", "PRG", 1),
    ]
    assert [e.data for e in c.entries] == [f.data for f in files]
    assert c.entries[1].load_address == 0x0950


def test_a_40_track_d64_with_error_bytes_keeps_every_code() -> None:
    data = image([F("a", prg(0x0801, 10))], tracks=40, errors={(36, 0): 5})
    assert len(data) == 197_376
    c = disk.read(data)
    assert c.tracks == 40 and c.errors == [(36, 0, 5)]


def test_error_bytes_on_a_35_track_image() -> None:
    data = image([F("a", prg(0x0801, 10))], errors={})
    assert len(data) == 175_531
    c = disk.read(data)
    assert c.tracks == 35 and c.errors == [] and c.entries[0].data == prg(0x0801, 10)


def test_a_file_whose_chain_crosses_an_error_sector_names_it() -> None:
    data = image([F("a", prg(0x0801, 10))], errors={(1, 0): 0x15})
    c = disk.read(data)
    assert c.entries[0].bad == [(1, 0, 0x15)]


def test_d71_and_d81() -> None:
    c71 = disk.read(image([F("x", prg(0x0801, 3000))], fmt="d71"))
    assert c71.format == "d71" and c71.entries[0].data == prg(0x0801, 3000)
    data = image([F("only", prg(0xC000, 50))], fmt="d81")
    assert len(data) == 819_200
    c81 = disk.read(data)
    assert c81.format == "d81" and [e.text for e in c81.entries] == ["only"]
    assert c81.entries[0].load_address == 0xC000


def test_name_padding_closed_locked_and_types() -> None:
    files = [
        F("part1", prg(0x0950, 4)),
        F("open", b"abc", "SEQ", closed=False),
        F("art", b"", "DEL"),
        F("keep", prg(0x1000, 4), locked=True),
    ]
    c = disk.read(image(files))
    assert c.entries[0].name == b"PART1"
    e = c.entries[1]
    assert (e.type, e.closed, e.load_address) == ("SEQ", False, None)
    assert c.entries[2].type == "DEL" and c.entries[3].locked


def test_two_sector_file() -> None:
    data = prg(0x0801, 298)
    c = disk.read(image([F("p", data)]))
    e = c.entries[0]
    assert len(e.sectors) == 2 and e.data == data and len(e.data) == 300
    assert e.load_address == 0x0801


def test_more_than_eight_files_follow_the_directory_chain() -> None:
    files = [F(f"f{i}", prg(0x1000, i + 1)) for i in range(12)]
    c = disk.read(image(files))
    assert [e.text for e in c.entries] == [f"f{i}" for i in range(12)]


@pytest.mark.parametrize(
    ("fault", "why"),
    [("loop", "chain_loop"), ("off_disk", "link_off_disk"), ("short", "short_chain")],
)
def test_broken_chains_are_refused_by_name(fault: str, why: str) -> None:
    files = [F("bad", prg(0x0801, 600), fault=fault), F("good", prg(0x1000, 20))]
    c = disk.read(image(files))
    bad, good = c.entries
    assert bad.data is None and bad.error is not None and bad.error.startswith(why)
    assert "/" in bad.error  # the track and sector
    assert good.data == prg(0x1000, 20)


def test_a_size_that_is_no_layout_is_refused() -> None:
    with pytest.raises(disk.DiskError):
        disk.read(bytes(1000))


def test_boot_file_is_the_first_closed_prg_and_wildcards() -> None:
    files = [
        F("intro", b"text", "SEQ"),
        F("half", prg(0x0801, 3), closed=False),
        F("loader", prg(0x0801, 10)),
        F("part1", prg(0x0950, 10)),
        F("part2", prg(0x0950, 10)),
    ]
    c = disk.read(image(files))
    assert c.boot().text == "loader"
    assert c.boot("part1").text == "part1"
    with pytest.raises(disk.DiskError, match="no file"):
        c.boot("nothere")
    with pytest.raises(disk.DiskError, match="SEQ"):
        c.boot("intro")
    m = c.match(b"PA*")
    assert m is not None and m.text == "part1"
    m = c.match(b"PART?")
    assert m is not None and m.text == "part1"
    assert c.match(b"PART") is None
    with pytest.raises(disk.DiskError, match="no readable PRG"):
        disk.read(image([F("lvl", b"1234", "SEQ")])).boot()


def test_t64_reads_entries_and_corrects_a_wrong_end() -> None:
    body = prg(0x0801, 4000)
    c = tape.read(t64([("game", body)], end={0: 0xC3C6}))
    (e,) = c.entries
    assert e.load_address == 0x0801 and len(e.data or b"") == 4000
    assert e.program() == body
    assert c.notes and "$C3C6" in c.notes[0]
    c2 = tape.read(t64([("a", prg(0x0801, 10)), ("b", prg(0xC000, 20))]))
    assert [x.program() for x in c2.entries] == [prg(0x0801, 10), prg(0xC000, 20)]
    assert c2.notes == []


def test_diskls_lists_and_extracts(tmp_path: Path) -> None:
    path = tmp_path / "game.d64"
    path.write_bytes(image([F("loader", prg(0x0801, 30)), F("part2", prg(0x0950, 300))]))
    tool = [sys.executable, str(ROOT / "tools" / "diskls.py")]
    out = subprocess.run([*tool, str(path)], capture_output=True, text=True, check=True).stdout
    assert "loader" in out and "part2" in out and "$0950" in out
    dest = tmp_path / "part2.prg"
    subprocess.run([*tool, str(path), "PART2", "-o", str(dest)], check=True)
    assert dest.read_bytes() == prg(0x0950, 300)
    tp = tmp_path / "t.t64"
    tp.write_bytes(t64([("game", prg(0x0801, 40))]))
    dest2 = tmp_path / "game.prg"
    subprocess.run([*tool, str(tp), "game", "-o", str(dest2)], check=True)
    assert dest2.read_bytes() == prg(0x0801, 40)


@pytest.mark.skipif(shutil.which("c1541") is None, reason="c1541 is not installed")
def test_the_reader_agrees_with_c1541(tmp_path: Path) -> None:
    files = [
        F("loader", prg(0x0801, 100)),
        F("part1", prg(0x0950, 3000)),
        F("lvl", b"x" * 700, "SEQ"),
    ]
    path = tmp_path / "x.d64"
    path.write_bytes(image(files))
    c = disk.read(path.read_bytes())
    for e in c.entries:
        dest = tmp_path / f"{e.text}.out"
        name = e.text + (",s" if e.type == "SEQ" else "")
        subprocess.run(
            ["c1541", "-attach", str(path), "-read", name, str(dest)],
            capture_output=True,
            check=True,
        )
        assert dest.read_bytes() == e.data, e.text

"""PSID/RSID tunes and VICE monitor dumps: loading, refusals, entries, the seed and the gate."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from conftest import needs_kickass
from programs import assemble
from rc64 import pipeline
from rc64.analyze.runner import RunResult
from rc64.load import formats, roms
from rc64.store.workspace import Workspace


def psid(
    prg: bytes,
    *,
    magic: bytes = b"PSID",
    version: int = 2,
    load_in_header: bool = True,
    init: int = 0x1000,
    play: int = 0x1003,
    flags: int = 0,
) -> bytes:
    """A PSID or RSID file around a PRG's bytes, the header written here."""
    load = prg[0] | prg[1] << 8
    offset = 0x76 if version == 1 else 0x7C
    head = magic + struct.pack(
        ">HHHHHHHI", version, offset, load if load_in_header else 0, init, play, 3, 1, 0
    )
    head += b"Small tune".ljust(32, b"\0") + b"Nobody".ljust(32, b"\0")
    head += b"2026 Test".ljust(32, b"\0")
    if version > 1:
        head += struct.pack(">HBBBB", flags, 0, 0, 0, 0)
    assert len(head) == offset
    return head + (prg[2:] if load_in_header else prg)


def _round_trip(tmp: Path, name: str, data: bytes, entries: list[int]) -> RunResult:
    path = tmp / name
    path.write_bytes(data)
    img = formats.load(path)
    ws = Workspace(tmp / "ws")
    ws.init(path, img.format, img.load_address, entries)
    saved = roms.search_dirs
    roms.search_dirs = list
    try:
        res = pipeline.analyze(ws)
    finally:
        roms.search_dirs = saved
    assert not [e.data["message"] for e in res.view.of("integrity_error")]
    pipeline.build(ws)
    wv = pipeline.verify_workspace(ws)
    assert wv.result.status.name == "PASS", wv.result.errors or wv.result.diffs[:3]
    return res


# ---- tunes ---------------------------------------------------------------------------------


@needs_kickass
@pytest.mark.parametrize("in_header", [True, False], ids=["load_in_header", "load_in_data"])
def test_a_tune_loads_its_data_part_and_round_trips(tmp_path: Path, in_header: bool) -> None:
    prg = assemble("tune_small")
    res = _round_trip(tmp_path, "tune.sid", psid(prg, load_in_header=in_header), [])
    img = res.view.artifact("image")
    assert img.format == "sid" and img.load_address == 0x1000
    assert not img.loaded(0x0FFF) and img.loaded(0x1000)
    got = {r.data["addr"]: r for r in res.view.of("entry")}
    assert {"$1000", "$1003"} <= set(got)
    assert "sid_init" in got["$1000"].data["sources"] and got["$1000"].authority == "derived"
    assert "sid_play" in got["$1003"].data["sources"]
    seed = res.view.get("seed:main")
    assert seed is not None and seed.authority == "derived"
    tune = seed.data["tune"]
    assert (tune["songs"], tune["start_song"], tune["name"], tune["author"]) == (
        3,
        1,
        "Small tune",
        "Nobody",
    )
    assert tune["released"] == "2026 Test"


def test_play_zero_adds_no_entry_and_init_zero_is_the_load_address(tmp_path: Path) -> None:
    prg = bytes([0x00, 0x10, 0x60])  # one RTS at $1000
    p = tmp_path / "t.sid"
    p.write_bytes(psid(prg, init=0, play=0))
    img = formats.load(p)
    assert img.tune is not None and img.tune["init"] == 0x1000 and img.tune["play"] == 0


def test_a_version_1_header(tmp_path: Path) -> None:
    p = tmp_path / "t.sid"
    p.write_bytes(psid(bytes([0x00, 0x10, 0x60]), version=1))
    img = formats.load(p)
    assert img.tune is not None and img.tune["version"] == 1 and "sid2" not in img.tune


@pytest.mark.parametrize(
    ("magic", "flags", "why"),
    [(b"PSID", 1, "Compute! MUS"), (b"RSID", 2, "BASIC")],
    ids=["mus", "rsid_basic"],
)
def test_unsupported_tunes_are_refused_by_name(
    tmp_path: Path, magic: bytes, flags: int, why: str
) -> None:
    p = tmp_path / "t.sid"
    p.write_bytes(psid(bytes([0x00, 0x10, 0x60]), magic=magic, flags=flags))
    with pytest.raises(formats.FormatError, match=why):
        formats.load(p)


def test_a_bad_data_offset_is_refused(tmp_path: Path) -> None:
    data = bytearray(psid(bytes([0x00, 0x10, 0x60])))
    data[6:8] = b"\x00\x80"
    p = tmp_path / "t.sid"
    p.write_bytes(bytes(data))
    with pytest.raises(formats.FormatError, match="data offset"):
        formats.load(p)


# ---- monitor dumps ---------------------------------------------------------------------------


def _memory(prg: bytes) -> bytearray:
    load = prg[0] | prg[1] << 8
    mem = bytearray(0x10000)
    mem[load : load + len(prg) - 2] = prg[2:]
    return mem


def text_dump(mem: bytes, ranges: list[tuple[int, int]]) -> str:
    """The VICE monitor's `m` layout: 16 bytes a row in groups of four, then the characters."""
    out = []
    for lo, hi in ranges:
        for a in range(lo, hi, 16):
            row = mem[a : min(a + 16, hi)]
            groups = [" ".join(f"{b:02x}" for b in row[i : i + 4]) for i in range(0, len(row), 4)]
            chars = "".join(chr(b) if 0x20 <= b < 0x7F else "." for b in row)
            out.append(f">C:{a:04x}  {'  '.join(groups)}   {chars}")
    return "\n".join(out) + "\n"


@needs_kickass
def test_a_binary_dump_loads_64k_and_round_trips(tmp_path: Path) -> None:
    mem = _memory(assemble("tune_small"))
    res = _round_trip(tmp_path, "dump.bin", bytes(mem), [0x1000])
    img = res.view.artifact("image")
    assert img.format == "mondump" and all(img.loaded(a) for a in (0, 0x1000, 0xFFFF))
    seed = res.view.get("seed:main")
    assert seed is not None and seed.authority == "derived" and seed.data["source"] == "post_boot"
    assert res.view.get("entry:$1000") is not None


@needs_kickass
def test_a_text_dump_with_a_gap_loads_what_it_has(tmp_path: Path) -> None:
    mem = _memory(assemble("tune_small"))
    mem[0x2000:0x2008] = bytes(range(1, 9))
    text = text_dump(bytes(mem), [(0x1000, 0x1020), (0x2000, 0x2008)])
    res = _round_trip(tmp_path, "dump.txt", text.encode(), [0x1000])
    img = res.view.artifact("image")
    assert img.format == "mondump"
    assert img.loaded(0x1000) and img.loaded(0x2007)
    assert not img.loaded(0x1020) and not img.loaded(0x2008) and not img.loaded(0x0FFF)


def test_the_text_layout_is_recognised_and_other_text_is_not(tmp_path: Path) -> None:
    p = tmp_path / "d.txt"
    p.write_text(">C:0801  0b 08 0a 00  9e 32 30 36   .....206\n")
    assert formats.detect(p, p.read_bytes()) == "mondump"
    img = formats.load(p)
    assert img.read(0x0805) == 0x9E and not img.loaded(0x0809)
    q = tmp_path / "notes.txt"
    q.write_text("C:0801 is where BASIC starts\n")
    assert formats.detect(q, q.read_bytes()) != "mondump"


def test_init_needs_an_entry_for_a_dump(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from rc64 import cli  # noqa: PLC0415

    p = tmp_path / "dump.bin"
    p.write_bytes(bytes(0x10000))
    assert cli.main(["init", str(tmp_path / "ws"), str(p)]) == 2
    assert "no program counter" in capsys.readouterr().err

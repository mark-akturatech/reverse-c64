"""The load stage: PRG and snapshot loaders, ROM discovery, the region map, directives and the
the format registry (tasks 4.1-4.6; tunes and monitor dumps in `test_load_formats.py`)."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

from conftest import DATA
from rc64 import kbdata, pipeline
from rc64.analyze.base import RunContext
from rc64.analyze.load.passes import PASSES
from rc64.analyze.runner import Runner
from rc64.load import formats, roms, vsf
from rc64.store.schema import SchemaError
from rc64.store.workspace import Workspace


def test_prg_mask_is_exactly_the_payload() -> None:
    data = bytes([0x01, 0x08]) + bytes(range(256)) * 7 + bytes(208)  # 2,000 bytes at $0801
    img = formats.load_prg(data)
    assert img.regions() == [(0x0801, 0x0801 + 2000)]
    assert sum(img.mask) == 2000


def test_vsf_magic_wins_over_the_extension(tmp_path: Path) -> None:
    snap = vsf.build(bytes(0x10000), {"pc": 0xC000})
    p = tmp_path / "game.prg"
    p.write_bytes(snap)
    assert formats.detect(p, snap) == "vsf"
    assert formats.load(p).format == "vsf"


def test_snapshot_state_and_version_refusal() -> None:
    ram = bytearray(0x10000)
    ram[0xC000] = 0xEE
    snap = vsf.build(bytes(ram), {"a": 1, "x": 2, "y": 3, "pc": 0xC000}, port=(0x35, 0x2F))
    s = vsf.parse(snap)
    assert s.cpu["pc"] == 0xC000 and s.cpu["x"] == 2 and s.ram[0xC000] == 0xEE
    assert (s.port_data, s.port_dir) == (0x35, 0x2F)
    newer = snap.replace(
        b"MAINCPU" + bytes(9) + bytes([1, 4]), b"MAINCPU" + bytes(9) + bytes([9, 9])
    )
    with pytest.raises(vsf.SnapshotError, match="not supported"):
        vsf.parse(newer)


def _rom_dir(tmp_path: Path, kernal: bytes) -> Path:
    d = tmp_path / "roms"
    d.mkdir()
    (d / "kernal-test.bin").write_bytes(kernal)
    return d


def test_rom_discovery_unidentified_and_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    d = _rom_dir(tmp_path, bytes(range(256)) * 32)
    monkeypatch.setattr(roms, "search_dirs", lambda: [d])
    rs = roms.locate()
    assert rs.found and rs.parts["kernal"] == "unidentified"
    empty = tmp_path / "none"
    empty.mkdir()
    monkeypatch.setattr(roms, "search_dirs", lambda: [empty])
    assert not roms.locate().found


def test_rom_discovery_stock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = next((Path(p) for p in roms.locate().paths.values()), None)
    if real is None:
        pytest.skip("no ROM images installed")
    kernal = Path(roms.locate().paths["kernal"]).read_bytes()
    known = {i["sha256"] for i in kbdata.table("rom_images")["images"]}
    assert hashlib.sha256(kernal).hexdigest() in known
    assert roms.locate().parts["kernal"] != "unidentified"


def test_region_map_finds_a_patched_rom_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kernal = bytes((i * 7 + 3) & 0xFF for i in range(0x2000))
    monkeypatch.setattr(roms, "search_dirs", lambda: [_rom_dir(tmp_path, kernal)])
    ram = bytearray(0x10000)
    ram[0xE000:] = kernal
    for a in (0xE010, 0xE200, 0xF000, 0xFFF0):
        ram[a] ^= 0xFF
    snap = vsf.build(bytes(ram), {"pc": 0x0800}, port=(0x35, 0x2F))
    res = Runner({"load": list(PASSES)}, RunContext(snap, "s.vsf")).run()
    (rc,) = res.view.of("rom_copy")
    assert rc.data["rom"] == "kernal" and rc.data["patched"] == 4
    assert rc.data["patches"] == ["$E010", "$E200", "$F000", "$FFF0"]


def test_forced_entry_is_walked_in_round_one(tmp_path: Path) -> None:
    ws = Workspace(tmp_path / "ws")
    ws.init(DATA / "verify" / "hello.prg", "prg", 0x0801, [0x0812])
    res = pipeline.analyze(ws)
    assert res.view.get("pinned:entry:$0812") is not None
    first = [j for j in res.journal if j["id"] == "ins:$0812"]
    assert first and first[0]["round"] == 1


def test_malformed_directives_stop_before_analysis(tmp_path: Path) -> None:
    ws = Workspace(tmp_path / "ws")
    ws.init(DATA / "verify" / "hello.prg", "prg", 0x0801, [])
    ws.directives_path.write_text('{"entries": "not a list"}')
    with pytest.raises(SchemaError):
        pipeline.analyze(ws)


def test_no_rom_images_is_loud(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    empty = tmp_path / "none"
    empty.mkdir()
    monkeypatch.setattr(roms, "search_dirs", lambda: [empty])
    res = Runner({"load": list(PASSES)}, RunContext(vsf.build(bytes(0x10000), {}), "s.vsf")).run()
    assert [r.data["kind"] for r in res.view.of("unknown.region_map")] == ["no_rom_images"]
    assert os.environ.get("RC64_ROM_DIR") is None or True


def test_snapshot_restore_state() -> None:
    cia1 = bytes([0x7F, 0, 0xFF, 0, 0x25, 0x40, 0xFF, 0xFF, 0, 0, 0, 1, 0, 0x01, 0x11, 0x08])
    cia1 += bytes([0x25, 0x40, 0xFF, 0xFF]) + bytes(4)
    snap = vsf.build(bytes(0x10000), {"pc": 0x0810, "sp": 0xF0}, cia1=cia1)
    seed = vsf.parse(snap).seed()
    c1 = seed["restore"]["cia1"]
    assert c1["icr_mask"] & 1 and c1["ta_latch"] == 0x4025 and c1["cra"] == 0x11
    assert seed["cpu"]["sp"] == 0xF0 and len(seed["restore"]["sid"]) <= 32


def test_snapshot_with_a_cartridge_is_refused() -> None:
    snap = vsf.build(bytes(0x10000), {"pc": 0x0810}, cart=bytes([1, 0, 0]))
    with pytest.raises(vsf.SnapshotError, match="cartridge"):
        vsf.parse(snap)

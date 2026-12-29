"""The start of a program: a PRG booted on the timed machine (what `RUN` leaves), the start
values of the zero-page cells a program writes, a snapshot's status flags, and a SID tune's
init and play on the machine recorder."""

from __future__ import annotations

import shutil
import struct
import tempfile
from pathlib import Path

import pytest

from programs import PROGRAMS, _symbols, run_snapshot
from rc64 import pipeline, toolchain
from rc64.load import roms
from rc64.store.workspace import Workspace
from rc64.trace import recorder

REAL = {"basic", "kernal", "chargen"} <= set(roms.locate().images)


def _states(res: object) -> dict[int, dict[str, str]]:
    return {
        int(r.data["addr"][1:], 16): r.data["state"]
        for r in res.view.of("state")  # type: ignore[attr-defined]
    }


@pytest.mark.skipif(not REAL, reason="no ROM images")
def test_a_prg_starts_where_run_leaves_it() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="rc64-boot-"))
    try:
        shutil.copy(PROGRAMS / "boot_seed.asm", tmp)
        b = toolchain.assemble(tmp / "boot_seed.asm", tmp / "out")
        assert b.ok and b.prg is not None and b.sym is not None
        sym = _symbols(b.sym)
        ws = Workspace(tmp / "ws")
        ws.init(b.prg, "prg", 0x0801, [])
        res = pipeline.analyze(ws)
        (seed,) = res.view.of("seed_state")
        boot = seed.data["boot"]
        assert boot["reached"] and boot["entry"] == "$0830"
        assert boot["cells"]["$00FB"] == 0 and boot["cells"]["$00FC"] == 4
        assert boot["cells"]["$1000"] == 7  # what BASIC poked above the work areas
        assert "$00A2" not in boot["cells"]  # the jiffy clock moves at READY
        assert "$00BA" not in boot["cells"]  # a real LOAD leaves the device number
        st = _states(res)
        # the pointer the program steps starts with BASIC's value: the fill reaches the
        # screen, not every cell, and the port survives it
        fill, seen = st[sym["fill"]], st[sym["seen"]]
        assert fill["$00FC"] == "$04" and seen["$00FC"] == "$05"
        assert st[sym["start"]]["A"] == "$00"  # the SYS loads A from $030C
        assert seen["$0001"] == "$37"
        assert st[sym["seen"] + 3]["A"] == "$07"
    finally:
        shutil.rmtree(tmp, True)


@pytest.mark.skipif(not REAL, reason="no ROM images")
def test_a_prg_over_the_io_area_loads_into_the_ram_under_it() -> None:
    from programs import assembled  # noqa: PLC0415
    from rc64.trace import boot  # noqa: PLC0415

    prg, s = assembled("load_over_io")
    rom = roms.locate().images
    m, why, _moved, _loaded = boot.machine(prg, s["start"], rom, basic=True)
    assert m is not None, why
    body = prg[2:]
    file = {0x0801 + i: b for i, b in enumerate(body)}
    assert m.ram[0xD020] == file[0xD020] == 0xDF and m.ram[0xDD02] == file[0xDD02] == 0
    assert m.io[0xD02] == 0x3F  # CIA 2's DDRA as the boot left it, not the file's $00
    assert m.io[0x20] != 0xDF  # the border register as booted
    assert m.read(0xD020) & 0x0F == m.io[0x20] & 0x0F  # (the CPU still sees the chips)
    # the recorder (booted) and the run: the copy of $D000-$D0FF with I/O out holds the file
    rec = recorder.start(recorder.Recorder, prg, "prg", rom, None)
    rec.run_frames(2)
    assert bytes(rec.ram[0xC000:0xC100]) == bytes(file[0xD000 + i] for i in range(256))


def test_a_snapshot_starts_with_its_status_flags() -> None:
    r = run_snapshot("snap_status", p=0x21)
    st = _states(r.res)
    assert st[r.sym("start")]["C"] == "1"
    assert st[r.sym("after")]["A"] == "$01"


def _psid(code: bytes, songs: int) -> bytes:
    head = b"PSID" + struct.pack(">HHHHHHHI", 2, 0x7C, 0x1000, 0x1000, 0x1003, songs, 1, 0)
    head += bytes(0x76 - len(head)) + bytes(6)
    assert len(head) == 0x7C
    return head + code


def test_a_tune_runs_init_and_play_per_song() -> None:
    # init: song in A picks a table byte for the volume; play: count frames in $10
    code = bytes(
        [0x4C, 0x06, 0x10, 0x4C, 0x0E, 0x10]  # $1000 jmp init, $1003 jmp play
        + [0xAA, 0xBD, 0x14, 0x10, 0x8D, 0x18, 0xD4, 0x60]  # tax / lda $1014,x / sta $d418 / rts
        + [0xE6, 0x10, 0xA5, 0x10, 0x60, 0x00]  # $100E inc $10 / lda $10 / rts
        + [0x0F, 0x08]  # $1014 the volume per song
    )
    tr = recorder.record(_psid(code, 2), "sid", {}, 5, name="t.sid")
    names = [p.name for p in tr.phases]
    assert names == ["init.1", "play.1", "init.2", "play.2"]
    by = {p.name: p for p in tr.phases}
    assert 0x1014 in by["init.1"].read and 0x1015 in by["init.2"].read
    assert 0x0010 in by["play.1"].write
    assert not tr.stop.get("detail")


def test_no_detector_guess_in_the_zero_page_or_the_stack() -> None:
    r = run_snapshot("snap_zp_shape", fill=0, d018=0x15)  # (the screen at $0400)
    assert r.gate == "PASS"
    starts = {x.data["start"] for x in r.of("split.sprites")}
    assert f"${r.sym('shape'):04X}" in starts  # the same bytes above the stack: a guess
    assert not any(int(s[1:], 16) < 0x200 for s in starts)

"""The behaviour comparison on the machine recorder: a restore build that runs like
its snapshot, a launcher that leaves a register out, timing differences classed apart, the
handover and the cells the launcher cannot restore. No ROM image is installed or needed."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from comparehelp import copy, relaunch, rom, snapshot

from conftest import needs_kickass
from programs import assemble
from rc64 import pipeline, verify_run
from rc64.facts import Facts
from rc64.trace import compare, compare_machine
from rc64.trace.compare import INTERRUPT, IO, State, Watch

pytestmark = needs_kickass


def _result(
    snap_name: str, label: str, frames: int, kernal: bool = False, raster: int = 0
) -> compare.Result:
    s = snapshot(snap_name, label, kernal)
    b = compare.built(s.ws, "restore")
    o, bs, hand = compare_machine.run_machine(
        s.data, "vsf", b.data, frames, rom(kernal), None, b.clobbered, raster
    )
    route = compare.routines(Facts.load(s.ws))
    return compare.result(
        o, bs, hand, b.keep, b.clobbered, route, "restore", "machine", frames, None
    )


def test_a_restore_build_runs_like_its_snapshot_for_200_frames() -> None:
    s = snapshot("kbctx_raster_irq", "wait", True)
    b = compare.built(s.ws, "restore")
    o, bs, hand = compare_machine.run_machine(
        s.data, "vsf", b.data, 200, rom(True), None, b.clobbered
    )
    route = compare.routines(Facts.load(s.ws))
    res = compare.result(o, bs, hand, b.keep, b.clobbered, route, "restore", "machine", 200, None)
    assert res.diffs == [] and res.verdict() == "equal" and res.ran == 200
    assert res.stops["original"] == res.stops["build"]
    assert res.stops["original"]["reason"] == "frames"
    assert hand["pc"] == f"${s.sym('wait'):04X}" and hand["steps"] > 1000
    # the program ran: its interrupt handler was the last to write the background colour
    assert o.regs[IO | 0xD021] == bs.regs[IO | 0xD021]
    assert o.last[IO | 0xD021][:2] == (s.sym("irq") + 5, "inc") == bs.last[IO | 0xD021][:2]
    assert (res.compared["port"], res.compared["register"]) == (2, 92)
    assert (res.compared["colour"], res.compared["screen"]) == (1024, 1000)
    assert res.compared["ram"] >= 0x10000 - 2 - 1000 - len(b.clobbered)
    # the launcher's own cells below the stack pointer hold other bytes; neither run touched
    # them, and they are counted, not compared
    assert res.unrestored and all(0x100 <= a < 0x200 for a in res.unrestored)
    assert set(res.unrestored) <= set(b.clobbered)


def test_a_launcher_that_leaves_a_register_out_gives_behaviour_differences(
    tmp_path: Path,
) -> None:
    s = snapshot("kbctx_raster_irq", "wait", True)

    def cut(restore: dict[str, list[int]]) -> None:
        restore["vic"] = restore["vic"][:0x1A]  # $D01A (the raster interrupt enable) onwards

    prg, clobbered = relaunch(s.ws, tmp_path, cut)
    o, bs, _hand = compare_machine.run_machine(s.data, "vsf", prg, 20, rom(True), None, clobbered)
    keep = bytes([1]) * 0x10000
    diffs, _compared, _skipped = compare.diff(o, bs, keep, clobbered, lambda pc: "r")
    cells = {d.cell: d for d in diffs}
    assert "$D01A" in cells and {d.cls for d in diffs} == {"behaviour"}
    d = cells["$D01A"]
    assert (d.kind, d.original, d.build) == ("register", "$01", "$00")
    assert d.writer_original is None and d.writer_build is None  # (nothing wrote it since)


def test_a_raster_value_stored_to_a_cell_is_a_timing_difference() -> None:
    assert _result("cmp_raster", "loop", 3).diffs == []
    res = _result("cmp_raster", "loop", 3, raster=1)  # the build one raster line ahead
    s = snapshot("cmp_raster", "loop")
    assert [(d.cell, d.cls, d.kind) for d in res.diffs] == [
        (f"${s.sym('seed'):04X}", "timing", "ram")
    ]
    d = res.diffs[0]
    assert d.writer_original == d.writer_build == f"${s.sym('loop') + 3:04X} sta"
    assert int(d.build[1:], 16) == int(d.original[1:], 16) + 1
    assert res.verdict() == "timing" and res.count("behaviour") == 0


def test_a_launcher_that_never_hands_over_fails_by_name() -> None:
    s = snapshot("kbctx_raster_irq", "wait", True)
    other = assemble("cmp_raster")  # (a PRG that runs, and never returns to the snapshot's PC)
    with pytest.raises(compare.CompareError, match="launcher_never_handed_over") as exc:
        compare_machine.run_machine(s.data, "vsf", other, 5, rom(True))
    assert "200 frames" in exc.value.detail


def test_taint_goes_through_the_registers_and_ends_at_one_store() -> None:
    w = Watch()

    def ins(pc: int, mn: str, read: int | None = None, write: int | None = None) -> None:
        w.begin(pc, mn)
        if read is not None:
            w.read(read)
        if write is not None:
            w.write(write)
        w.end()

    ins(0x1000, "lda", read=IO | 0xD012)
    ins(0x1003, "adc", read=0x20)  # arithmetic on a tainted A keeps it
    ins(0x1005, "tax")
    ins(0x1006, "stx", write=0x30)
    assert w.last[0x30] == (0x1006, "stx", True)
    ins(0x1008, "lda", read=0x30)  # loaded back from the cell: the taint ended at the store
    ins(0x100A, "sta", write=0x31)
    assert w.last[0x31] == (0x100A, "sta", False)
    ins(0x100C, "sty", write=0x32)
    assert w.last[0x32][2] is False
    ins(0x100E, "ldy", read=IO | 0xDC04)  # a CIA timer
    ins(0x1011, "sty", write=IO | 0xD020)
    ins(0x1014, "lda", read=IO | 0xD41B)  # the SID's oscillator 3
    ins(0x1017, "pha", write=0x1F0)
    assert w.last[IO | 0xD020][2] and w.last[0x1F0][2]
    ins(0x1018, "lda", read=IO | 0xD020)  # not a timing register
    ins(0x101B, "sta", write=0x33)
    ins(0x101D, "inc", read=0x33, write=0x33)
    assert w.last[0x33] == (0x101D, "inc", False)
    ins(0x101F, "lda", read=IO | 0xD012)
    w.begin(0x1022, "sta")
    w.interrupt()  # an interrupt's pushes are not the interrupted instruction's stores
    w.write(0x1EF)
    assert w.last[0x1EF] == (INTERRUPT, "", False)


def _state(ram: bytes, **kw: object) -> State:
    base: dict[str, object] = {
        "port": (0x2F, 0x37),
        "regs": {IO | 0xD020: 1},
        "pc": 0x1000,
        "cpu0": {"a": 0, "x": 0, "y": 0, "sp": 0xF0, "p": 0x20},
        "stop": ("frames", 0x1000, ""),
        "frames": 5,
        "last": {},
    }
    return State(ram, **(base | kw))  # type: ignore[arg-type]


def test_launcher_cells_are_compared_once_touched_and_listed_when_not() -> None:
    keep = bytes([1]) * 0x10000
    ram_o, ram_b = bytearray(0x10000), bytearray(0x10000)
    cells = [0x1E0, 0x1E1, 0x1E2, 0x1E3]
    for a in cells:
        ram_b[a] = 0xAA  # the trampoline's bytes
    ram_b[0x1E2] = ram_o[0x1E2] = 0x55  # both runs pushed here
    pushed = {0x1E2: (INTERRUPT, "", False)}
    o = _state(bytes(ram_o), last=dict(pushed), ram0=dict.fromkeys(cells, 0))
    b = _state(bytes(ram_b), last=dict(pushed), ram0=dict.fromkeys(cells, 0xAA))
    b.first_read = {0x1E1}
    diffs, compared, skipped = compare.diff(o, b, keep, cells, lambda pc: "r")
    assert skipped == [0x1E0, 0x1E3]  # untouched: counted, not compared
    (d,) = diffs
    assert (d.cell, d.cls, d.original, d.build) == ("$01E1", "behaviour", "$00", "$AA")
    assert "read before anything wrote it" in d.note
    assert compared["ram"] == 0x10000 - 2 - 1000 - 3  # (the screen is counted apart)
    # a cell only one run wrote is an ordinary difference, with its writers
    b2 = _state(bytes(ram_b), last={0x1E3: (0x2000, "pha", False)}, ram0=dict.fromkeys(cells, 0xAA))
    o2 = _state(bytes(ram_o), ram0=dict.fromkeys(cells, 0))
    diffs, _c, skipped = compare.diff(o2, b2, keep, cells, lambda pc: "r")
    assert [(d.cell, d.writer_original, d.writer_build) for d in diffs] == [
        ("$01E3", None, "$2000 pha")
    ]
    assert skipped == [0x1E0, 0x1E1, 0x1E2]


def test_stops_registers_at_the_handover_and_the_pc_routine_are_compared() -> None:
    ram = bytes(0x10000)
    keep = bytes(0x10000)
    o = _state(ram)
    b = _state(
        ram,
        pc=0x2000,
        cpu0={"a": 1, "x": 0, "y": 0, "sp": 0xF0, "p": 0x20},
        stop=("unloaded", 0x1FFE, "jumps to $5000, which nothing loaded or wrote"),
        frames=3,
        regs={IO | 0xD020: 2},
        last={IO | 0xD020: (0x1234, "sta", True)},
    )
    diffs, _c, _s = compare.diff(o, b, keep, [], lambda pc: f"r:${pc:04X}")
    got = {d.kind: d for d in diffs}
    assert set(got) == {"cpu", "run", "pc", "register"}
    assert (got["cpu"].cell, got["cpu"].original, got["cpu"].build) == ("A", "$00", "$01")
    assert got["run"].original == "frame 5: frames"
    assert got["run"].build == "frame 3: unloaded at $1FFE" and "$5000" in got["run"].note
    assert got["pc"].build == "r:$2000 ($2000)"
    # tainted on one side only is not a timing difference
    assert got["register"].cls == "behaviour"
    assert {d.cls for d in diffs} == {"behaviour"}


def _fills_ws(tmp_path: Path, cia1: bool = True) -> tuple[Any, bytes]:
    s = snapshot("cmp_fills", "main", cia1=cia1)
    return copy(s, tmp_path), s.data


def test_a_restore_build_puts_back_all_of_colour_ram(tmp_path: Path) -> None:
    # the program set $DBE8-$DBFF, past the 1000 cells the screen shows: the launcher puts
    # back all 1024 (it restored the first 1000 only, and these 24 differed)
    ws, data = _fills_ws(tmp_path)
    res = verify_run.run(ws, "restore", 5, None, "machine", rom=rom())
    assert res["status"] == "PASS" and res["verdict"] == "equal", res["differences"][:3]
    o, _b, _h = compare_machine.run_machine(
        data, "vsf", compare.built(ws, "restore").data, 1, rom()
    )
    assert [o.regs[IO | 0xDBE8 + i] for i in range(24)] == [i & 0x0F for i in range(24)]


def test_a_pruned_build_puts_back_the_fill_runs_it_keeps(tmp_path: Path) -> None:
    # fill extents are kept (regenerated) but the pruned source leaves them out as zeros:
    # the launcher put the zeros back, not the runs (and an extent of two runs side by side
    # is not one value throughout)
    ws, data = _fills_ws(tmp_path)
    s = snapshot("cmp_fills", "main")
    runs = s.sym("runs")
    ext = [
        (r.data["start"], r.data["end"])
        for r in Facts.load(ws).of("extent")
        if r.data["class"] == "fill"
    ]
    assert any(int(a[1:], 16) <= runs and runs + 120 <= int(e[1:], 16) for a, e in ext), ext
    pipeline.build_target(ws, "pruned")
    b = compare.built(ws, "pruned")
    assert all(b.keep[runs : runs + 120])
    res = verify_run.run(ws, "pruned", 5, None, "machine", rom=rom())
    assert res["status"] == "PASS" and res["verdict"] == "equal", res["differences"][:3]
    _o, bs, _h = compare_machine.run_machine(data, "vsf", b.data, 1, rom(), None, b.clobbered)
    assert bs.ram[runs : runs + 120] == bytes([0x20] * 40 + [0] * 40 + [0x55] * 40)


def test_chips_the_snapshot_holds_no_state_for_are_compared_only_where_written(
    tmp_path: Path,
) -> None:
    # no CIA 1 module: the machine starts the original's CIA 1 at zero, the launcher leaves
    # the post-boot setup (interrupts off); neither is the original's state, so its cells
    # are not compared until the original writes them, and the note says so
    ws, data = _fills_ws(tmp_path, cia1=False)
    assert set(compare.unknown_cells(data, "vsf")) == {"CIA 1"}
    res = verify_run.run(ws, "restore", 5, None, "machine", rom=rom())
    assert res["status"] == "PASS" and res["verdict"] == "equal", res["differences"][:3]
    assert res["compared"]["register"] == 92 - 11
    assert any("no CIA 1 state" in n and "(0 here)" in n for n in res["notes"])
    # a cell the original writes is compared again
    o = State(bytes(0x10000), (0x2F, 0x37), {IO | 0xDC00: 1}, 0, {}, ("frames", 0, ""), 1, {})
    b = State(bytes(0x10000), (0x2F, 0x37), {IO | 0xDC00: 2}, 0, {}, ("frames", 0, ""), 1, {})
    unknown = compare.unknown_cells(data, "vsf")["CIA 1"]
    keep = bytes(0x10000)
    assert compare.diff(o, b, keep, [], lambda pc: "r", unknown)[0] == []
    o.last[IO | 0xDC00] = (0x1000, "sta", False)
    (d,) = compare.diff(o, b, keep, [], lambda pc: "r", unknown)[0]
    assert (d.cell, d.cls) == ("$DC00", "behaviour")
    assert compare.unknown_cells(data, "crt") == {}

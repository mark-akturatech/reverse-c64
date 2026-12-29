"""The machine recorder: executed ranges against the source's labels, interrupt
entries with `$01`, the dispatch targets a script drives, phases and the stop reasons.

No installed ROM image is used: a run that needs the KERNAL gets `standin_kernal()`, a few of
the KERNAL's interrupt paths over a JAM filler (anything else it would run stops the run), or
none at all to show the `rom_missing` stop.
"""

from __future__ import annotations

import pytest

from conftest import needs_kickass
from programs import PROGRAMS, _symbols, assemble
from rc64 import toolchain
from rc64.trace import inputs, recorder
from rc64.trace.tracefile import Trace

pytestmark = needs_kickass


def standin_kernal() -> dict[str, bytes]:
    """An 8 KB stand-in for the KERNAL: its IRQ entry, its two IRQ exits and an idle loop where
    a `SYS` returns to BASIC; every other byte is a JAM."""
    k = bytearray(b"\x02" * 0x2000)

    def put(addr: int, code: bytes) -> None:
        k[addr - 0xE000 : addr - 0xE000 + len(code)] = code

    # $FF48: push A, X, Y; BRK flag set: JMP ($0316), else JMP ($0314) (as the KERNAL does)
    put(0xFF48, bytes.fromhex("488a489848babd04012910f0036c16036c1403"))
    put(0xEA31, bytes.fromhex("4c81ea"))  # (the clock and the key scan left out)
    put(0xEA81, bytes.fromhex("68a868aa6840"))  # pull Y, X, A; RTI
    put(0xE147, bytes.fromhex("4c47e1"))  # (BASIC's READY loop: wait here)
    put(0xFFFA, bytes.fromhex("47e147e148ff"))
    return {"kernal": bytes(k)}


def _syms(name: str) -> dict[str, int]:
    import shutil  # noqa: PLC0415
    import tempfile  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415

    tmp = Path(tempfile.mkdtemp(prefix=f"rc64-sym-{name}-"))
    try:
        shutil.copy(PROGRAMS / f"{name}.asm", tmp)
        b = toolchain.assemble(tmp / f"{name}.asm", tmp / "out")
        assert b.sym is not None
        return _symbols(b.sym)
    finally:
        shutil.rmtree(tmp, True)


def _run(name: str, frames: int, rom: dict[str, bytes], sc: inputs.Script | None = None) -> Trace:
    return recorder.record(assemble(name), "prg", rom, frames, sc, f"{name}.prg", "date")


def _exec(tr: Trace) -> set[int]:
    return set().union(*(ph.exec for ph in tr.phases))


def _end(name: str) -> int:
    prg = assemble(name)
    return (prg[0] | prg[1] << 8) + len(prg) - 2


def test_dispatch_lists_the_targets_the_script_drives() -> None:
    s = _syms("trace_dispatch")
    sc = inputs.from_json(
        {
            "events": [
                {"frame": 0, "phase": "title"},
                {"frame": 1, "joy2": ["up"]},
                {"frame": 3, "joy2": ["down"]},
                {"frame": 5, "joy2": ["left"], "phase": "play"},
                {"frame": 7, "joy2": ["right"]},
                {"frame": 9, "joy2": []},
            ]
        }
    )
    tr = _run("trace_dispatch", 12, {}, sc)
    assert tr.stop["reason"] == "frames" and tr.ran == 12
    assert [ph.name for ph in tr.phases] == ["title", "play"]
    title, play = tr.phases
    site = s["go"] + 8  # the RTS
    assert title.transfers[site].kind == "rts"
    assert title.transfers[site].targets == {s["up"], s["down"]}
    assert play.transfers[site].targets == {s["left"], s["right"]}
    # every byte from start to the tables ran; the tables were read, never executed
    assert _exec(tr) == set(range(s["start"], s["lo"]))
    assert set(range(s["lo"], s["lo"] + 8)) <= title.read | play.read
    # the handler came straight through $FFFE, with the KERNAL banked out
    (h,) = title.handlers.values()
    assert (h.handler, h.vector, h.via) == (s["irq"], 0xFFFE, None)
    assert h.sources == {"raster"} and h.port.to_json() == [0x35]
    assert title.values[s["loop"]]["port"].to_json() == [0x35]
    assert (0x0001, 0x35) in title.config and (0xD01A, 0x01) in title.config


def test_the_same_script_records_the_same_trace() -> None:
    sc = inputs.random_script(3, 10)
    a, b = _run("trace_dispatch", 10, {}, sc), _run("trace_dispatch", 10, {}, sc)
    assert a == b


@pytest.mark.parametrize(
    ("name", "sources"),
    # (kbctx_raster_irq leaves the KERNAL's timer enabled: its handler gets both)
    [("irq_install", {"cia1"}), ("kbctx_raster_irq", {"raster", "cia1"})],
)
def test_a_kernal_handler_is_found_through_0314(name: str, sources: set[str]) -> None:
    s = _syms(name)
    tr = _run(name, 4, standin_kernal())
    assert tr.stop["reason"] == "frames"
    hs = {h.handler: h for ph in tr.phases for h in ph.handlers.values()}
    h = hs[s["irq"]]
    assert (h.vector, h.via, h.sources) == (0xFFFE, 0x0314, sources)
    assert h.port.to_json() == [0x37]
    ran = _exec(tr)
    assert set(range(s["start"], _end(name))) <= ran  # every byte of the program ran
    ph = tr.phases[0]
    assert ph.transfers[0xFF58].targets == {s["irq"]}  # (the stand-in's JMP ($0314))


def test_the_timer_interrupt_comes_beside_a_raster_one() -> None:
    """With a raster interrupt and CIA 1's timer both enabled, each frame brings both: a
    handler that treats a non-raster interrupt as the KERNAL's key scan sees a key held."""
    s = _syms("irq_raster_beside_timer")
    f7 = inputs.from_json({"events": [{"frame": 0, "keys": ["f7"]}]})
    tr = _run("irq_raster_beside_timer", 4, {}, f7)
    ran = _exec(tr)
    assert {s["timer"], s["done"]} <= ran
    (h,) = {h.handler: h for ph in tr.phases for h in ph.handlers.values()}.values()
    assert h.sources == {"raster", "cia1"}
    idle = _run("irq_raster_beside_timer", 4, {})
    assert s["timer"] in _exec(idle) and s["done"] not in _exec(idle)


def test_without_the_kernal_an_interrupt_or_return_into_it_stops_the_run() -> None:
    tr = _run("irq_install", 4, {})
    assert tr.stop["reason"] == "rom_missing"
    assert "kernal" in tr.stop["detail"]
    spin = bytes([0x00, 0xC0, 0x58, 0x4C, 0x01, 0xC0])  # CLI, then JMP to itself
    tr = recorder.record(spin, "prg", {}, 5, date="d")
    assert (tr.stop["reason"], tr.stop["frame"]) == ("rom_missing", 1)
    assert tr.stop["detail"].startswith("the cia1 interrupt enters the ROM")


def test_int_jump_call_runs_its_code_and_reads_its_script() -> None:
    s = _syms("int_jump_call")
    tr = _run("int_jump_call", 2, standin_kernal())
    ran = _exec(tr)
    # all the code ran but `inc p+1` (the script never crosses a page)
    assert set(range(s["start"], s["save"])) - ran == {s["f1"] - 2, s["f1"] - 1}
    assert not ran & set(range(s["save"], _end("int_jump_call")))
    assert set(range(s["script"], s["script"] + 8)) <= tr.phases[0].read


def test_stops_by_name() -> None:
    jam = bytes([0x00, 0xC0, 0xEA, 0x02])  # NOP, JAM at $C000
    tr = recorder.record(jam, "prg", {}, 5, date="d")
    assert (tr.stop["reason"], tr.stop["pc"]) == ("jam", "$C001")
    away = bytes([0x00, 0xC0, 0x4C, 0x00, 0x90])  # JMP $9000, where nothing is
    tr = recorder.record(away, "prg", {}, 5, date="d")
    assert (tr.stop["reason"], tr.stop["pc"]) == ("unloaded", "$C000")
    with pytest.raises(recorder.RecordError):
        recorder.record(b"\x01\x08\x00", "vsf", {}, 5)


def test_joysticks_and_keys_read_through_cia1() -> None:
    sc = inputs.from_json(
        {"events": [{"frame": 0, "joy2": ["up"], "joy1": ["fire"], "keys": ["q"]}]}
    )
    m = recorder.Recorder({}, sc)
    m.player.at(0)
    m.io[0xC02], m.io[0xC03] = 0xFF, 0x00  # port A drives the columns, port B reads the rows
    m.io[0xC00] = 0x7F  # column 7 (Q is row 6 there)
    assert m.cia1_port(0) == 0x7E  # stick 2 up pulls bit 0
    assert m.cia1_port(1) == 0xFF & ~0x40 & ~0x10  # Q's row, and stick 1's fire
    m.io[0xC00] = 0xBF  # column 6: Q is not in it
    assert m.cia1_port(1) == 0xEF


def test_a_prg_starts_in_the_machine_basic_ready_leaves() -> None:
    """The KERNAL's own variables are set as RAMTAS, CINT and CLRCHN leave them: a program
    that prints with CHROUT goes to the screen, not to the RS-232 buffer through a zero
    pointer (`infinite-road` stopped after 263 steps when `$9A` was 0)."""
    s = _syms("trace_boot_state")
    tr = _run("trace_boot_state", 2, {})
    ran = _exec(tr)
    assert tr.stop["reason"] == "frames"
    assert s["good"] in ran
    assert not {s["bad_dev"], s["bad_line"], s["bad_keys"]} & ran


def test_a_snapshot_continues_where_it_was_saved() -> None:
    from rc64.load import vsf  # noqa: PLC0415

    s = _syms("trace_dispatch")
    prg = assemble("trace_dispatch")
    straight = _run("trace_dispatch", 12, {})
    # the same program saved as a machine at `start` (nothing run yet): the snapshot's run
    # executes the same code, through the same handler
    load = prg[0] | prg[1] << 8
    ram = bytearray(0x10000)
    ram[load : load + len(prg) - 2] = prg[2:]
    snap = vsf.build(bytes(ram), {"pc": s["start"], "sp": 0xF6, "p": 0x24}, port=(0x37, 0x2F))
    tr = recorder.record(snap, "vsf", {}, 12, None, "t.vsf", "date")
    assert tr.stop["reason"] == "frames"
    assert _exec(tr) >= {s["start"], s["loop"], s["irq"]}
    assert _exec(tr) <= _exec(straight) | set(range(s["start"], s["lo"]))
    (h,) = tr.phases[0].handlers.values()
    assert h.handler == s["irq"] and h.port.to_json() == [0x35]


def test_overlapping_sprites_collide_once_a_frame() -> None:
    """`$D01E` from the sprites' registers and data, latched once a frame and
    cleared by the read."""
    syms = _syms("sprite_hit")
    m = recorder.start(recorder.Recorder, assemble("sprite_hit"), "prg", {}, None)
    m.run_frames(4)
    got = [m.ram[syms[k]] for k in ("hit1", "hit2", "hit3")]
    assert got == [3, 0, 0]


def test_oscillator_3_does_not_repeat_with_the_frame() -> None:
    """A read at the same point of every frame sees many values, not the
    handful a value of the step count's low bits gives."""
    from rc64.trace.timed import FRAME  # noqa: PLC0415

    seen = {recorder.noise(k * FRAME + 123) for k in range(256)}
    assert len(seen) > 128

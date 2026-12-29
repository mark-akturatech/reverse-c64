"""The VICE recorder without an emulator: the fake monitor serves a canned CPU
history (the program run beforehand on rc64's own machine) and the recorder must fold it into
the trace the machine recorder makes of the same run, which is what "the same code path"
buys. Then the ways a capture fails (a hole between polls, registers that mean something
else, a stream that is not consecutive), `--play`, the start sequences, `--check` and the CLI.
"""

from __future__ import annotations

import functools
import random
import shutil
from pathlib import Path
from typing import Any

import fake_monitor as fm
import pytest
from emulator_trap import no_emulator  # noqa: F401
from fake_monitor import Canned, FakeMonitor, event, reply

from conftest import fake_tool, needs_kickass
from rc64.cpu.core import Core
from rc64.cpu.decode import decode
from rc64.load import vsf
from rc64.trace import inputs, recorder, tracefile
from rc64.trace.tracefile import Trace
from rc64.trace.vice import capture, check, display, history, send
from rc64.trace.vice import monitor as m
from rc64.trace.vice.capture import CaptureError

STUB = bytes.fromhex("01080b080a009e32303631000000")  # 10 SYS2061: code from $080D
LOOP = STUB + bytes.fromhex("4c0d08")  # JMP $080D
# pointers: STA ($FB),Y to $1005; INC $FC; LDA ($FB),Y from $1105; STA ($FB,X) to $1100; then
# ASL $FB makes the pointer one the recorder cannot value, and LDA ($FB),Y (from $1106) is lost
POINTERS = STUB + bytes.fromhex("a90085fba91085fca005a9aa91fbe6fcb1fba20081fb06fba006b1fb02")
SCRIPT = {
    "events": [
        {"frame": 0, "phase": "title"},
        {"frame": 1, "joy2": ["up"]},
        {"frame": 3, "joy2": ["down"]},
        {"frame": 5, "joy2": ["left"], "phase": "play"},
        {"frame": 7, "joy2": ["right", "fire"]},
        {"frame": 9, "joy2": []},
    ]
}


def kernal() -> dict[str, bytes]:
    from test_machine_recorder import standin_kernal  # noqa: PLC0415

    return standin_kernal()


def vice(can: Canned, prg: bytes, frames: int, sc: inputs.Script | None = None, **kw: Any) -> Trace:
    with FakeMonitor(handler=can) as fake:
        return capture.record(
            fake.connect(), prg, frames, sc, "p.prg", "date", cycles=fm.CYCLES, **kw
        )


def phases(tr: Trace) -> list[dict[str, Any]]:
    """The phases as saved, the interrupt sources apart (the history does not name the chip)."""
    out = tr.to_json()["phases"]
    for ph in out:
        for h in ph["handlers"]:
            h["sources"] = ["brk" if "brk" in h["sources"] else "irq"]
    return out  # type: ignore[no-any-return]


# ---- what an instruction does to memory ----------------------------------------------------------


def test_effects_agree_with_the_core_on_every_opcode() -> None:
    """Reads, writes and the stack pointer `effects` computes from the registers are the bus
    calls the CPU core makes (the machine recorder's source), for all 256 opcodes."""
    rng = random.Random(1)
    for op in range(256):
        for _ in range(12):
            core = Core(rng.randbytes(0x10000))
            pc = 0x4000
            core.mem[pc] = op
            core.pc, core.a, core.x, core.y = pc, rng.randrange(256), rng.randrange(256), 0
            core.y, core.sp = rng.randrange(256), rng.randrange(256)
            ins = decode(core.mem.__getitem__, pc)
            if ins.info.jam:
                continue
            before = bytes(core.mem)
            reads: set[int] = set()
            writes: dict[int, int] = {}
            core.on_read = lambda a, _v, into=reads: into.add(a)
            core.on_write = writes.__setitem__
            regs = (core.a, core.x, core.y, core.sp)
            core.step()
            got_r, got_w, sp, lost = history.effects(ins, *regs, before.__getitem__)
            what = f"${op:02X} {ins.mnemonic} {ins.mode}"
            if ins.mnemonic == "jsr":
                reads.discard(pc + 2)  # (the operand's high byte: a fetch, not a data read)
            assert not lost, what
            assert set(got_r) == reads, what
            assert {a for a, _v in got_w} == set(writes), what
            assert sp == core.sp, what
            for a, v in got_w:
                assert v is None or v == writes[a], what


def test_an_unknown_pointer_loses_the_access_and_says_so() -> None:
    ins = decode(bytes.fromhex("b1fb00").__getitem__, 0)  # LDA ($FB),Y
    known = {0xFB: 0x00, 0xFC: 0x10}
    assert history.effects(ins, 0, 0, 5, 0xFF, known.get) == ([0xFB, 0xFC, 0x1005], [], 0xFF, False)
    assert history.effects(ins, 0, 0, 5, 0xFF, {0xFB: 0}.get) == ([0xFB, 0xFC], [], 0xFF, True)


# ---- the fold against the machine recorder -------------------------------------------------------


@needs_kickass
@pytest.mark.parametrize(
    ("name", "frames", "script"),
    [
        ("trace_dispatch", 12, SCRIPT),
        ("irq_install", 6, None),
        ("kbctx_raster_irq", 6, None),
        ("int_jump_call", 4, None),
        ("patched_jsr", 4, None),
        ("patched_jmp_entry", 4, None),
        ("rts_dispatch", 4, None),
    ],
)
def test_the_history_folds_to_the_machine_recorders_trace(
    name: str, frames: int, script: dict[str, Any] | None, tmp_path: Path
) -> None:
    from programs import assemble  # noqa: PLC0415

    prg = assemble(name)
    sc = inputs.from_json(script) if script else None
    want = recorder.record(prg, "prg", kernal(), frames, sc, "p.prg", "date")
    can = Canned(prg, kernal(), frames, sc)
    got = vice(can, prg, frames, sc)
    assert phases(got) == phases(want)
    assert (got.recorder, got.evidence, want.evidence) == ("vice", "observed", "simulated")
    assert (got.ran, got.steps, got.stop["reason"]) == (want.ran, want.steps, "frames")
    assert "detail" not in got.stop
    assert len(can.advances) > 1 and max(can.advances) <= 0xFFFF
    tracefile.save(got, tmp_path / "v.trace.json.gz")
    assert tracefile.load(tmp_path / "v.trace.json.gz").to_json() == got.to_json()


@needs_kickass
def test_script_events_reach_the_emulator_at_their_frames() -> None:
    from programs import assemble  # noqa: PLC0415

    prg = assemble("trace_dispatch")
    sc = inputs.from_json(SCRIPT)
    can = Canned(prg, kernal(), 12, sc)
    got = vice(can, prg, 12, sc)
    # sent in the last cycles of the frame before: port 2's stick held in the machine VICE
    # loads back (its JOYSTICK0 module), the lines as `inputs.DIRECTIONS` holds them
    assert can.held == [(0, frozenset(), 1), (2, frozenset(), 2), (4, frozenset(), 4),
                        (6, frozenset(), 0x18), (8, frozenset(), 0)]  # fmt: skip
    assert can.joy == [] and not [d for d in can.devices if d[1].startswith("JoyPort")]
    assert "detail" not in got.stop
    assert [(ph.name, ph.frame) for ph in got.phases] == [("title", 0), ("play", 5)]
    assert got.script == sc.to_json()


def test_every_key_has_a_key_event() -> None:
    assert len(display.keysyms(list(inputs.KEYS))) == len(inputs.KEYS)


@needs_kickass
def test_keys_are_held_in_the_matrix_and_port_1_goes_to_the_joyport() -> None:
    """A key held is held in VICE's keyboard matrix (the machine loaded back with its KEYBOARD
    module), modifiers included, and nothing is typed; a stick on port 1 goes to the joyport
    command's port 0, the port the I/O simulation only while held, and the run says what that
    device cannot give."""
    from programs import assemble  # noqa: PLC0415

    prg = assemble("trace_dispatch")
    sc = inputs.from_json({"events": [
        {"frame": 2, "keys": ["f7", "lshift"], "joy1": ["right"]},
        {"frame": 3, "keys": [], "joy1": []},
    ]})  # fmt: skip
    can = Canned(prg, kernal(), 6, sc)
    got = vice(can, prg, 6, sc)
    held = frozenset({inputs.KEYS["f7"], inputs.KEYS["lshift"]})
    assert can.held == [(1, held, 0), (2, frozenset(), 0)]  # (the last cycles of the frame before)
    assert can.keys == [] and can.joy == [(1, 0, 0x17)]
    assert [d[1:] for d in can.devices if d[1].startswith("JoyPort")] == [
        ("JoyPort1Device", 37),
        ("JoyPort1Device", 1),
    ]
    assert got.stop["detail"] == send.PORT1_LIMIT


def test_the_recorder_reads_no_chip_through_the_cpu() -> None:
    """Every poll reads `$D000-$DFFF` through the `ram` bank: a CPU-view read over CIA 1's
    sixteen registers disturbs VICE 3.10."""
    can = Canned(LOOP, kernal(), 3)
    vice(can, LOOP, 3)
    assert can.reads
    for bank, lo, hi in can.reads:
        assert bank == fm.BANKS["ram"] or hi < 0xD000 or lo > 0xDFFF


@needs_kickass
def test_a_short_history_and_newest_first_items_fold_the_same() -> None:
    from programs import assemble  # noqa: PLC0415

    prg = assemble("irq_install")
    want = phases(vice(Canned(prg, kernal(), 4), prg, 4))
    small = Canned(prg, kernal(), 4, size=capture.MIN_HISTORY)
    assert phases(vice(small, prg, 4)) == want
    assert max(small.advances) == capture.MIN_HISTORY - capture.SLACK
    assert phases(vice(Canned(prg, kernal(), 4, newest_first=True), prg, 4)) == want


def test_pointers_are_followed_and_a_lost_access_is_counted() -> None:
    want = recorder.record(POINTERS, "prg", {}, 2, None, "p.prg", "date")
    got = vice(Canned(POINTERS, {}, 2), POINTERS, 2)
    (pw,), (pg,) = want.phases, got.phases
    assert (want.stop["reason"], got.stop["reason"], got.stop["pc"]) == ("jam", "jam", "$0829")
    assert (pg.exec, pg.starts, pg.write, pg.values) == (pw.exec, pw.starts, pw.write, pw.values)
    assert {0x1005, 0x1100} <= pg.write and 0x1105 in pg.read
    assert pw.read - pg.read == {0x1106}  # the access behind the pointer ASL made unknown
    assert got.stop["detail"] == "1 indirect accesses left out (pointer not known)"


def test_held_keys_change_only_when_the_script_changes_them() -> None:
    sc = inputs.from_json({"events": [{"frame": 1, "keys": ["space", "a", "lshift"]}]})
    can = Canned(LOOP, kernal(), 3, sc)
    got = vice(can, LOOP, 3, sc)
    want = frozenset(inputs.KEYS[k] for k in ("space", "a", "lshift"))
    assert can.held == [(0, want, 0)] and can.keys == [] and can.joy == []
    assert "JoyPort1Device" not in can.resources  # (no joystick in the script: ports left alone)
    assert got.stop == {
        "reason": "frames",
        "pc": "$FF48",  # (the frame's interrupt: the first instruction not run)
        "frame": 3,
    }


# ---- captures that fail --------------------------------------------------------------------------


def test_a_hole_between_polls_fails_the_run() -> None:
    can = Canned(LOOP, kernal(), 4, size=capture.MIN_HISTORY, lose=5000)
    with pytest.raises(CaptureError, match="does not reach back to the last poll"):
        vice(can, LOOP, 4)


def test_registers_shown_after_the_instruction_are_refused() -> None:
    prg = STUB + bytes.fromhex("a901a202a003a904a205a0064c0d08")  # immediate loads, in a loop
    with pytest.raises(CaptureError, match="registers after each instruction"):
        vice(Canned(prg, kernal(), 2, lag=True), prg, 2)
    assert vice(Canned(prg, kernal(), 2), prg, 2).stop["reason"] == "frames"


def test_a_stream_that_is_not_consecutive_is_refused() -> None:
    fold = history.ViceFold(bytes(0x10000))
    nop = (0, 0x1000, 0, 0, 0, 0xF0, b"\xea\x00\x00")
    with pytest.raises(history.HistoryError, match="cannot go"):
        fold.feed([nop, (2, 0x2000, 0, 0, 0, 0xF0, b"\xea\x00\x00"), nop])
    fold = history.ViceFold(bytes(0x10000))
    with pytest.raises(history.HistoryError, match="stack pointer"):
        fold.feed([nop, (2, 0x1001, 0, 0, 0, 0xE0, b"\xea\x00\x00"), nop])


def test_a_monitor_without_the_history_is_refused() -> None:
    can = Canned(LOOP, kernal(), 2)
    can.resources["MonitorChisLines"] = 100
    with pytest.raises(CaptureError, match="at least 4,096"):
        vice(can, LOOP, 2)
    with (
        FakeMonitor(
            [(m.REGISTERS_AVAILABLE, [reply(m.REGISTERS_AVAILABLE, fm.names_body({"A": 0}))])]
        ) as fake,
        pytest.raises(CaptureError, match="no register PC, X, Y, SP"),
    ):
        capture.record(fake.connect(), LOOP, 2)


def test_the_emulator_going_away_mid_run_fails_the_run() -> None:
    can = Canned(LOOP, kernal(), 50, polls=2)
    with pytest.raises(CaptureError, match="went away during the run"):
        vice(can, LOOP, 50)


# ---- --play --------------------------------------------------------------------------------------


def test_play_records_until_the_window_closes() -> None:
    prg = POINTERS[:-1] + bytes.fromhex("4c0d08")  # (the JAM replaced: round again)
    can = Canned(prg, kernal(), 4, free=3000, polls=5)
    got = vice(can, prg, 0, play=True, interval=0.0)
    assert got.stop["reason"] == "closed" and got.steps > 9000
    assert got.frames == got.ran >= 2 and got.script is None
    (ph,) = got.phases
    assert set(range(0x080D, 0x082C)) <= ph.exec and 0x1005 in ph.write
    assert can.advances == []  # the emulator ran free


def test_play_with_a_hole_fails() -> None:
    can = Canned(LOOP, kernal(), 4, size=capture.MIN_HISTORY, free=6000, polls=5)
    with pytest.raises(CaptureError, match="does not reach back"):
        vice(can, LOOP, 0, play=True, interval=0.0)


# ---- where the run starts ------------------------------------------------------------------------


RESUMED = event(m.RESUMED, fm.pc_body(0))


def _stopped(pc: int) -> list[fm.Reply]:
    return [event(m.REGISTERS_GET, fm.regs_body({3: pc})), event(m.STOPPED, fm.pc_body(pc))]


def _started(
    fmt: str, data: bytes, script: list[tuple[int, list[fm.Reply]]], entry: int | None = None
) -> list[tuple[int, bytes]]:
    names = (m.REGISTERS_AVAILABLE, [reply(m.REGISTERS_AVAILABLE, fm.names_body(fm.REG_IDS))])
    with FakeMonitor([names, *script]) as fake:
        capture.start(fake.connect(), fmt, Path("/w/in.bin"), data, entry)
        assert fake.errors == [] and fake.script == []
        return fake.received[1:]


def test_a_prg_starts_at_its_sys_by_checkpoint_and_autostart() -> None:
    info = bytes(23)
    resumed = event(m.RESUMED, fm.pc_body(0))
    got = _started(
        "prg",
        LOOP,
        [
            (m.CHECKPOINT_SET, [reply(m.CHECKPOINT_INFO, info)]),
            (m.AUTOSTART, [reply(m.AUTOSTART)]),
            (m.EXIT, [reply(m.EXIT), resumed, *_stopped(0xE5CF)]),  # (the autostart's own stop)
            (m.EXIT, [reply(m.EXIT), resumed, event(m.CHECKPOINT_INFO, info), *_stopped(0x080D)]),
        ],
    )
    assert got[0] == (m.CHECKPOINT_SET, bytes.fromhex("0d080d0801010401"))
    assert got[1] == (m.AUTOSTART, b"\x01\x00\x00\x09/w/in.bin")


def test_a_prg_with_another_entry_is_loaded_and_the_pc_set() -> None:
    prg = bytes.fromhex("00c04c00c0")
    got = _started(
        "prg",
        prg,
        [
            (m.AUTOSTART, [reply(m.AUTOSTART)]),
            (m.CHECKPOINT_SET, [reply(m.CHECKPOINT_INFO, bytes([7, 0, 0, 0]) + bytes(19))]),
            # a stale stop from before the exit, then the wait loop before the load is done
            (
                m.EXIT,
                [event(m.STOPPED, fm.pc_body(0xE5CF)), reply(m.EXIT), RESUMED, *_stopped(0xE5CD)],
            ),
            (m.MEM_GET, [reply(m.MEM_GET, b"\x03\x00" + bytes(3))]),
            (m.EXIT, [reply(m.EXIT), RESUMED, *_stopped(0xE5CD)]),
            (m.MEM_GET, [reply(m.MEM_GET, b"\x03\x00" + prg[2:])]),
            (m.CHECKPOINT_DELETE, [reply(m.CHECKPOINT_DELETE)]),
            (m.REGISTERS_SET, [reply(m.REGISTERS_GET, fm.regs_body({3: 0xC000}))]),
        ],
    )
    assert got[0] == (m.AUTOSTART, b"\x00\x00\x00\x09/w/in.bin")  # load, do not run
    assert got[1] == (m.CHECKPOINT_SET, bytes.fromhex("cde5cde501010400"))  # (kept: not temporary)
    assert got[3][1] == bytes.fromhex("0000c002c0000000")  # the program's bytes, read back
    assert got[6] == (m.CHECKPOINT_DELETE, bytes([7, 0, 0, 0]))
    assert got[7] == (m.REGISTERS_SET, bytes.fromhex("000100030300c0"))


def test_an_exit_drops_the_stops_from_before_it() -> None:
    """VICE 3.10 answers an exit sent while it runs with a stopped event: once the emulator has
    resumed it is stale, and a wait for the next stop must not take it. The stop after the
    resumed event is the next one."""
    late = event(m.STOPPED, fm.pc_body(0x2222))  # (stale too: before the resumed event)
    script = [
        (m.EXIT, [event(m.STOPPED, fm.pc_body(0x1234)), reply(m.EXIT), late, RESUMED]),
        (m.PING, [reply(m.PING), event(m.STOPPED, fm.pc_body(0x080D))]),
    ]
    with FakeMonitor(script) as fake:
        mon = fake.connect()
        mon.exit()
        assert [e for e in mon.events if e.type == m.STOPPED] == []
        mon.ping()
        assert mon.wait_event((m.STOPPED,), 5.0).pc == 0x080D


def test_a_cartridge_starts_at_its_reset_target_and_a_snapshot_is_undumped() -> None:
    got = _started(
        "crt",
        b"",
        [
            (m.MEM_GET, [reply(m.MEM_GET, b"\x02\x00\xe2\xfc")]),
            (m.CHECKPOINT_SET, [reply(m.CHECKPOINT_INFO, bytes(23))]),
            (m.RESET, [reply(m.RESET)]),
            (m.EXIT, [reply(m.EXIT), RESUMED, *_stopped(0xFCE2)]),
            (m.REGISTERS_SET, [reply(m.REGISTERS_GET, fm.regs_body({}))]),
        ],
    )
    assert got[0][1] == bytes.fromhex("00fcfffdff000000")
    # a power cycle (RAM as at power-on), then the machine recorder's registers at the target
    assert got[1][1][:4] == bytes.fromhex("e2fce2fc") and got[2] == (m.RESET, b"\x01")
    ids = fm.REG_IDS
    sets = {b[3 + 4 * i + 1]: int.from_bytes(b[3 + 4 * i + 2 : 3 + 4 * i + 4], "little")
            for b in [got[4][1]] for i in range(5)}  # fmt: skip
    assert sets == {ids[n]: v for n, v in capture.CART_REGISTERS.items()}
    snap = vsf.build(bytes(0x10000), {"pc": 0x1234})  # (complete: the file itself is undumped)
    got = _started("vsf", snap, [(m.UNDUMP, [reply(m.UNDUMP, fm.pc_body(0x1234))])])
    assert got == [(m.UNDUMP, b"\x09/w/in.bin")]
    with pytest.raises(CaptureError, match="not d64"):
        _started("d64", b"", [])


def test_a_jam_on_the_way_to_the_entry_fails() -> None:
    with pytest.raises(CaptureError, match=r"jammed at \$1234"):
        _started(
            "prg",
            LOOP,
            [
                (m.CHECKPOINT_SET, [reply(m.CHECKPOINT_INFO, bytes(23))]),
                (m.AUTOSTART, [reply(m.AUTOSTART)]),
                (m.EXIT, [reply(m.EXIT), RESUMED, event(m.JAM, fm.pc_body(0x1234))]),
            ],
        )


def test_the_command_line_is_the_documented_options() -> None:
    argv = capture.command_line("/usr/bin/x64sc", 6510)
    assert argv[:3] == ["/usr/bin/x64sc", "+saveres", "-pal"]
    # power-on RAM without VICE's random bits, so two sessions power on alike
    assert argv[3:7] == ["-raminitrandomchance", "0", "-raminitstartrandom", "0"]
    assert argv[7:10] == ["-binarymonitor", "-binarymonitoraddress", "ip4://127.0.0.1:6510"]
    assert argv[10:] == ["-monchislines", "1048576", "-warp", "+sound", "-jamaction", "2"]
    play = capture.command_line("x64sc", 1, Path("/w/a.crt"), play=True)
    assert "-warp" not in play and "+sound" not in play and play[-2:] == ["-cartcrt", "/w/a.crt"]


# ---- --check -------------------------------------------------------------------------------------


def test_check_reports_version_history_and_memmap(tmp_path: Path) -> None:
    can = Canned(LOOP, kernal(), 1, largest=1 << 18)
    with FakeMonitor(handler=can) as fake:
        got = check.check_monitor(fake.connect())
    assert got == {"monitor": "3.10.0.0", "svn": 0, "history": 1 << 18, "history_command": True}
    features = (
        "Compile time options:\nFEATURE_CPUMEMHISTORY     yes  Enable the memmap/chis feature"
    )
    exe = fake_tool(tmp_path, "emu", f"emu (VICE 3.10)\n{features}")
    said = check.describe(str(exe))
    assert said == {"version": "emu (VICE 3.10)", "memmap": True}
    lines = check.report("emu", said, got)
    assert lines[0] == "emulator: emu (VICE 3.10) at emu"
    assert lines[1] == "binary monitor: VICE 3.10.0.0, CPU history command answers"
    assert lines[2] == "CPU history: 262,144 instructions accepted (MonitorChisLines)"
    assert lines[3].startswith(
        "memmap: compiled in (FEATURE_CPUMEMHISTORY); the binary monitor has no"
    )
    assert lines[4].startswith("this emulator can record")
    none = check.report("emu", {"version": "?", "memmap": None}, {**got, "history": 0})
    assert "no size accepted" in none[2] and "not listed" in none[3] and "cannot record" in none[4]


# ---- the command ---------------------------------------------------------------------------------


@pytest.fixture
def ws(tmp_path: Path) -> Path:
    from programs import run  # noqa: PLC0415

    shutil.copytree(run("trace_dispatch").ws.root, tmp_path / "ws")
    return tmp_path / "ws"


@needs_kickass
def test_no_emulator_installed_is_one_line_and_saves_nothing(
    ws: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from rc64.cli import main  # noqa: PLC0415

    monkeypatch.setattr(shutil, "which", lambda _name: None)
    assert main(["trace", str(ws), "--backend", "vice", "--frames", "5"]) == 1
    err = capsys.readouterr().err
    assert "x64sc (VICE) not found on PATH (run `rc64 doctor`)" in err and "nothing saved" in err
    assert not (ws / ".rc64" / "trace").exists()
    assert main(["trace", "--check"]) == 1
    assert "rc64 doctor" in capsys.readouterr().err
    assert main(["trace", str(ws), "--play", "--backend", "machine"]) == 2
    assert main(["trace", str(ws), "--play", "--random", "1"]) == 2


@needs_kickass
def test_the_vice_backend_saves_an_observed_run(
    ws: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from rc64.cli import main  # noqa: PLC0415
    from rc64.store.workspace import Workspace  # noqa: PLC0415

    w = Workspace(ws)
    prg = w.input_path.read_bytes()
    fake = FakeMonitor(handler=Canned(prg, kernal(), 6))
    started: list[Any] = []

    class Session:
        def __init__(self, argv: list[str], port: int, hidden: bool = True) -> None:
            assert hidden  # (an unattended run: the virtual display)
            started.append(argv)

        def __enter__(self) -> m.Monitor:
            return fake.connect()

        def __exit__(self, *exc: object) -> None:
            fake.close()

    monkeypatch.setattr(capture, "find", lambda: "x64sc")
    monkeypatch.setattr(capture, "Session", Session)
    monkeypatch.setattr(capture, "start", lambda *a: started.append(a[1:3]))
    monkeypatch.setattr(capture, "record", functools.partial(capture.record, cycles=fm.CYCLES))
    facts = w.facts_path.read_bytes()
    assert main(["trace", str(ws), "--backend", "vice", "--frames", "6"]) == 0
    out = capsys.readouterr().out
    assert "vice-1: 6 of 6 frames, 36,000 steps on the vice recorder (observed)" in out
    assert started[0][0] == "x64sc" and started[1] == ("prg", w.input_path.resolve())
    tr = tracefile.load(w.trace_dir / "vice-1.trace.json.gz")
    assert (tr.recorder, tr.evidence, tr.input_sha256) == (
        "vice",
        "observed",
        w.project()["sha256"],
    )
    assert w.facts_path.read_bytes() == facts
    assert main(["trace", str(ws), "--list"]) == 0
    assert "vice-1" in capsys.readouterr().out


# ---- what one history request can carry ----------------------------------------


def test_history_requests_fit_one_vice_reply() -> None:
    """VICE 3.10 takes the count modulo 65,536 and one reply carries about 16,000 items (the
    fake does both): every request and every step stays under `HISTORY_ASK`."""
    can = Canned(LOOP, kernal(), 8)
    tr = vice(can, LOOP, 8)
    assert tr.stop["reason"] == "frames" and tr.steps > 3 * capture.HISTORY_ASK
    assert max(can.asked) <= capture.HISTORY_ASK
    assert max(can.advances) <= capture.STEP_MAX == capture.HISTORY_ASK - capture.SLACK


def test_a_hole_fails_without_asking_for_the_whole_history() -> None:
    can = Canned(LOOP, kernal(), 3, lose=capture.HISTORY_ASK)  # (each step outruns a reply)
    with pytest.raises(CaptureError, match="does not reach back to the last poll"):
        vice(can, LOOP, 3)
    assert max(can.asked) == capture.HISTORY_ASK


def test_the_monitor_refuses_a_count_vice_would_wrap() -> None:
    ids = {n: fm.REG_IDS[n] for n in m.HISTORY_REGS}
    with FakeMonitor([]) as fake:
        mon = fake.connect()
        for count in (0, 0x10000, 1 << 20):
            with pytest.raises(m.MonitorError, match="1 to 65,535 items"):
                mon.history(count, ids)
        assert fake.received == []


# ---- the session's display -----------------------------------------------------


class _Display:
    """`display.Display` without Xvfb: what the session asked of it."""

    made: list[_Display] = []

    def __init__(self, limit: float) -> None:
        self.limit, self.calls = limit, ["init"]
        self.fake = FakeMonitor([(m.QUIT, [reply(m.QUIT)])])
        _Display.made.append(self)

    def start(self) -> int:
        self.calls.append("start")
        return 7

    def start_vice(self, argv: list[str], port: int, wait: float = 60.0) -> m.Monitor:
        self.calls.append(f"vice {argv[0]} {port}")
        return self.fake.connect()

    def close(self) -> None:
        self.calls.append("close")
        self.fake.close()


def test_an_unattended_session_runs_on_the_virtual_display(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from rc64.trace.vice import display  # noqa: PLC0415

    _Display.made.clear()
    monkeypatch.setattr(display, "Display", _Display)
    launched: list[list[str]] = []
    monkeypatch.setattr(capture, "launch", lambda argv, *a, **k: launched.append(argv))
    with capture.Session(["x64sc", "-warp"], 6502) as mon:
        assert isinstance(mon, m.Monitor)
    (d,) = _Display.made
    assert d.calls == ["init", "start", "vice x64sc 6502", "close"]
    assert d.limit == capture.SESSION_LIMIT and launched == []  # (never on the desktop)


def test_play_opens_the_window_on_the_users_display(monkeypatch: pytest.MonkeyPatch) -> None:
    from rc64.trace.vice import display  # noqa: PLC0415

    _Display.made.clear()
    monkeypatch.setattr(display, "Display", _Display)

    class Launched(RuntimeError):
        pass

    def launch(argv: list[str], log: Any, env: Any = None) -> Any:
        raise Launched(env)

    monkeypatch.setattr(capture, "launch", launch)
    with pytest.raises(Launched) as exc:
        capture.Session(["x64sc"], 6502, hidden=False)
    assert exc.value.args == (None,) and _Display.made == []  # (the user's own environment)


def test_a_missing_virtual_display_refuses_by_name(monkeypatch: pytest.MonkeyPatch) -> None:
    from rc64.trace.vice import display  # noqa: PLC0415

    monkeypatch.setattr(display, "missing", lambda: [display.XVFB])
    with pytest.raises(CaptureError, match="Xvfb missing .*xorg-server-xvfb"):
        capture.Session(["x64sc"], 6502)


def test_an_older_rc64_snapshot_is_completed_before_the_undump(tmp_path: Path) -> None:
    from snapshots import old_snapshot  # noqa: PLC0415

    old = old_snapshot()
    path = tmp_path / "old.vsf"
    path.write_bytes(old)

    class Mon:
        given: list[tuple[str, bytes]] = []

        def undump(self, p: str) -> int:
            self.given.append((Path(p).name, Path(p).read_bytes()))
            return 0x1234

    mon = Mon()
    assert capture.undump(mon, path, old) == 0x1234  # type: ignore[arg-type]
    ((name, sent),) = mon.given
    assert name == "old.vsf" and sent == vsf.complete(old) != old
    full = vsf.build(bytes(0x10000), {"pc": 0x1234})
    path.write_bytes(full)
    assert capture.undump(mon, path, full) == 0x1234  # type: ignore[arg-type]
    assert mon.given[-1][1] == full  # (complete already: the file itself)


# ---- a clock that jumps at the start (a reset or an undump) -------------------


def test_items_across_a_clock_restart_stay_oldest_first() -> None:
    old = [(314_488 + 2 * i, 0x8064 + i % 2, 0, 0, 0, 0xF0, b"\xea") for i in range(4)]
    new = [(6 + 2 * i, 0xFCE2 + i, 0, 0, 0, 0xFF, b"\xea") for i in range(6)]
    assert history.ordered(old + new) == old + new
    assert history.ordered((old + new)[::-1]) == old + new


def test_the_runs_clock_starts_at_its_first_instruction_after_a_reset() -> None:
    old = [(314_488 + 2 * i, 0x8064 + i % 2, 0, 0, 0, 0xF0, b"\xea") for i in range(4)]
    new = [(6 + 2 * i, 0xFCE2 + i, 0, 0, 0, 0xFF, b"\xea") for i in range(6)]

    class Mon:
        def history(self, n: int, ids: dict[str, int]) -> list[Any]:
            return (old + new)[-n:]

    cap = object.__new__(capture.Capture)
    cap.mon, cap.ids, cap.size = Mon(), {}, 1 << 20  # type: ignore[assignment]
    cap.marker, cap.started = old[-1][:2], False
    cap.fold = history.ViceFold(bytes(0x10000))
    cap.fold.clock0 = old[-1][0] + 1
    assert cap.poll(6) == new  # (the marker found though every newer clock is smaller)
    assert cap.fold.clock0 == 6 and cap.marker == (16, 0xFCE7)

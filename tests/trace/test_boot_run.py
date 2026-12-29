"""The boot run (`trace/vice/boot_run.py`, load-to-run L4 and L5) against a fake monitor: a
scripted machine whose frames say when the drive's motor runs, which bytes are written and where
the CPU is. No emulator, no display: process starts are trapped (`emulator_trap`)."""

from __future__ import annotations

import struct
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fake_monitor as fm  # noqa: E402
from emulator_trap import no_emulator  # noqa: E402, F401
from fake_monitor import FakeMonitor, event, reply  # noqa: E402

from conftest import needs_kickass  # noqa: E402
from rc64.load import vsf  # noqa: E402
from rc64.trace.vice import boot_run, capture, display  # noqa: E402
from rc64.trace.vice import monitor as m  # noqa: E402

CPI = 4  # cycles an instruction in the scripted machine
FRAME = 1000  # cycles a frame here (the run is told so)


class Scripted:
    """A machine by frame: `motor(frame)`, `writes` {frame: [addresses]}, `pc(frame)`,
    `op(frame)` (the instruction bytes run), `led(frame)`; `ram` its memory at the start;
    `typed` (frame, text) for each keyboard feed, and `on_key` what a feed does to it."""

    def __init__(
        self,
        motor: Callable[[int], bool],
        writes: dict[int, list[int]] | None = None,
        pc: Callable[[int], int] = lambda f: 0xE5CD,
        lacks: tuple[str, ...] = (),
        bad_picture: bool = False,
        op: Callable[[int], bytes] = lambda f: b"\xea",
        led: Callable[[int], bool] = lambda f: False,
        ram: bytes | None = None,
        on_key: Callable[[Scripted, bytes], None] | None = None,
    ) -> None:
        self.bad_picture = bad_picture
        self.op, self.led, self.on_key = op, led, on_key
        self.typed: list[tuple[int, bytes]] = []
        self.reads: list[tuple[int, int, int]] = []  # main memory reads: bank, start, end
        self.motor, self.writes, self.pc = motor, writes or {}, pc
        self.clock = 0
        self.ram = bytearray(ram if ram is not None else bytes(0x10000))
        self.applied = 0
        self.resources: dict[str, int] = {}
        self.lacks = lacks
        self.autostarted: list[str] = []
        self.dumps: list[int] = []
        self.spaces: list[int] = []

    def frame(self) -> int:
        return self.clock // FRAME

    def _apply(self) -> None:
        for f in range(self.applied, self.frame() + 1):
            for a in self.writes.get(f, []):
                self.ram[a] = (self.ram[a] + 1) & 0xFF
        self.applied = self.frame() + 1

    def __call__(self, ctype: int, body: bytes) -> list[Any]:
        if ctype == m.RESOURCE_SET:
            n = body[1]
            name = body[2 : 2 + n].decode()
            if name in self.lacks:
                return [reply(m.RESOURCE_SET, b"", 0x01)]
            self.resources[name] = int.from_bytes(body[3 + n :], "little")
            return [reply(m.RESOURCE_SET)]
        if ctype == m.RESOURCE_GET:
            name = body[1:].decode()
            if name not in self.resources:
                return [reply(m.RESOURCE_GET, b"", 0x01)]
            return [reply(m.RESOURCE_GET, b"\x01\x04" + struct.pack("<i", self.resources[name]))]
        if ctype == m.REGISTERS_AVAILABLE:
            return [reply(m.REGISTERS_AVAILABLE, fm.names_body(fm.REG_IDS))]
        if ctype == m.BANKS_AVAILABLE:
            return [reply(m.BANKS_AVAILABLE, fm.banks_body(fm.BANKS))]
        if ctype == m.AUTOSTART:
            self.autostarted.append(body[4:].decode())
            self.run_flag = body[0]
            return [reply(m.AUTOSTART)]
        if ctype == m.KEYBOARD_FEED:
            text = body[1 : 1 + body[0]]
            self.typed.append((self.frame(), text))
            if self.on_key:
                self.on_key(self, text)
            return [reply(m.KEYBOARD_FEED)]
        if ctype == m.ADVANCE:
            (count,) = struct.unpack_from("<H", body, 1)
            self.clock += count * CPI
            self._apply()
            return [reply(m.ADVANCE), event(m.STOPPED, fm.pc_body(self.pc(self.frame())))]
        if ctype == m.CPU_HISTORY:
            (count,) = struct.unpack_from("<I", body, 1)
            pc, op = self.pc(self.frame()), self.op(self.frame())
            n = min(count, 3)
            items = [({0: 0, 1: 0, 2: 0, 3: pc, 4: 0xF0, 5: 0x20}, self.clock - (n - 1 - i) * CPI,
                      op) for i in range(n)]  # fmt: skip
            return [reply(m.CPU_HISTORY, fm.history_body(items))]
        if ctype == m.MEM_GET:
            _fx, start, end, space, _bank = struct.unpack("<BHHBH", body)
            self.spaces.append(space)
            if space == m.DRIVE8:
                f = self.frame()
                data = bytes([(0x04 if self.motor(f) else 0) | (0x08 if self.led(f) else 0)])
            else:
                self.reads.append((_bank, start, end))
                data = bytes(self.ram[start : end + 1])
            return [reply(m.MEM_GET, struct.pack("<H", len(data)) + data)]
        if ctype == m.DUMP:
            path = body[3 : 3 + body[2]].decode()
            Path(path).write_bytes(vsf.build(bytes(self.ram), {"pc": self.pc(self.frame())}))
            self.dumps.append(self.frame())
            return [reply(m.DUMP)]
        if ctype == m.DISPLAY_GET and self.bad_picture:  # (a length VICE might count otherwise)
            fields = struct.pack("<HHHHHHB", 64, 48, 8, 8, 48, 32, 8)
            body = struct.pack("<I", 13) + fields + struct.pack("<I", 9999) + bytes(64 * 48)
            return [reply(m.DISPLAY_GET, body)]
        if ctype == m.DISPLAY_GET:
            w, h = 64, 48
            pix = bytes((x // 8) & 15 for _y in range(h) for x in range(w))
            fields = struct.pack("<HHHHHHB", w, h, 8, 8, 48, 32, 8)
            return [reply(m.DISPLAY_GET, struct.pack("<I", 13) + fields
                          + struct.pack("<I", len(pix)) + pix)]  # fmt: skip
        return [reply(0, b"", 0x83)]


def boot(machine: Scripted, tmp: Path, **kw: Any) -> boot_run.Result:
    s = boot_run.Settings(**{"settle": 100, "every": 5, "confirm": 500, **kw})
    disk = tmp / "game.d64"
    disk.write_bytes(b"\x00" * 16)
    with FakeMonitor(handler=machine) as fake:
        return boot_run.run(fake.connect(), disk, tmp, s, cycles=FRAME)


def test_the_drive_resources_are_set_and_the_disk_autostarted(tmp_path: Path) -> None:
    mach = Scripted(lambda f: f < 50)
    got = boot(mach, tmp_path)
    assert mach.resources == dict(boot_run.RESOURCES)
    assert mach.resources["Drive8TrueEmulation"] == 1 and mach.resources["TrapDevice8"] == 0
    assert mach.resources["AutostartHandleTrueDriveEmulation"] == 0
    assert mach.autostarted == [str(tmp_path / "game.d64")]
    assert m.DRIVE8 in mach.spaces  # the drive's port is read in its own memory space
    assert got.kept and got.reason == "settled"


def test_a_missing_resource_refuses_the_run_by_name(tmp_path: Path) -> None:
    mach = Scripted(lambda f: False, lacks=("Drive8TrueEmulation",))
    with pytest.raises(boot_run.BootError, match="Drive8TrueEmulation"):
        boot(mach, tmp_path)
    assert mach.autostarted == []


def test_settled_after_the_motor_stops(tmp_path: Path) -> None:
    got = boot(Scripted(lambda f: f < 300), tmp_path)
    assert got.kept and got.settle_frame is not None
    assert 395 <= got.settle_frame <= 405  # the window starts after the last busy check (295)
    assert got.frames >= got.settle_frame + 500  # confirmed
    assert got.snapshot is not None and vsf.parse(got.snapshot).cpu["pc"] == 0xE5CD
    assert got.picture is not None and got.picture.startswith(b"\x89PNG")
    assert got.evidence["motor"] is False


def test_code_written_and_run_moves_the_settle(tmp_path: Path) -> None:
    # a page written at frame 400 and run from frame 420 on: no settle before 420 + 100
    def pc(f: int) -> int:
        return 0x4000 if 420 <= f < 425 else 0xE5CD

    mach = Scripted(lambda f: f < 380, writes={400: [0x4000]}, pc=pc)  # (alone: 475)
    got = boot(mach, tmp_path)
    assert got.kept and got.settle_frame is not None and got.settle_frame >= 520


def test_loading_resumes_drops_the_settle(tmp_path: Path) -> None:
    # settles at 900 (motor off from 800); the motor runs again from 1,100 to 1,200
    mach = Scripted(lambda f: f < 800 or 1100 <= f < 1200)
    got = boot(mach, tmp_path)
    assert got.dropped and 895 <= got.dropped[0] <= 905
    assert got.kept and got.settle_frame is not None and got.settle_frame >= 1295
    assert len(mach.dumps) == 2


def test_the_time_limit_ends_the_run_with_no_snapshot(tmp_path: Path) -> None:
    got = boot(Scripted(lambda f: True), tmp_path, max_frames=400)
    assert not got.kept and got.reason == "time_limit" and got.snapshot is None
    assert got.evidence["motor"] is True and got.evidence["frame"] >= 395


def test_the_boot_run_starts_vice_only_on_the_display(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the display tools the run refuses before any process starts."""
    monkeypatch.setattr("shutil.which", lambda name: None)
    disk = tmp_path / "game.d64"
    disk.write_bytes(b"\x00")
    with pytest.raises(display.DisplayError, match="Xvfb missing"):
        boot_run.boot(disk)
    assert "-warp" in capture.command_line("x64sc", 6502)


def test_a_picture_the_monitor_garbles_keeps_the_snapshot(tmp_path: Path) -> None:
    got = boot(Scripted(lambda f: f < 50, bad_picture=True), tmp_path)
    assert got.kept and got.snapshot is not None and got.picture is None
    assert "display get" in got.evidence["picture_error"]


# ---- boot-runs ------------------------------------------------------------------------------


def _basic_ram(name: str = "boot_basic_long", direct: bool = True) -> bytearray:
    """Memory after `LOAD"*",8,1` of a tests/data BASIC boot file: the program at TXTTAB,
    VARTAB at its end, BASIC in direct mode (`$3A` = `$FF`) or not, no key queued."""
    from programs import assemble  # noqa: PLC0415

    prg = assemble(name)
    ram = bytearray(0x10000)
    end = 0x0801 + len(prg) - 2
    ram[0x0801:end] = prg[2:]
    ram[0x2B:0x2F] = bytes([0x01, 0x08, end & 0xFF, end >> 8])
    ram[0x3A] = 0xFF if direct else 0x08
    return ram


def test_memory_is_read_through_the_ram_bank_never_the_cpus_view(tmp_path: Path) -> None:
    # VICE 3.10 disturbed a running LOAD when a read covered CIA 1 through the CPU's view
    mach = Scripted(lambda f: f < 50)
    assert boot(mach, tmp_path).kept
    assert mach.reads and {b for b, _s, _e in mach.reads} == {fm.BANKS["ram"]}


@needs_kickass
def test_the_autostart_loads_and_the_run_rule_types_run_once(tmp_path: Path) -> None:
    def started(mach: Scripted, text: bytes) -> None:  # RUN: the program's loop at $0813
        mach.pc = lambda f: 0x0813

    mach = Scripted(lambda f: f < 300, ram=bytes(_basic_ram()), on_key=started)
    got = boot(mach, tmp_path)
    assert mach.run_flag == 0  # VICE's autostart types the LOAD only
    assert [t for _f, t in mach.typed] == [b"RUN\r"]
    (run,) = got.runs
    assert 300 <= run["frame"] <= 305 and run["program"] == ["$0801", "$080D"]
    assert got.kept and got.settle_frame is not None and got.settle_frame >= run["frame"] + 100
    assert vsf.parse(got.snapshot or b"").cpu["pc"] == 0x0813


@needs_kickass
def test_a_program_at_ready_again_is_not_run_twice(tmp_path: Path) -> None:
    mach = Scripted(lambda f: f < 50, ram=bytes(_basic_ram()))  # RUN ends at READY. again
    got = boot(mach, tmp_path)
    assert len(mach.typed) == 1 and got.kept


@needs_kickass
def test_no_run_without_a_basic_program_or_out_of_direct_mode(tmp_path: Path) -> None:
    assert boot(mach := Scripted(lambda f: f < 50), tmp_path).kept and mach.typed == []
    ram = _basic_ram(direct=False)  # (an INPUT waits at the same KERNAL loop)
    assert boot(mach := Scripted(lambda f: f < 50, ram=bytes(ram)), tmp_path).kept
    assert mach.typed == []


@needs_kickass
def test_basic_program_follows_the_line_chain() -> None:
    ram = _basic_ram()
    assert boot_run.basic_program(bytes(ram)) == (0x0801, 0x080D)
    ram[0x0801:0x0803] = b"\x00\x09"  # a link past VARTAB: no program
    assert boot_run.basic_program(bytes(ram)) is None
    assert boot_run.basic_program(bytes(0x10000)) is None


def test_code_in_zero_page_never_settles(tmp_path: Path) -> None:
    # joegunngold's state at PC $0002: a depacker or a crash, not a program waiting
    got = boot(Scripted(lambda f: f < 50, pc=lambda f: 0x0002), tmp_path, max_frames=1000)
    assert not got.kept and got.reason == "time_limit"
    assert "zero page or the stack at $0002" in got.evidence["unsettled"][0]


def test_a_brk_run_never_settles(tmp_path: Path) -> None:
    got = boot(Scripted(lambda f: f < 50, pc=lambda f: 0x4000, op=lambda f: b"\x00"), tmp_path,
               max_frames=1000)  # fmt: skip
    assert not got.kept and "BRK run at $4000" in got.evidence["unsettled"][0]


def test_the_led_alone_is_no_disk_activity(tmp_path: Path) -> None:
    # Lode Runner's game leaves a channel open: the 1541's LED stays lit with the motor off
    got = boot(Scripted(lambda f: f < 300, led=lambda f: True), tmp_path)
    assert got.kept and got.evidence["led"] is True and got.evidence["motor"] is False


# ---- answers at the settles ---------------------------------------


def _answered(mach: Scripted, tmp: Path, answers: list[Any]) -> boot_run.Result:
    disk = tmp / "game.d64"
    disk.write_bytes(b"\x00" * 16)
    s = boot_run.Settings(settle=100, every=5, confirm=500)
    with FakeMonitor(handler=mach) as fake:
        return boot_run.run(fake.connect(), disk, tmp, s, cycles=FRAME, answers=answers)


def test_an_answer_is_played_at_its_settle_and_the_loaded_machine_is_the_last(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from rc64.trace import inputs  # noqa: PLC0415

    monkeypatch.setattr(boot_run, "SERIAL_MIN", 1)

    def loading(f: int) -> bool:
        return f < 200 or 900 <= f < 1000  # (the second file, after the answer)

    mach = Scripted(loading, op=lambda f: b"\xad\x00\xdd" if loading(f) else b"\xea",
                    writes={950: [0x4000]})  # fmt: skip
    wait = inputs.Script([inputs.Event(50, keys=())], "test")
    got = _answered(mach, tmp_path, [wait])
    assert got.kept and len(got.answered) == 1
    assert 795 <= got.answered[0] <= 810  # settled at 300, confirmed for 500 frames
    assert got.loaded is not None and got.loaded_frame is not None
    assert 1000 <= got.loaded_frame <= 1010 < (got.settle_frame or 0)
    assert vsf.parse(got.loaded).ram[0x4000] == 1


def test_without_answers_no_loaded_machine_is_saved(tmp_path: Path) -> None:
    got = boot(Scripted(lambda f: f < 50), tmp_path)
    assert got.kept and got.loaded is None and got.answered == []

"""`rc64 smoke` (behaviour-diff tasks 2.1 and 2.2): a snapshot workspace's restore build runs
its frames on the machine recorder and shows its screen; a pruned build whose main loop a
planted keep-set edit drops fails, naming the range and its class; the VICE path gives the
same report from the fake monitor, with a screenshot from its display command; a missing
emulator is reported with the `rc64 doctor` hint and nothing starts.

The workspace is `tests/data/programs/smoke_loop.asm` saved as a snapshot (I set, CIA 1's
interrupts off, so no interrupt needs a ROM): it prints SMOKE and spins at `$5000`.
"""

from __future__ import annotations

import atexit
import contextlib
import functools
import shutil
import struct
import tempfile
from collections.abc import Iterator
from pathlib import Path

import fake_monitor as fm
import pytest
from emulator_trap import no_emulator  # noqa: F401
from fake_monitor import Canned, FakeMonitor, reply

from conftest import needs_kickass
from programs import assemble
from rc64 import cli_smoke, pipeline
from rc64.cli import main
from rc64.load import roms, vsf
from rc64.render import png
from rc64.store.workspace import Workspace
from rc64.trace import builds
from rc64.trace.vice import capture
from rc64.trace.vice import monitor as m

pytestmark = needs_kickass
MAIN = 0x5000  # the main loop: `inc $d020 / jmp main`, six bytes


@functools.cache
def _made() -> Path:
    prg = assemble("smoke_loop")
    ram = bytearray(0x10000)
    ram[0x0400:0x07E8] = b"\x20" * 1000  # (a cleared screen)
    load = prg[0] | prg[1] << 8
    ram[load : load + len(prg) - 2] = prg[2:]
    tmp = Path(tempfile.mkdtemp(prefix="rc64-smoke-"))
    atexit.register(shutil.rmtree, tmp, True)
    snap = tmp / "smoke_loop.vsf"
    vic = bytearray(64)
    vic[0x18] = 0x15  # (the screen at $0400)
    cpu = {"pc": 0x4000, "sp": 0xF6, "p": 0x24}
    snap.write_bytes(vsf.build(bytes(ram), cpu, vic=bytes(vic), cia1=bytes(24)))
    ws = Workspace(tmp / "ws")
    ws.init(snap, "vsf", None, [])
    saved = roms.search_dirs
    roms.search_dirs = list
    try:
        pipeline.analyze(ws)
    finally:
        roms.search_dirs = saved
    pipeline.build(ws)
    assert pipeline.verify_workspace(ws).result.status.name == "PASS"
    pipeline.build_target(ws, "restore")
    return tmp


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Workspace:
    monkeypatch.setattr(roms, "search_dirs", list)
    shutil.copytree(_made(), tmp_path / "w")
    return Workspace(tmp_path / "w" / "ws")


def plant_dropped_main(ws: Workspace) -> None:
    """The planted keep-set edit: the main loop's extent becomes `stale`, which no build
    keeps, and the pruned build is made from it."""
    recs, meta = ws.read_facts()
    (ext,) = [r for r in recs if r.type == "extent" and r.data["start"] == f"${MAIN:04X}"]
    ext.data["class"] = "stale"
    ws.write_facts(recs, meta)
    pipeline.build_target(ws, "pruned")


def smoke(ws: Workspace, *args: str) -> int:
    return main(["smoke", str(ws.root), *args])


# ---- the machine recorder -----------------------------------------------------------------------


def test_the_restore_build_runs_and_shows_its_screen(
    ws: Workspace, capsys: pytest.CaptureFixture[str]
) -> None:
    assert smoke(ws, "--backend", "machine", "--frames", "300") == 0
    out = capsys.readouterr().out
    assert "smoke restore (restore.prg) on the machine recorder: 300 of 300 frames" in out
    (pc,) = [line for line in out.splitlines() if line.startswith("final PC ")]
    assert int(pc[10:14], 16) in range(MAIN, MAIN + 6)
    assert pc.endswith(f"program (${MAIN:04X}-${MAIN + 5:04X})")
    assert "screen at $0400:\n  |SMOKE\n" in out
    assert "ok: ran 300 frames" in out and "FAIL" not in out
    dump = ws.build_dir / "smoke-restore.txt"
    assert dump.read_text().splitlines()[0] == "SMOKE" and len(dump.read_text().splitlines()) == 25


def test_a_pruned_build_without_its_main_loop_fails_naming_the_range(
    ws: Workspace, capsys: pytest.CaptureFixture[str]
) -> None:
    plant_dropped_main(ws)
    assert smoke(ws, "--backend", "machine", "--target", "pruned", "--frames", "300") == 1
    out = capsys.readouterr().out
    left = f"stale, in ${MAIN:04X}-${MAIN + 5:04X}, which the build left out"
    assert f"final PC ${MAIN:04X}: {left}" in out
    assert f"FAIL: the final PC ${MAIN:04X} is in bytes the build left out ({left})" in out
    assert f"FAIL: the CPU jammed at ${MAIN:04X}" in out  # (the bytes left out are not code)
    assert "ok:" not in out


def test_a_build_not_made_is_named(ws: Workspace, capsys: pytest.CaptureFixture[str]) -> None:
    assert smoke(ws, "--backend", "machine", "--target", "pruned") == 2
    assert "no build/pruned.prg: run `rc64 build --target pruned`" in capsys.readouterr().err


def test_the_ranges_left_out_follow_the_target() -> None:
    ext = [(0, 0x100, "state"), (0x100, 0x200, "fill"), (0x200, 0x300, "stale")]
    ext += [(0x300, 0x400, "rom_copy"), (0x400, 0x500, "unexplained")]
    assert builds.dropped(ext, "restore", "vsf") == [(0x200, 0x300, "stale")]
    assert builds.dropped(ext, "pruned", "vsf") == [(0x200, 0x300, "stale"), ext[3]]
    assert builds.dropped(ext, "pruned", "crt") == [ext[1], ext[2], ext[3]]


def test_the_screen_follows_the_vic_bank_and_d018() -> None:
    assert cli_smoke.screen_base(0x15, 0x97, 0x3F) == 0x0400  # (the power-on values)
    assert cli_smoke.screen_base(0x25, 0x94, 0x3F) == 0xC800  # bank 3, slot 2
    assert cli_smoke.screen_base(0x15, 0x00, 0x00) == 0x0400  # (an input port floats high)
    row = bytes([0x13, 0x01, 0x20, 0x81, 0x66, 0x41, 0x31]) + b"\x20" * 33
    text = cli_smoke.screen_text(row + bytes(960), False)
    assert text[0] == f"SA A{cli_smoke.GRAPHIC * 2}1" and text[1] == "@" * 40
    assert cli_smoke.screen_text(row + bytes(960), True)[0] == f"sa a{cli_smoke.GRAPHIC}A1"


# ---- the VICE recorder, against the fake monitor ------------------------------------------------

BANKS = {"cpu": 0, "ram": 1, "rom": 2, "io": 3}
SIZE = (16, 8)


class Screen(Canned):
    """The canned emulator, with the banks and the display command the smoke run asks for."""

    def __call__(self, ctype: int, body: bytes) -> list[fm.Reply]:
        if ctype == m.BANKS_AVAILABLE:
            items = b"".join(
                bytes([3 + len(n)]) + struct.pack("<H", i) + bytes([len(n)]) + n.encode()
                for n, i in BANKS.items()
            )
            return [reply(m.BANKS_AVAILABLE, struct.pack("<H", len(BANKS)) + items)]
        if ctype == m.DISPLAY_GET:
            w, h = SIZE
            pixels = bytes(self.memory[0xD020] & 0x0F if y < 2 else 6 for y in range(h))
            buf = b"".join(bytes([p]) * w for p in pixels)
            fields = struct.pack("<HHHHHHB", w, h, 2, 2, w - 4, h - 4, 8)  # FL: 13, as VICE 3.10
            body = struct.pack("<I", len(fields)) + fields + struct.pack("<I", len(buf)) + buf
            return [reply(m.DISPLAY_GET, body)]
        return super().__call__(ctype, body)


def _vice(ws: Workspace, target: str, frames: int) -> tuple[cli_smoke.Outcome, builds.Build]:
    build = builds.find(ws, target)
    can = Screen(build.data, {}, frames)
    with FakeMonitor(handler=can) as fake:
        shot = ws.build_dir / f"smoke-{target}.png"
        return cli_smoke.vice_smoke(fake.connect(), build, frames, shot, fm.CYCLES), build


def test_vice_gives_the_same_report_and_a_screenshot(ws: Workspace) -> None:
    out, build = _vice(ws, "restore", 60)
    assert out.reason == "frames" and out.ran == 60
    assert MAIN <= out.pc < MAIN + 6
    assert out.lines[0] == "SMOKE" and out.screen == 0x0400
    assert out.shot is not None
    w, h, rows = png.read(out.shot.read_bytes())
    assert (w, h) == SIZE and rows[7] == bytearray([6]) * 16
    lines, code = cli_smoke.report(build, out, "vice", 60, Path("build/smoke-restore.txt"))
    assert code == 0
    assert f"screenshot: {out.shot}" in lines
    machine = cli_smoke.run_machine(build, 60, {})
    assert (machine.reason, machine.lines) == (out.reason, out.lines)


def test_vice_names_the_jam_in_bytes_left_out(ws: Workspace) -> None:
    plant_dropped_main(ws)
    out, build = _vice(ws, "pruned", 60)
    assert out.reason == "jam" and out.pc == MAIN
    lines, code = cli_smoke.report(build, out, "vice", 60, Path("x.txt"))
    assert code == 1
    assert any(f"in ${MAIN:04X}-${MAIN + 5:04X}, which the build left out" in x for x in lines)


def test_the_vice_command_runs_through_the_capture(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The CLI path with the emulator's start replaced by the fake monitor: no process."""
    build = builds.find(ws, "restore")
    can = Screen(build.data, {}, 30)
    fake = FakeMonitor(handler=can)

    started: list[tuple[str, str]] = []

    @contextlib.contextmanager
    def session(argv: list[str], port: int) -> Iterator[m.Monitor]:
        assert argv[0] == "/opt/vice/x64sc" and "-warp" in argv
        yield fake.connect()

    def start(mon: m.Monitor, fmt: str, path: Path, data: bytes) -> None:
        started.append((fmt, path.name))  # (the canned run starts at SYS)

    monkeypatch.setattr(capture, "find", lambda: "/opt/vice/x64sc")
    monkeypatch.setattr(capture, "Session", session)
    monkeypatch.setattr(capture, "start", start)
    real = cli_smoke.vice_smoke
    monkeypatch.setattr(
        cli_smoke, "vice_smoke", lambda mon, b, n, shot: real(mon, b, n, shot, fm.CYCLES)
    )
    try:
        assert smoke(ws, "--frames", "30") == 0  # (vice is the default)
    finally:
        fake.close()
    out = capsys.readouterr().out
    assert started == [("prg", "restore.prg")]  # a snapshot's build is autostarted, not undumped
    assert "on the vice recorder: 30 of 30 frames" in out
    assert f"screenshot: {ws.build_dir / 'smoke-restore.png'}" in out
    assert (ws.build_dir / "smoke-restore.png").read_bytes().startswith(png.SIGNATURE)


def test_a_missing_emulator_is_named_and_nothing_runs(
    ws: Workspace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    no_emulator: list[str],  # noqa: F811
) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert smoke(ws, "--backend", "vice") == 2
    assert "x64sc (VICE) not found on PATH (run `rc64 doctor`)" in capsys.readouterr().err
    assert no_emulator == []
    assert not (ws.build_dir / "smoke-restore.png").exists()
    assert not (ws.build_dir / "smoke-restore.txt").exists()

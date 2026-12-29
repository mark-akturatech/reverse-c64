"""`rc64 smoke`: run a workspace's runnable build for some frames and say whether it still runs.

The build is the one `rc64 build --target restore|pruned` wrote (`rc64.trace.builds`: a
snapshot's restore or pruned PRG, a cartridge's pruned `.crt`; a PRG input's build is the
input). It runs from its first instruction, launcher included, for N frames with no input,
and the report gives: whether the CPU jammed, the final PC and the class of the byte it points
at (its extent record, or the ROM or I/O banked in there), and the screen. The run fails (exit
1) when the CPU jammed or the final PC is in bytes the build left out (the range and its class
are named), or the machine stopped on a jump into bytes nothing loaded. It is a check, not
proof of behaviour: `rc64 verify --run` compares the run with the original's.

Two recorders. `--backend machine` is rc64's own timed machine (`rc64.trace.timed`): no
emulator, the screen is a text dump of screen RAM. `--backend vice` (the default, for a person)
starts `x64sc` through the VICE recorder (`rc64.trace.vice.capture`) and saves the emulator's
screen as a PNG through the monitor's display command; only this command, run by a user,
starts it. A missing emulator is reported with the `rc64 doctor` hint and nothing runs.

Exit codes: 0 the build ran its frames, 1 it failed as above, 2 nothing could be run (no
build, no emulator, or the machine reached a ROM whose image is not installed).
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from rc64.store.workspace import Workspace

if TYPE_CHECKING:
    from rc64.trace.builds import Build
    from rc64.trace.vice.monitor import Monitor

FRAMES = 300
GRAPHIC = "▒"  # a screen code with no text character (a graphics character)
EXIT_FAIL, EXIT_ERROR = 1, 2


@dataclass
class Outcome:
    reason: str  # frames, jam, unloaded, rom_missing
    pc: int
    ran: int
    steps: int
    port: int  # the CPU port's lines ($01 as the PLA sees it)
    screen: int  # the screen's address
    lines: list[str] = field(default_factory=list)
    detail: str = ""
    shot: Path | None = None  # the emulator's screenshot


# ---- the screen ---------------------------------------------------------------------------------


def screen_base(d018: int, dd00: int, dd02: int) -> int:
    """The screen's address: the VIC bank from CIA 2's port A (the pins, inverted) and the
    screen's 1 KB slot from the top four bits of `$D018`."""
    pins = (dd00 | ~dd02) & 0xFF
    return (3 - (pins & 3)) * 0x4000 + (d018 >> 4) * 0x400


def glyph(code: int, lower: bool) -> str:
    """The character ROM's glyph for a screen code as text: letters, digits and punctuation as
    themselves, reverse video as normal, a graphics character as a shade. The upper case set
    has `@`, A to Z and `[£]↑←` at `$00-$1F`; the lower case set has lower case letters there
    and the capitals at `$41-$5A`; `$20-$3F` is ASCII in both."""
    c = code & 0x7F
    if c < 0x20:
        ch = "@abcdefghijklmnopqrstuvwxyz[\u00a3]\u2191\u2190"[c]
        return ch if lower else ch.upper()
    if c < 0x40:
        return chr(c)
    if lower and 0x41 <= c <= 0x5A:
        return chr(c)
    return GRAPHIC


def screen_text(screen: bytes, lower: bool) -> list[str]:
    """40 by 25 screen codes as text, each row without its trailing spaces."""
    return [
        "".join(glyph(c, lower) for c in screen[r * 40 : r * 40 + 40]).rstrip() for r in range(25)
    ]


# ---- the class of the final PC ------------------------------------------------------------------


def place(build: Build, pc: int, port: int) -> tuple[str, bool]:
    """(what the byte at `pc` is, whether the build left it out)."""
    from rc64.analyze.state.banking import layer  # noqa: PLC0415
    from rc64.trace.timed import ROM_AREAS  # noqa: PLC0415

    lay = layer(port, pc)
    if lay in ROM_AREAS:
        return f"the {ROM_AREAS[lay]} ROM", False
    if lay == "io":
        return "I/O", False
    gone = build.dropped_at(pc)
    if gone is not None:
        s, e, cls = gone
        return f"{cls}, in ${s:04X}-${e - 1:04X}, which the build left out", True
    ext = build.extent_at(pc)
    if ext is not None:
        return f"{ext[2]} (${ext[0]:04X}-${ext[1] - 1:04X})", False
    return ("the program (a PRG input)" if build.target == "prg" else "no extent record"), False


# ---- the machine recorder -----------------------------------------------------------------------


def run_machine(build: Build, frames: int, rom: dict[str, bytes]) -> Outcome:
    from rc64.trace import builds  # noqa: PLC0415

    m = builds.machine(build, rom)
    reason, _at, detail = m.run_frames(frames)
    io = m.io
    base = screen_base(io[0x18], io[0xD00], io[0xD02])
    lines = screen_text(bytes(m.ram[base : base + 1000]), bool(io[0x18] & 2))
    return Outcome(reason, m.pc, min(m.frame, frames), m.steps, m.port, base, lines, detail)


# ---- the VICE recorder --------------------------------------------------------------------------


def vice_smoke(
    mon: Monitor, build: Build, frames: int, shot: Path, cycles: int | None = None
) -> Outcome:
    """Run the build the emulator behind `mon` is stopped at the start of, through the VICE
    recorder's capture, then read the PC, the screen and the display. Writes `shot`."""
    from rc64.render import png  # noqa: PLC0415
    from rc64.trace.vice import capture  # noqa: PLC0415
    from rc64.trace.vice.monitor import MonitorError  # noqa: PLC0415

    tr = capture.record(
        mon, build.data, frames, None, build.path.name, cycles=cycles or capture.CYCLES
    )
    try:
        pc_id = mon.registers_available()["PC"]
        pc = mon.registers()[pc_id]
        try:
            banks = mon.banks_available()
        except MonitorError:
            banks = {}  # (the CPU's view for everything)
        ram, io_bank = banks.get("ram", 0), banks.get("io", 0)
        zp = mon.memory_get(0x0000, 0x0001)
        port = (zp[1] & zp[0] | ~zp[0]) & 0xFF
        d018 = mon.memory_get(0xD018, 0xD018, io_bank)[0]
        dd = mon.memory_get(0xDD00, 0xDD02, io_bank)
        base = screen_base(d018, dd[0], dd[2])
        lines = screen_text(mon.memory_get(base, base + 999, ram), bool(d018 & 2))
        disp = mon.display()
    except (MonitorError, KeyError) as exc:
        raise capture.CaptureError(f"the binary monitor, after the run: {exc}") from exc
    rows = [
        bytearray(v & 0x0F for v in disp.pixels[y * disp.width : (y + 1) * disp.width])
        for y in range(disp.height)
    ]
    shot.write_bytes(png.encode(rows))
    stop = tr.stop
    detail = str(stop.get("detail", ""))
    return Outcome(stop["reason"], pc, tr.ran, tr.steps, port, base, lines, detail, shot)


def run_vice(build: Build, frames: int, shot: Path) -> Outcome:
    """Start the emulator on the build and smoke it. Real use only (a user's command)."""
    from rc64.analyze.state import banking  # noqa: PLC0415
    from rc64.load import crt  # noqa: PLC0415
    from rc64.trace.vice import capture  # noqa: PLC0415
    from rc64.trace.vice.monitor import MonitorError  # noqa: PLC0415

    exe = capture.find()
    if build.fmt == "crt":
        cart, _chips = crt.parse_crt(build.data)
        banking.set_lines(int(cart["game"]), int(cart["exrom"]))
    else:
        banking.set_lines(1, 1)
    port = capture.free_port()
    path = build.path.resolve()
    argv = capture.command_line(exe, port, path if build.fmt == "crt" else None)
    try:
        with capture.Session(argv, port) as mon:
            capture.start(mon, build.fmt, path, build.data)
            return vice_smoke(mon, build, frames, shot)
    except MonitorError as exc:
        raise capture.CaptureError(f"the binary monitor: {exc}") from exc


# ---- the report ---------------------------------------------------------------------------------


def report(
    build: Build, out: Outcome, backend: str, frames: int, dump: Path
) -> tuple[list[str], int]:
    """The report's lines and the exit code."""
    lines = [
        f"smoke {build.target} ({build.path.name}) on the {backend} recorder: "
        f"{out.ran} of {frames} frames, {out.steps:,} steps"
    ]
    if build.note:
        lines.append(f"  note: {build.note}")
    what, left_out = place(build, out.pc, out.port)
    lines.append(f"final PC ${out.pc:04X}: {what}")
    lines.append(f"screen at ${out.screen:04X}:")
    shown = list(out.lines)
    while shown and not shown[-1]:
        shown.pop()
    lines += [f"  |{row}" for row in shown] or ["  (blank)"]
    if out.shot is not None:
        lines.append(f"screenshot: {out.shot}")
    lines.append(f"screen dump: {dump}")
    code = 0
    if out.reason == "jam":
        lines.append(f"FAIL: the CPU jammed at ${out.pc:04X} ({out.detail or 'a JAM opcode'})")
        code = EXIT_FAIL
    elif out.reason == "unloaded":
        lines.append(f"FAIL: the build {out.detail}")
        code = EXIT_FAIL
    elif out.reason == "rom_missing":
        lines.append(
            f"stopped at frame {out.ran}: {out.detail}; nothing to conclude (install the ROM "
            "images, see `rc64 doctor`, or use --backend vice)"
        )
        code = EXIT_ERROR
    if left_out:
        lines.append(f"FAIL: the final PC ${out.pc:04X} is in bytes the build left out ({what})")
        code = EXIT_FAIL
    if code == 0:
        lines.append(f"ok: ran {out.ran} frames; this is a check, not proof of behaviour")
    return lines, code


def cmd_smoke(args: argparse.Namespace) -> int:
    from rc64.trace import builds  # noqa: PLC0415
    from rc64.trace.recorder import RecordError  # noqa: PLC0415
    from rc64.trace.vice import capture  # noqa: PLC0415

    ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
    if args.frames < 1:
        print("rc64 smoke: a run is at least one frame", file=sys.stderr)
        return EXIT_ERROR
    try:
        build = builds.find(ws, args.target)
    except builds.BuildError as exc:
        print(f"rc64 smoke: {exc}", file=sys.stderr)
        return EXIT_ERROR
    ws.build_dir.mkdir(exist_ok=True)
    dump = ws.build_dir / f"smoke-{build.target}.txt"
    try:
        if args.backend == "vice":
            out = run_vice(build, args.frames, ws.build_dir / f"smoke-{build.target}.png")
        else:
            from rc64.load import roms  # noqa: PLC0415

            out = run_machine(build, args.frames, roms.locate().images)
    except capture.CaptureError as exc:
        print(f"rc64 smoke: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except RecordError as exc:
        print(f"rc64 smoke: {exc}", file=sys.stderr)
        return EXIT_ERROR
    dump.write_text("\n".join(out.lines) + "\n")
    lines, code = report(build, out, args.backend, args.frames, dump.relative_to(ws.root))
    print("\n".join(lines))
    return code


def add(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    p = sub.add_parser(
        "smoke",
        help="run the runnable build for N frames: did it jam, where is the PC, the screen",
        description="Run build/restore.prg, build/pruned.prg or a pruned cartridge for N frames "
        "and report a jam, the final PC with the class of its byte, and the screen. Exit 1 when "
        "the CPU jammed or the PC is in bytes the build left out, 2 when nothing could run. A "
        "check, not proof: `rc64 verify --run` compares the run with the original's.",
    )
    p.add_argument("workspace", nargs="?", help="the workspace (default: the current one)")
    p.add_argument(
        "--target",
        choices=["restore", "pruned"],
        help="the build to run (default: restore for a snapshot, pruned for a cartridge)",
    )
    p.add_argument("--frames", type=int, default=FRAMES, help=f"frames to run (default {FRAMES})")
    p.add_argument(
        "--backend",
        choices=["vice", "machine"],
        default="vice",
        help="vice (x64sc through its binary monitor; a screenshot; the default) or machine "
        "(rc64's own timed machine, no emulator; a text dump of the screen)",
    )
    p.set_defaults(func=cmd_smoke)

"""The proof that a release's PRG runs: VICE on the hidden display, started as a
person would start it (`x64sc FILE`, default settings), beside the original the workspace was made
from.

Both runs go to the program's first instruction and are then sampled every `STEP` instructions
(about five frames). The original's *first screen* is its first settled picture (the same twice,
more than one colour) that is not the picture of the moment it was started, or that one when nothing
changes. The proof passes when the release's PRG shows it: `SAME` of the picture and `DRAWN` of its
outlines, and nearer to it than the picture it was started on. A program that writes on BASIC's own
screen stands below what was typed to start it, which is not the same for both: there the lines it
added are compared.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rc64.probe import picture as screen
from rc64.publish import runnable
from rc64.publish.runnable import Plan
from rc64.trace.vice import capture
from rc64.trace.vice.monitor import JAM, STOPPED, Monitor, MonitorError, MonitorTimeout

STEP = 30_000  # instructions between two pictures, about five frames
SAMPLES = 300  # pictures looked at before a run is given up (some 30 seconds of the program's time)
SAME = 0.97
DRAWN = 0.8  # of the outlines: a plain screen is 97% like any screen with a few words on it
STILL = 0.998  # two pictures of a settled screen
MOVED = 0.0005  # a smaller part of the picture changed: the same screen
WARM = 60  # pictures until a program that was taken from memory has set itself up
LATER = 20  # pictures of such a program the release may show one of
MORE = 5  # samples after the first screen was seen: the one nearest to it is kept
KINDS = 4  # different lines a picture has when something is drawn on it
BOOT = 240.0  # seconds of the wall clock for the machine to start and load

Pixels = tuple[int, int, bytes]
Lines = tuple[str, ...]  # what a text screen in the ROM's characters says (empty: no such screen)


class ProveError(RuntimeError):
    """The proof could not be made (no emulator, or the run broke off)."""


@dataclass
class Proof:
    ok: bool
    why: str
    first: Pixels | None = None  # the original's first screen
    seen: Pixels | None = None  # the release's picture nearest to it
    same: float = 0.0
    reached: bool = False


def alike(a: Pixels, b: Pixels) -> float:
    if a[:2] != b[:2] or not a[2]:
        return 0.0
    if a[2] == b[2]:
        return 1.0
    return sum(x == y for x, y in zip(a[2], b[2], strict=True)) / len(a[2])


def edges(p: Pixels) -> set[int]:
    """The pixels that differ from the one left of them or above: what is drawn, whatever its
    colors, and nothing of a plain screen."""
    w, _h, px = p
    return {i for i in range(w, len(px)) if px[i] != px[i - w] or i % w and px[i] != px[i - 1]}


def drawn(a: Pixels, b: Pixels) -> float:
    """How much of what is drawn in either is drawn in both."""
    ea, eb = edges(a), edges(b)
    return len(ea & eb) / len(ea | eb) if ea or eb else 1.0


def shows(p: Pixels) -> bool:
    """Something is drawn: a plain screen has two kinds of line, with and without the window."""
    w, h, px = p
    return len({px[y * w : (y + 1) * w] for y in range(h)}) >= KINDS


def picture(mon: Monitor) -> Pixels:
    """What a screen shows of the picture: without the blanking around it."""
    d = mon.display()
    x0, y0, _w, _h = d.inner
    left, top = max(0, x0 - screen.LEFT), max(0, y0 - screen.TOP)
    w, h = min(d.width - left, screen.WIDTH), min(d.height - top, screen.HEIGHT)
    px = b"".join(bytes(d.pixels[y * d.width + left :][:w]) for y in range(top, top + h))
    return w, h, bytes(v & 0x0F for v in px)


def text(mon: Monitor) -> Lines:
    """The lines of BASIC's own screen, when that is what is shown."""
    from rc64.cli_smoke import screen_text  # noqa: PLC0415

    io = mon.banks_available().get("io", 0)
    d011, d018 = (mon.memory_get(a, a, io)[0] for a in (0xD011, 0xD018))
    bank = mon.memory_get(0xDD00, 0xDD00, io)[0] & 3
    if d011 & 0x60 or d018 & 0xF0 != 0x10 or d018 & 0x0C != 0x04 or bank != 3:
        return ()
    return tuple(screen_text(mon.memory_get(0x0400, 0x07E7), bool(d018 & 2)))


def added(now: Lines, start: Lines) -> list[str]:
    old = Counter(start)
    out = []
    for ln in now:
        if old[ln]:
            old[ln] -= 1
        elif ln.strip():
            out.append(ln.strip())
    return out


def png(p: Pixels) -> bytes:
    from rc64.render import png as enc  # noqa: PLC0415

    w, h, px = p
    return enc.encode([bytearray(px[y * w : (y + 1) * w]) for y in range(h)])


def step(mon: Monitor) -> bool:
    """Run on to the next sample; False when the CPU has jammed."""
    mon.advance(STEP)
    ev = mon.wait_event((STOPPED, JAM), 60.0)
    jam = ev.type == JAM or any(e.type == JAM for e in mon.events)
    mon.events.clear()
    return not jam


def reach(mon: Monitor, entry: int, code: bytes, limit: float = BOOT) -> bool:
    """Let the machine run until the program's first instruction, told by its bytes: a ROM may run
    at the same address before it."""
    number = mon.checkpoint_exec(entry, temporary=False)
    pc = mon.registers_available()["PC"]
    deadline = time.monotonic() + limit
    try:
        while True:
            if (mon.halted and mon.registers()[pc] == entry
                    and mon.memory_get(entry, entry + len(code) - 1) == code):  # fmt: skip
                return True
            mon.exit()
            left = deadline - time.monotonic()
            if left <= 0:
                return False
            try:
                ev = mon.wait_event((STOPPED, JAM), left)
            except MonitorTimeout:
                return False
            if ev.type == JAM:
                return False
    finally:
        if mon.halted:
            mon.checkpoint_delete(number)


def later(mon: Monitor, first: Pixels, n: int = LATER) -> list[Pixels]:
    """`first` and what the original shows in the next samples: a picture that moves is not hit
    at the very moment."""
    out = [first]
    for _ in range(n):
        if not step(mon):
            break
        out.append(picture(mon))
    return out


def first_screen(mon: Monitor, samples: int = SAMPLES, resumed: bool = False,
                 ) -> tuple[Pixels | None, list[str]]:  # fmt: skip
    """The first settled picture after the one the program was started on (see the module), and the
    lines the program added when it is still BASIC's screen. `resumed`: a snapshot, which first
    shows what was in memory before the program and then its set-up at work; what it shows after
    `WARM` pictures is the program's."""
    start = last = picture(mon)
    typed = text(mon)
    shown: Pixels | None = None
    for n in range(samples):
        if not step(mon):
            return shown if resumed else None, []
        now = picture(mon)
        if resumed:
            shown = now if shows(now) else shown
            if shown is not None and n >= WARM:
                return shown, []
        elif shows(now) and 1 - alike(now, start) > MOVED:
            if alike(now, last) >= STILL:
                return now, added(text(mon), typed) if typed else []
            shown = shown or now
        last = now
    return shown or last, []


def watch(mon: Monitor, first: Pixels, lines: list[str], samples: int = SAMPLES,
          moving: list[Pixels] | None = None) -> Proof:  # fmt: skip
    """Sample the release's PRG until it shows `first` (or has added `lines` to BASIC's screen)."""
    start = picture(mon)
    typed = text(mon) if lines else ()
    floor = alike(start, first)
    best, seen = 0.0, start
    left = samples
    ok = False
    while left > 0:
        left -= 1
        if not step(mon):
            if ok:
                break
            return Proof(False, "the CPU jammed", first, seen, best, True)
        now = picture(mon)
        if moving:
            first = max(moving, key=lambda p: alike(now, p))
        got = alike(now, first)
        if got > best:
            best, seen = got, now
        if got >= SAME and (got > floor or floor == 1.0) and drawn(now, first) >= DRAWN:
            left = left if ok else min(left, MORE)
            ok = True
            if got == 1.0:
                break
        if lines and typed and added(text(mon), typed) == lines:
            return Proof(True, "", first, now, got, True)
    if ok:
        return Proof(True, "", first, seen, best, True)
    return Proof(False, f"the first screen of the original never appears (at best {best:.0%} of "
                 "the picture is the same)", first, seen, best, True)  # fmt: skip


def command(exe: str, port: int, file: Path) -> list[str]:
    """`x64sc FILE` with the settings VICE ships with; warp and no sound output change nothing the
    program sees."""
    return [exe, "-default", "-binarymonitor", "-binarymonitoraddress", f"ip4://127.0.0.1:{port}",
            "-warp", "+sound", "-jamaction", "2", str(file)]  # fmt: skip


def start_original(mon: Monitor, fmt: str, path: Path, data: bytes, plan: Plan) -> None:
    """The workspace's input at its first instruction. A program without a BASIC line is loaded and
    started with SYS, as a person would."""
    if fmt == "prg":  # (the clean program may lie elsewhere)
        plan = runnable.plan(fmt, data)
    if fmt == "prg" and (plan.load != 0x0801 or plan.kind == "packed" and not _line(data)):
        mon.autostart(str(path), run=False)
        capture._until_loaded(mon, plan.load, data[2:])  # noqa: SLF001
        mon.keyboard_feed(f"SYS{plan.entry}\r".encode())
        off = plan.entry - plan.load
        if not reach(mon, plan.entry, data[2 + off : 2 + off + 3]):
            raise ProveError(f"SYS {plan.entry} does not start the original")
        return
    capture.start(mon, fmt, path, data)


def _line(data: bytes) -> bool:
    from rc64.trace import unpack  # noqa: PLC0415

    try:
        unpack.sys_address(data)
    except unpack.UnpackError:
        return False
    return True


def prove(original: Path, fmt: str, plan: Plan, file: Path, code: bytes,
          session: Callable[..., Any] = capture.Session) -> Proof:  # fmt: skip
    """Run the original, then `file`. `code`: the bytes at the program's first instruction."""
    try:
        exe = capture.find()
        data = original.read_bytes()
        port = capture.free_port()
        cart = original.resolve() if fmt == "crt" else None
        # (a file that reaches the chips' addresses is put straight into memory: nothing else can)
        argv = [*capture.command_line(exe, port, cart), "-autostartprgmode", "1"]
        with session(argv, port) as mon:
            start_original(mon, fmt, original.resolve(), data, plan)
            first, lines = first_screen(mon, resumed=fmt == "vsf")
            moving = later(mon, first) if first is not None and fmt == "vsf" else None
        if first is None:
            raise ProveError("the original stops before it shows anything")
        port = capture.free_port()
        with session(command(exe, port, file.resolve()), port) as mon:
            if fmt not in ("crt", "cartrom") and not reach(mon, plan.entry, code):
                return Proof(False, "the program's first instruction is never reached", first)
            got = watch(mon, first, lines, moving=moving)
            if got.ok and not shows(first):
                got.why = (
                    "the original draws nothing in the time it was watched: only its plain "
                    "screen was compared"
                )
            return got
    except (capture.CaptureError, MonitorError, OSError) as exc:
        raise ProveError(str(exc)) from exc

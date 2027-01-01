"""The state a program needs when it starts from the memory of a running machine:
the cells below the program, the registers, the chips and the color RAM, each only when
the program uses the value before it writes one. `needed` finds it from the runs; `opened` runs the
program file that sets it up to the program's first instruction, for the proof."""

from __future__ import annotations

from array import array
from collections.abc import Callable
from typing import Any

from rc64.analyze.util import hx
from rc64.clean.candidates import LOW
from rc64.clean.runs import VIDEO, Scripts, Use
from rc64.load import vsf
from rc64.relocate import step
from rc64.trace import recorder

LONG = 10  # hundreds of frames in which a program draws its own screen
SOON = 5  # frames: what the program writes by then nobody sees before
MOVING = {0xD012, 0xD019, 0xD01E, 0xD01F}  # registers that hold what happens, no setting
VIC, SID, CIA1, CIA2 = (range(0xD000, 0xD02F), range(0xD400, 0xD419), range(0xDC00, 0xDC10),
                        range(0xDD00, 0xDD10))  # fmt: skip
COLORS = range(0xD800, 0xDC00)
CLOCKS = {0x8, 0x9, 0xA, 0xB, 0xD}  # a CIA's time of day and interrupts
SHIFT = 0xC  # its shift register: a program may keep a value there
LINE = b"\x0b\x08\x0a\x00\x9e2061\x00\x00\x00\x60"  # a BASIC line that starts nothing


def ready(rom: dict[str, bytes]) -> recorder.Recorder:
    """The machine as LOAD and RUN leave it."""
    return recorder.start(recorder.Recorder, b"\x01\x08" + LINE, "prg", rom, None)


def needed(
    data: bytes, rom: dict[str, bytes], use: Use, scripts: Scripts, live: set[int],
    loaded: Callable[[int], bool],
) -> dict[str, Any]:  # fmt: skip
    """`cells`: address -> value, of memory below the program (code there, `live`, is no cell) or
    that is not in its source;
    `chips`, `colors`: the same for registers; `regs`: the processor's; `irq_mask`: what CIA 1 may
    interrupt for."""
    snap = vsf.parse(data)
    m = recorder.start(recorder.Recorder, data, "vsf", rom, None)
    r = ready(rom)
    cells = {
        a: snap.ram[a]
        for a in sorted(use.used)
        if a >= 2 and (a < LOW or not loaded(a)) and a not in live
    }
    passing = {a for a in cells if a >= LOW and use.by.get(a) == VIDEO}
    for a in drawn_over(data, rom, scripts, passing) if passing else ():
        del cells[a]  # (an earlier stage's screen, seen until the program draws its own)
    for a, v in ((0, snap.port_dir), (1, snap.port_data)):
        if v != r.ram[a]:
            cells[a] = v

    def early(a: int) -> bool:
        how, when = use.io.get(a, ("never", 1 << 30))
        return how == "write" and when <= SOON

    chips = {}
    for area in (VIC, SID, CIA1, CIA2):
        for a in area:
            if a in MOVING or area in (CIA1, CIA2) and a & 0xF in CLOCKS or early(a):
                continue
            if area in (CIA1, CIA2) and a & 0xF == SHIFT and use.io.get(a, ("",))[0] != "read":
                continue
            if m.io[a - 0xD000] != r.io[a - 0xD000]:
                chips[a] = m.io[a - 0xD000]
    colors = {a: m.colour[a - 0xD800] for a in COLORS
              if m.colour[a - 0xD800] != r.colour[a - 0xD800] and not early(a)}  # fmt: skip
    regs = _registers(data, rom, scripts)
    out: dict[str, Any] = {"cells": {hx(a): v for a, v in sorted(cells.items())},
                           "chips": {hx(a): v for a, v in chips.items()},
                           "colors": {hx(a): v for a, v in colors.items()}, "regs": regs,
                           "irq_mask": None if early(0xDC0D) else m.cia1_mask}  # fmt: skip
    return out


class _Writes(recorder.Recorder):
    """Notes every cell that is written."""

    def __init__(self, *args: Any, **kw: Any) -> None:
        super().__init__(*args, **kw)
        self.put = bytearray(0x10000)

    def write(self, addr: int, value: int) -> None:
        self.put[addr & 0xFFFF] = 1
        super().write(addr, value)


def drawn_over(
    data: bytes, rom: dict[str, bytes], scripts: Scripts, cells: set[int]
) -> set[int]:  # fmt: skip
    """Those of `cells` the program writes itself while it runs."""
    m = recorder.start(_Writes, data, "vsf", rom, scripts[0][1])
    for f in range(100, 100 * LONG + 1, 100):
        m.run_frames(f)
        if all(m.put[a] for a in cells):
            break
    return {a for a in cells if m.put[a]}


def _registers(data: bytes, rom: dict[str, bytes], scripts: Scripts) -> dict[str, int]:
    """The processor's registers whose value at the start makes a difference in the first frames
    (each tried with another value)."""
    frames = SOON
    one, stop = step.write_down(data, "vsf", rom, scripts[0][1], frames)
    out = {}
    for name in ("a", "x", "y", "sp"):
        two = recorder.start(step.Followed, data, "vsf", rom, scripts[0][1])
        was = getattr(two, name)
        setattr(two, name, was ^ 0x2F)
        if not step.hold(one, stop, two, "", frames, lambda a: a, set()).same:
            out[name] = was
    m = recorder.start(recorder.Recorder, data, "vsf", rom, None)
    out["i"] = int(m.flags["i"])
    one.log = array("I")
    return out


def opened(prg: bytes, entry: int, rom: dict[str, bytes], steps: int = 40_000_000) -> Any:
    """The machine at the program's first instruction, the file run as LOAD and RUN would. The
    unpacker switches all RAM in; the entry counts once the ROMs or the program's own banks are
    back."""
    m = recorder.start(recorder.Recorder, prg, "prg", rom, None)
    out = False
    for _ in range(steps):
        out = out or m.ram[1] & 7 == 4
        if out and m.pc == entry and m.ram[1] & 7 != 4:
            m.steps = 0
            return m
        m.step()
    raise recorder.RecordError(f"the program file does not reach ${entry:04X}")

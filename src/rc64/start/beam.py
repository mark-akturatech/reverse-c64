"""The beam of the search's machine: time counted in cycles, a raster
line every 63 of them, interrupts when the chips raise them, and the VIC's state per line.

The other recorders' machine (`rc64.trace.timed`) takes one interrupt a frame whatever line was
asked for. A screen split in three then shows one of its parts in any frame and the program runs
at a third of its speed. Here a raster interrupt comes at the line in `$D012`, as many times a
frame as the program asks, and stays until it is acknowledged; CIA 1's timer A counts cycles.

At the start of each line the registers in force are kept (`shown`: the last whole frame), so a
picture is drawn line by line (`rc64.start.lines`). Not cycle exact: a bad line takes 40 cycles,
sprites take none, and a page crossed costs nothing, so a change may land a line off.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from rc64.cpu.opcodes import table
from rc64.trace.recorder import Recorder

LINE, LINES = 63, 312  # cycles a line, lines a frame (PAL)
FIRST_BAD, LAST_BAD, STOLEN = 0x30, 0xF7, 40
JIFFY = 0x4025  # the KERNAL's timer A latch on a PAL machine
TIMER_LEAST = 256  # a shorter timer is taken as this long: the run is no faster for it
CYCLES = tuple(i.cycles for i in table())


@dataclass(frozen=True)
class Lit:
    """What the VIC is set to on a line: `$D000-$D02E`, its bank, the eight sprite pointers."""

    regs: bytes
    bank: int
    pointers: bytes


class Beam(Recorder):
    BEAM = ("clock", "line", "line_end", "timer", "ticking", "dirty")

    def __init__(self, *args: Any, **kw: Any) -> None:
        self.clock, self.line, self.line_end = 0, 0, LINE
        self.timer, self.ticking = JIFFY, True
        self.dirty, self.wrapped = True, False
        self.shown: list[Lit] = []  # the last whole frame's lines
        self.drawn: list[Lit] = []  # the running frame's
        super().__init__(*args, **kw)

    # ---- time -----------------------------------------------------------------------------------

    def _spend(self, cycles: int) -> None:
        self.clock += cycles
        while self.clock >= self.line_end:
            self._next_line()

    def _next_line(self) -> None:
        self.line_end += LINE
        self.line += 1
        if self.line == LINES:
            self.line = 0
            self.shown, self.drawn = self.drawn, []
            self.wrapped = True
        if self.line == self._compare():
            self.vic_irq |= 1
        d011 = self.io[0x11]
        if FIRST_BAD <= self.line <= LAST_BAD and d011 & 0x10 and self.line & 7 == d011 & 7:
            self.clock += STOLEN
        if self.ticking:
            self.timer -= LINE
            if self.timer <= 0:
                self.timer += max(self._latch() + 1, TIMER_LEAST)
                self.icr[1] |= 0x81 if self.cia1_mask & 1 else 0x01
                if self.io[0xC0E] & 0x08:
                    self.ticking = False
        self.timer_b()
        self.drawn.append(self.lit())

    def lit(self) -> Lit:
        last = self.drawn[-1] if self.drawn else None
        if last is not None and not self.dirty:
            at = last.bank + (last.regs[0x18] >> 4) * 0x400 + 0x3F8
            if last.regs[0x15] == 0 or self.ram[at : at + 8] == last.pointers:
                return last
        self.dirty = False
        bank = (3 - ((self.io[0xD00] | ~self.io[0xD02]) & 3)) * 0x4000
        at = bank + (self.io[0x18] >> 4) * 0x400 + 0x3F8
        return Lit(bytes(self.io[0:0x2F]), bank, bytes(self.ram[at : at + 8]))

    def frame_lines(self) -> list[Lit]:
        """The last whole frame's lines; before one has passed, the registers as they are."""
        return self.shown if len(self.shown) == LINES else [self.lit()] * LINES

    # ---- interrupts -----------------------------------------------------------------------------

    def _compare(self) -> int:
        return self.io[0x12] | (self.io[0x11] & 0x80) << 1

    def _latch(self) -> int:
        return (self.io[0xC04] | self.io[0xC05] << 8) or JIFFY

    def raised(self) -> bool:
        """A chip holds the interrupt line down."""
        return bool(self.vic_irq & self.io[0x1A] & 0x0F or self.icr[1] & 0x80)

    def irq(self) -> str | None:
        src = "raster" if self.vic_irq & self.io[0x1A] & 0x0F else "cia1"
        self.push(self.pc >> 8)
        self.push(self.pc & 0xFF)
        self.push(self.p & ~0x10)
        self.flags["i"] = 1
        self.pc = self.read(0xFFFE) | self.read(0xFFFF) << 8
        self._spend(7)
        return src

    # ---- the chips' registers -------------------------------------------------------------------

    def raster(self) -> int:
        return self.line

    def _io_read(self, addr: int) -> int:
        if addr < 0xD400 and addr & 0x3F == 0x19:
            on = 0x80 if self.vic_irq & self.io[0x1A] & 0x0F else 0
            got = self.vic_irq | on | 0x70
            if self._modifies():
                self.vic_irq = 0
            return got
        if addr & 0xFF0E == 0xDC04:
            return (max(self.timer, 0) >> (8 if addr & 1 else 0)) & 0xFF
        return super()._io_read(addr)

    def _io_write(self, addr: int, value: int) -> None:
        was = self._compare()
        super()._io_write(addr, value)
        if addr < 0xD400:
            self.dirty = True
            if addr & 0x3F in (0x11, 0x12) and was != self._compare() == self.line:
                self.vic_irq |= 1
        elif addr & 0xFF0D == 0xDD00:
            self.dirty = True
        elif addr & 0xFF0F == 0xDC0E:
            self.ticking = bool(value & 1)
            if value & 0x10:
                self.timer = self._latch()
        elif addr & 0xFF0F == 0xDC05 and not self.ticking:
            self.timer = self._latch()

    def _collisions(self) -> int:
        """`$D01E` as the recorder has it, with this machine's frames."""
        steps, self.steps = self.steps, self.frame * 6000
        try:
            return super()._collisions()
        finally:
            self.steps = steps

    # ---- loading and saving ---------------------------------------------------------------------

    def _take(self, m: Any) -> None:
        super()._take(m)
        self.ticking, self.timer = bool(self.io[0xC0E] & 1), self._latch()

    def load_vsf(self, data: bytes) -> None:
        from rc64.load import vsf  # noqa: PLC0415

        super().load_vsf(data)
        cia = vsf.parse(data).cia1
        if len(cia) >= 18:
            self.ticking, self.timer = bool(cia[14] & 1), cia[4] | cia[5] << 8
            self.io[0xC04:0xC06] = cia[16:18]

    def beam_state(self) -> dict[str, Any]:
        lines: list[list[Any]] = []
        for part in (self.shown, self.drawn):
            runs: list[Any] = []
            for lit in part:
                row = [lit.regs.hex(), lit.bank, lit.pointers.hex()]
                if runs and runs[-1][1] == row:
                    runs[-1][0] += 1
                else:
                    runs.append([1, row])
            lines.append(runs)
        return {**{k: getattr(self, k) for k in self.BEAM}, "lines": lines}

    def beam_restore(self, s: dict[str, Any]) -> None:
        for k in self.BEAM:
            setattr(self, k, s[k])
        self.wrapped = False
        self.shown, self.drawn = (
            [
                lit
                for n, (regs, bank, ptr) in runs
                for lit in [Lit(bytes.fromhex(regs), bank, bytes.fromhex(ptr))] * n
            ]
            for runs in s["lines"]
        )

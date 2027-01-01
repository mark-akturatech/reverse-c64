"""The timed machine: a small C64 around the CPU core, with a raster counter and one interrupt
per frame. The machine recorder (`rc64 trace --backend machine`) runs programs on it.

Not an emulator: no cycle timing, no video, no sound, no drive. Just enough machine for code
to boot and run its init and its main loop:

- banking from `$01` through the KB's PLA table (`rc64.analyze.state.banking.layer`), with
  the BASIC, KERNAL and character ROM images the caller passes (`rc64.load.roms.locate`). A
  ROM whose image is missing reads `$FF`; `rom_missing` says when the PC is in one, so a run
  can stop there by name rather than execute filler;
- I/O registers that remember what is written. `$D012`/`$D011` bit 7 count rasters as steps
  go by. The keyboard and joysticks read idle (`$FF`) unless an input player is set
  (`player`, `rc64.trace.inputs`): then CIA 1's pins carry the held sticks and keys.
  `$DC0D`/`$D019` report the interrupt this machine raised; an instruction that changes
  `$D019` in place acknowledges it, as its first write does. Colour RAM keeps four bits;
- CIA 1's timer B runs out after its latch (a loop that waits for it in `$DC0D` goes on); it
  raises no interrupt here;
- one interrupt every `FRAME` steps while `I` is clear: a raster IRQ when `$D01A` enables it,
  else a CIA1 timer A IRQ when its mask is set (the KERNAL's 60 Hz tick). With both enabled
  the raster IRQ comes first and the CIA 1 one is due behind it in the same frame (`second`):
  a loop that asks again once `I` clears (the recorders and the probe's machine do; `run`
  and `boot` do not) takes it, so a handler that passes a non-raster interrupt to the
  KERNAL's `$EA31` gets the keyboard scan and the jiffy clock every frame, as on a real
  machine where the timer runs beside the raster.

`ram` is the 64 KB of RAM (what a snapshot stores), `mem` is what the CPU sees.
"""

from __future__ import annotations

from rc64.analyze.state import banking
from rc64.analyze.state.banking import layer
from rc64.cpu.core import Core
from rc64.trace.inputs import Player

FRAME = 6000  # steps per 50 Hz frame (about 20,000 cycles at ~3 cycles a step)
CYCLES = 19656  # of a frame
LINES = 312
INDEXED_STORES = (0x91, 0x99, 0x9D)  # STA (zp),Y / abs,Y / abs,X
ROM_AREAS = {"basic": "basic", "kernal": "kernal", "charrom": "chargen"}  # layer -> image


class TimedError(RuntimeError):
    pass


class Timed(Core):
    def __init__(
        self,
        rom: dict[str, bytes],
        cart: dict[int, bytes] | None = None,
        lines: tuple[int, int] = (1, 1),
    ) -> None:
        """`rom`: images by kind (basic, kernal, chargen), any may be missing; `cart`: ROM chips
        by address ($8000 ROML, $A000 or $E000 ROMH); `lines`: GAME, EXROM."""
        super().__init__()
        banking.set_lines(*lines)
        self.cart = cart or {}
        self.rom = dict(rom)
        self.ram = bytearray(0x10000)
        self.io = bytearray(0x1000)  # $D000-$DFFF registers as last written
        self.colour = bytearray(0x400)
        self.cia1_mask = 0
        self.icr = {1: 0, 2: 0}
        self.b_due = 0  # the step CIA 1's timer B runs out at (0: it stands)
        self.vic_irq = 0
        self.second = -1  # the frame whose CIA 1 interrupt waits behind its raster one
        self.ram[0], self.ram[1] = 0x2F, 0x37
        self.port = 0x37
        self.player: Player | None = None  # the held sticks and keys, when input is given
        self._view()

    # ---- what the CPU sees ---------------------------------------------------------------------

    def _image(self, kind: str, size: int) -> bytes:
        return self.rom.get(kind) or b"\xff" * size

    def _view(self) -> None:
        """Rebuild `mem` (the visible bytes, for fetches) after a banking change."""
        m = bytearray(self.ram)
        for base, end in ((0x8000, 0xA000), (0xA000, 0xC000), (0xD000, 0xE000), (0xE000, 0x10000)):
            got = layer(self.port, base)
            if got in ("roml", "romh"):
                chip = self.cart.get(base) or self.cart.get(base - 0x2000 if got == "romh" else -1)
                if chip is not None:
                    off = 0x2000 if got == "romh" and base not in self.cart else 0
                    m[base:end] = chip[off : off + end - base].ljust(end - base, b"\xff")
                else:
                    m[base:end] = b"\xff" * (end - base)
            elif got in ROM_AREAS:
                m[base:end] = self._image(ROM_AREAS[got], end - base)
            elif got == "io":
                m[base:end] = self.io
        self.mem = m

    def rom_missing(self, addr: int) -> str | None:
        """The kind of ROM visible at `addr` whose image is missing, else None."""
        kind = ROM_AREAS.get(layer(self.port, addr & 0xFFFF))
        return kind if kind is not None and kind not in self.rom else None

    def read(self, addr: int) -> int:
        addr &= 0xFFFF
        if addr == 1:
            # input bits read the pins, high on the pull-ups: the datasette sense (bit 4) says
            # no key is pressed, so the KERNAL interrupt leaves the motor off
            return self.port
        if 0xD000 <= addr < 0xE000 and layer(self.port, addr) == "io":
            return self._io_read(addr)
        return self.mem[addr]

    def write(self, addr: int, value: int) -> None:
        addr &= 0xFFFF
        value &= 0xFF
        if 0xD000 <= addr < 0xE000 and layer(self.port, addr, "write") == "io":
            self._io_write(addr, value)
            return
        self.ram[addr] = value
        if addr < 2:
            # output bits drive the line; input bits float high (the pull-ups)
            self.port = (self.ram[1] & self.ram[0] | ~self.ram[0]) & 0xFF
            self._view()
            return
        if layer(self.port, addr) == "ram":
            self.mem[addr] = value

    # ---- I/O -------------------------------------------------------------------------------------

    def raster(self) -> int:
        return (self.steps // (FRAME // LINES + 1)) % LINES

    def _io_read(self, addr: int) -> int:
        off = addr - 0xD000
        if addr < 0xD400:
            r = off & 0x3F
            if r == 0x12:
                return self.raster() & 0xFF
            if r == 0x11:
                return self.io[0x11] & 0x7F | (0x80 if self.raster() > 0xFF else 0)
            if r == 0x19:
                got = self.vic_irq | (0x80 if self.vic_irq else 0) | 0x70
                if self._modifies():
                    self.vic_irq = 0
                return got
            if r == 0x1E or r == 0x1F:
                return 0  # no collisions
            return self.io[r]
        if addr < 0xD800:
            r = off & 0x1F
            if r == 0x1B:
                return (self.steps * 37) & 0xFF  # oscillator 3: noise
            return 0 if r in (0x19, 0x1A, 0x1C) else self.io[0x400 + r]
        if addr < 0xDC00:
            return self.colour[addr - 0xD800 & 0x3FF] | 0xF0
        if addr < 0xDD00:
            r = off & 0x0F
            if r in (0x00, 0x01):
                return self.cia1_port(r)
            if r == 0x0D:
                self.timer_b()
                v, self.icr[1] = self.icr[1], 0
                return v
            if r == 0x04:
                return self.steps & 0xFF
            return self.io[0xC00 + r]
        if addr < 0xDE00:
            r = off & 0x0F
            if r == 0x0D:
                v, self.icr[2] = self.icr[2], 0
                return v
            if r == 0x00:
                return self.io[0xD00] | 0xC0  # serial lines idle
            return self.io[0xD00 + r]
        return 0xFF  # nothing on the expansion port

    def start_b(self) -> None:
        """Timer B from its latch, as `$DC0F` says: started or not, and whether it counts cycles
        or the times timer A runs out (pulses from outside never come)."""
        control, latch = self.io[0xC0F], self.io[0xC06] | self.io[0xC07] << 8
        cycles = latch + 1
        if control & 0x40:
            cycles *= (self.io[0xC04] | self.io[0xC05] << 8) + 1
        runs = control & 1 and control & 0x60 != 0x20
        self.b_due = self.steps + cycles * FRAME // CYCLES + 1 if runs else 0

    def timer_b(self) -> None:
        """Note in `$DC0D` that timer B has run out, once it has; it starts again by itself unless
        it was started for one time."""
        if self.b_due and self.steps >= self.b_due:
            self.icr[1] |= 0x82 if self.cia1_mask & 2 else 0x02
            if self.io[0xC0F] & 8:
                self.io[0xC0F] &= 0xFE
            self.start_b()

    def _modifies(self) -> bool:
        """The running instruction reads, changes and writes back (`LSR $D019`, `INC $D019`): the
        CPU first writes the value it read, which acknowledges every interrupt that was set."""
        op = self.mem[self.pc]
        return bool(op & 2) and op >> 5 not in (4, 5)

    def _reads_first(self) -> bool:
        """The running instruction reads the address it is about to write: a store with an index
        does, for nothing, and so does one that changes what it finds. Of an interrupt register
        (`STA $DC08,Y` over all of a CIA) that read clears what was waiting."""
        return self.mem[self.pc] in INDEXED_STORES or self._modifies()

    def cia1_port(self, r: int) -> int:
        """`$DC00` (r 0) or `$DC01` (r 1), the pins: with no player, no key and no joystick
        (`$FF`). With one, what the port drives, pulled low by a joystick held on its port (2 on
        `$DC00`, 1 on `$DC01`) and, on the row port, by a held key whose column is driven (or
        pulled) low."""
        pl = self.player
        if pl is None:
            return 0xFF
        pa = (self.io[0xC00] | ~self.io[0xC02]) & ~pl.joy2 & 0xFF
        if r == 0:
            return pa
        pb = (self.io[0xC01] | ~self.io[0xC03]) & ~pl.joy1 & 0xFF
        for col, row in pl.keys:
            if not pa >> col & 1:
                pb &= ~(1 << row)
        return pb & 0xFF

    def _io_write(self, addr: int, value: int) -> None:
        off = addr - 0xD000
        if addr < 0xD400:
            r = off & 0x3F
            if r == 0x19:
                self.vic_irq &= ~value & 0x0F  # acknowledge
            self.io[r] = value
        elif addr < 0xD800:
            self.io[0x400 + (off & 0x1F)] = value
        elif addr < 0xDC00:
            self.colour[addr - 0xD800 & 0x3FF] = value & 0x0F
        elif addr < 0xDD00:
            r = off & 0x0F
            if r == 0x0D:
                if self._reads_first():
                    self.icr[1] = 0
                self.cia1_mask = (
                    self.cia1_mask | value & 0x7F if value & 0x80 else (self.cia1_mask & ~value)
                )
            self.io[0xC00 + r] = value
            if r == 0x0F:
                self.start_b()
        elif addr < 0xDE00:
            if off & 0x0F == 0x0D and self._reads_first():
                self.icr[2] = 0
            self.io[0xD00 + (off & 0x0F)] = value
        self.mem[addr] = value if layer(self.port, addr) == "io" else self.mem[addr]

    # ---- interrupts ------------------------------------------------------------------------------

    def irq_source(self) -> str | None:
        """What raises the frame's interrupt (raster, cia1), latching it in the chip; None when
        nothing is enabled."""
        if self.io[0x1A] & 1:
            self.vic_irq |= 1
            if self.cia1_mask & 1:
                self.second = self.steps // FRAME
            return "raster"
        if self.cia1_mask & 1:
            self.icr[1] = 0x81
            return "cia1"
        return None

    def irq(self) -> str | None:
        """Take the frame's interrupt, or the CIA 1 one due behind its raster one (`second`);
        its source, or None when nothing raised one. A caller asks again while `second >= 0`."""
        if self.second == self.steps // FRAME:
            self.second = -1
            src: str | None = None
            if self.cia1_mask & 1:
                self.icr[1] = 0x81
                src = "cia1"
        else:
            self.second = -1
            src = self.irq_source()
        if src is None:
            return None
        self.push(self.pc >> 8)
        self.push(self.pc & 0xFF)
        self.push(self.p & ~0x10)
        self.flags["i"] = 1
        self.pc = self.read(0xFFFE) | self.read(0xFFFF) << 8
        return src

    def run(self, steps: int, stop: int | None = None) -> bool:
        """Run `steps` instructions (or until PC is `stop`), with an IRQ every frame."""
        for _ in range(steps):
            if self.halted:
                return False
            if stop is not None and self.pc == stop:
                return True
            if self.steps % FRAME == 0 and self.steps and not self.flags["i"]:
                self.irq()
            self.step()
        return stop is None

    # ---- set-up ----------------------------------------------------------------------------------

    def boot(self) -> None:
        """KERNAL reset to BASIC READY (stops in the keyboard wait loop). Needs the ROMs."""
        self.pc = self.read(0xFFFC) | self.read(0xFFFD) << 8
        self.sp = 0xFF
        # the BASIC idle loop waits for a key at $E5CD-$E5D4; stop the first time it is reached
        for _ in range(4_000_000):
            if 0xE5CD <= self.pc <= 0xE5D4 and self.steps > 10_000:
                return
            if self.steps % FRAME == 0 and self.steps and not self.flags["i"]:
                self.irq()
            self.step()
        raise TimedError("the KERNAL did not reach READY")

    def cpu(self) -> dict[str, int]:
        return {"a": self.a, "x": self.x, "y": self.y, "sp": self.sp, "pc": self.pc, "p": self.p}

    def cia(self, n: int) -> bytes:
        base = 0xC00 if n == 1 else 0xD00
        regs = bytearray(self.io[base : base + 16]) + bytes(4)
        regs[13] = self.cia1_mask if n == 1 else 0
        regs[16:18] = self.io[base + 4 : base + 6]  # latch = the value last written
        regs[18:20] = self.io[base + 6 : base + 8]
        return bytes(regs) + bytes(24 - len(regs))

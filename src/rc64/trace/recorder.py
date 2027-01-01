"""The machine recorder: run the program on the timed machine (`rc64.trace.timed`) and fill a
trace model (`rc64.trace.tracefile`) with what it did. Its traces are `simulated`: the machine
is not a C64 (no cycle timing, sprite-to-sprite collisions only, the frame's one interrupt),
so a wrong I/O answer can send the program down a path a real machine never takes, and what
the passes make of such a trace is only `inferred`. No emulator is started.
Oscillator 3 (`$D41B`) follows the whole step count (`noise`) and `$D01E` holds the sprites
that overlap (`rc64.trace.collide`), latched once a frame. A CIA timer that was started reads as
what is left of its count (`_timer`).

Start: a PRG as `LOAD` and `RUN` leave it: booted with the installed ROM images
(`rc64.trace.boot`), else in the KB's post-boot machine (`unpack.post_boot`: the cells, vectors
and CIA state of BASIC READY, the `SYS`'s return address on the stack), a
snapshot's machine as it was saved, continued from its PC, a cartridge attached and started
from its reset vector, or a SID tune's init and play called per song (`rc64.trace.tune`).

What is made of an executed instruction is `rc64.trace.fold.Fold`, the code path the VICE
recorder shares; this module is how the machine learns what ran. Per executed instruction it
records the instruction's bytes, the registers and the `$01`
latch it started with, its effective-address reads and writes (the core's bus calls; opcode
and operand fetches are not reads), and a transfer when the next PC is not a static successor:
`JMP (ind)` always, an `RTS`/`RTI` whose return address no `JSR`, `BRK` or interrupt pushed (a
shadow of the stack slots they wrote, forgotten when anything else writes there), a `JSR`/`JMP`
whose operand bytes the run wrote. An interrupt entry records its hardware vector, its source,
the `$01` latch and the handler it reaches: the vector's target, or, when that is ROM (the
KERNAL's `$FF48`), the target of the first `JMP (ind)` the ROM takes (`$0314`), or the ROM
entry itself when the ROM returns without one.

The joysticks and keys come from the input script (`rc64.trace.inputs`), read through CIA 1's
ports as the hardware wires them (`Timed.cia1_port`): port 2 and the keyboard columns on
`$DC00`, port 1 and the rows on `$DC01`. The phase follows the script.

The run ends after its frames, or early with a named stop: `jam`, `unloaded` (a jump into RAM
nothing loaded or wrote, or into I/O or an empty cartridge slot), `rom_missing` (the PC enters
a ROM whose image is not installed, typically an interrupt or a return into the KERNAL). An
early stop is not a failure: the trace holds the run up to it and says why it ended.
"""

from __future__ import annotations

import datetime
import hashlib

from rc64 import kbdata
from rc64.analyze.state.banking import layer
from rc64.load import crt
from rc64.store import schema
from rc64.trace import collide, inputs
from rc64.trace.fold import TRACKED, Fold
from rc64.trace.timed import CYCLES, FRAME, ROM_AREAS, Timed
from rc64.trace.tracefile import Trace, hx

__all__ = ["TRACKED", "RecordError", "Recorder", "record", "start"]
TIMERS = frozenset({*range(0xDC05, 0xDC08), *range(0xDD04, 0xDD08)})  # (`Timed` counts `$DC04`)
EXECUTABLE = frozenset({"ram", "roml", "romh", *ROM_AREAS})


class RecordError(ValueError):
    """An input the machine recorder cannot start."""


class _Stop(Exception):
    def __init__(self, reason: str, pc: int, detail: str) -> None:
        super().__init__(reason)
        self.reason, self.pc, self.detail = reason, pc, detail


class Recorder(Fold, Timed):
    def __init__(
        self,
        rom: dict[str, bytes],
        script: inputs.Script | None = None,
        cart: dict[int, bytes] | None = None,
        lines: tuple[int, int] = (1, 1),
    ) -> None:
        self.pages: list[str] = []
        Fold.__init__(self, "machine")
        Timed.__init__(self, rom, cart, lines)
        self.loaded = bytearray(0x10000)
        self.player: inputs.Player = inputs.Player(script)
        self.script = script
        self.jsr_fetch = -1  # the JSR operand byte the core reads (a fetch, not a data read)
        self.collided, self.collided_frame = 0, -1  # the `$D01E` latch and the frame it holds

    # ---- loading --------------------------------------------------------------------------------

    def load_prg(self, prg: bytes, entry: int | None = None) -> None:
        """The PRG in the post-boot machine, the PC at `entry`, else at its `SYS` (a PRG that
        loads below `$0801` and holds a BASIC line there, as `LOAD"X",8,1` and `RUN` run it: its
        line's `SYS`; any other PRG not at `$0801`: its load address)."""
        from rc64.trace import unpack  # noqa: PLC0415

        load = prg[0] | prg[1] << 8 if len(prg) >= 2 else 0
        basic = load == 0x0801 and entry is None
        if entry is None and load != 0x0801:
            entry = basic_sys(prg)
            basic = entry is not None
            if entry is None:
                entry = load
        try:
            img, seed, start = unpack.post_boot(prg, entry)
        except unpack.UnpackError as exc:
            raise RecordError(f"{exc.reason}: {exc.detail}") from exc
        self.ram[:] = img.data
        self.loaded[:] = img.mask
        for a, v in seed.items():
            if 0xD800 <= a < 0xDC00:
                self.colour[a - 0xD800] = v & 0x0F
            else:
                self.io[a - 0xD000] = v & 0xFF
        mach = kbdata.table("post_boot").get("machine", {})
        self.cia1_mask = int(mach.get("cia1", {}).get("icr_mask", "$00")[1:], 16)
        for f, v in kbdata.table("post_boot").get("flags", {}).items():
            self.flags[f.lower()] = int(v)
        self.port = (self.ram[1] & self.ram[0] | ~self.ram[0]) & 0xFF
        self._view()
        self.pc, self.sp = start, unpack.START_SP
        self._boot(prg, start, basic)

    def _boot(self, prg: bytes, start: int, basic: bool) -> None:
        """With the ROM images installed, start instead where `LOAD` and `RUN` leave the
        machine (`rc64.trace.boot`): the work areas, chips and registers the boot left."""
        from rc64.trace import boot  # noqa: PLC0415

        m, _why, _moved, _loaded = boot.machine(prg, start, self.rom, basic)
        if m is not None:
            self._take(m)

    def _take(self, m: Timed) -> None:
        """Go on from a booted machine."""
        self.ram[:], self.io[:], self.colour[:] = m.ram, m.io, m.colour
        # What the boot put in RAM is code and data the machine holds like the PRG's own (the
        # interpreter's CHRGET at $0073, which RETURN at READY runs): every cell the KERNAL's
        # RAM set-up clears ($0002-$03FF) and every cell the boot left non-zero (RAM starts
        # zeroed).
        self.loaded[2:0x400] = b"\x01" * 0x3FE
        for a, v in enumerate(m.ram):
            if v:
                self.loaded[a] = 1
        self.a, self.x, self.y, self.sp, self.pc = m.a, m.x, m.y, m.sp, m.pc
        self.flags = dict(m.flags)
        self.cia1_mask, self.icr, self.vic_irq = m.cia1_mask, dict(m.icr), m.vic_irq
        self.port = m.port
        self._view()

    def load_vsf(self, data: bytes) -> None:
        """A VICE snapshot's machine as saved: all 64 KB of RAM (all of it counts as loaded),
        the CPU registers and PC, `$00/$01`, the VIC, SID and CIA registers, colour RAM and
        the CIA 1 interrupt mask, so the run continues where the snapshot stopped."""
        from rc64.load import vsf  # noqa: PLC0415

        try:
            snap = vsf.parse(data)
        except vsf.SnapshotError as exc:
            raise RecordError(str(exc)) from exc
        self.ram[:] = snap.ram
        self.ram[0], self.ram[1] = snap.port_dir, snap.port_data
        self.loaded[:] = b"\x01" * 0x10000
        self.io[0 : len(snap.vic)] = snap.vic[:0x40]
        self.io[0x400 : 0x400 + len(snap.sid[:0x20])] = snap.sid[:0x20]
        for base, regs in ((0xC00, snap.cia1), (0xD00, snap.cia2)):
            self.io[base : base + len(regs[:16])] = regs[:16]
        for i, c in enumerate(snap.colour[:0x400]):
            self.colour[i] = c & 0x0F
        if len(snap.cia1) > 13:
            self.cia1_mask = snap.cia1[13] & 0x1F
        cpu = snap.cpu
        self.a, self.x, self.y = cpu.get("a", 0), cpu.get("x", 0), cpu.get("y", 0)
        self.sp, self.p = cpu.get("sp", 0xFF), cpu.get("p", 0x24)
        self.port = (self.ram[1] & self.ram[0] | ~self.ram[0]) & 0xFF
        self._view()
        self.start_b()
        self.pc = cpu.get("pc", 0)

    def load_cart(self, data: bytes) -> None:
        """Mark the chips' bytes loaded and start at the reset vector, as power-on would."""
        _cart, chips = crt.parse_crt(data)
        for a, body in chips:
            self.loaded[a : a + len(body)] = b"\x01" * len(body)
        self.pc = self.read(0xFFFC) | self.read(0xFFFD) << 8
        self.sp = 0xFF
        self.trace.phases[0].read.clear()  # (the reset vector fetch is the CPU's, not the code's)

    # ---- what the CPU sees ----------------------------------------------------------------------

    def _view(self) -> None:
        super()._view()
        self.pages = [layer(self.port, p << 12) for p in range(16)]

    def io_visible(self) -> bool:
        return self.pages[0xD] == "io"

    def in_rom(self, addr: int) -> bool:
        return self.pages[addr >> 12] in ROM_AREAS

    def _io_read(self, addr: int) -> int:
        """A register's unused bits read as the chip drives them (`$D020` reads `$F0` in its
        top nibble), from the KB's readback table. `Timed` keeps its own answers: the run
        snapshots it makes are fixtures and must not move."""
        if addr < 0xD400 and addr & 0x3F == 0x1E:
            return self._collisions()
        if 0xD400 <= addr < 0xD800 and addr & 0x1F == 0x1B:
            return noise(self.steps)
        if addr >= 0xDC00 and addr & 0xFF0F in TIMERS:
            return self._timer(addr)
        v = super()._io_read(addr)
        if addr < 0xD400:
            rb = kbdata.readback(0xD000 + (addr & 0x3F))
            if rb is not None:
                v = v & ~(rb.fixed1 | rb.fixed0) & 0xFF | rb.fixed1
        return v

    def _timer(self, addr: int) -> int:
        """A byte of a timer that runs: how far it is down from its latch. A program that picks a
        place from it until one is free (`LDA $DC06`) never ends on a timer that stands still."""
        at = (addr & 0xFF00) - 0xD000
        io, r = self.io, addr & 0xF

        def latch(lo: int) -> int:
            return (io[at + lo] | io[at + lo + 1] << 8) + 1

        control = io[at + (0xE if r < 6 else 0xF)]
        if not control & 1 or control & 0x20 and not (r >= 6 and control & 0x40):
            return io[at + r]  # (it stands, or counts pulses from outside)
        gone = self.steps * CYCLES // FRAME
        if r >= 6 and control & 0x40:
            gone //= latch(4)
        n = latch(r & 6)
        return n - 1 - gone % n >> 8 * (r & 1) & 0xFF

    def _collisions(self) -> int:
        """`$D01E`, cleared by the read: the sprites that overlap, latched once a frame (the
        chip latches them as it draws one), so a second read in the frame sees none."""
        frame = self.steps // FRAME
        if frame != self.collided_frame:
            self.collided_frame = frame
            io = self.io
            read = collide.bank_reader(self.ram, io[0xD00], io[0xD02], self.rom.get("chargen"))
            self.collided |= collide.sprite_sprite(bytes(io[0:0x40]), read)
        v, self.collided = self.collided, 0
        return v

    def read(self, addr: int) -> int:
        v = super().read(addr)
        a = addr & 0xFFFF
        if a != self.jsr_fetch:
            self.ph.read.add(a)
        return v

    def write(self, addr: int, value: int) -> None:
        super().write(addr, value)
        self.note_write(addr & 0xFFFF, value & 0xFF)

    # ---- the run --------------------------------------------------------------------------------

    def _check(self, pc: int, prev: int) -> None:
        lay = self.pages[pc >> 12]
        if lay in ROM_AREAS:
            if ROM_AREAS[lay] not in self.rom:
                why = f"{hx(pc)} is in the {ROM_AREAS[lay]} ROM, whose image is not installed"
                if self.irq_open is not None:
                    why = f"the {self.irq_open[1]} interrupt enters the ROM: " + why
                raise _Stop("rom_missing", pc, why)
            return
        if lay not in EXECUTABLE or not (self.loaded[pc] or self.written[pc]):
            raise _Stop("unloaded", prev, f"jumps to {hx(pc)}, which nothing loaded or wrote")

    def run_frames(self, frames: int) -> tuple[str, int, str]:
        """Run until `frames` frames are done or a stop; (reason, pc, detail)."""
        pending = False
        prev = self.pc
        self._tick()
        try:
            while True:
                if self.steps and self.steps % FRAME == 0 and self.steps // FRAME > self.frame:
                    self.frame += 1
                    if self.frame >= frames:
                        return "frames", self.pc, ""
                    self._tick()
                    pending = True
                if pending and not self.flags["i"]:
                    pending = False
                    sp0, at, port = self.sp, self.pc, self.ram[1]
                    src = self.irq()
                    if src is not None:
                        self.ret_slots[0x100 + (sp0 - 1 & 0xFF)] = at
                        self.entered(0xFFFE, src, port, self.pc)
                    pending = self.second >= 0  # (a CIA 1 interrupt behind the raster one)
                pc = self.pc
                self._check(pc, prev)
                ins = self.fetch()
                self.note_exec(pc, ins.length, (self.a, self.x, self.y, self.sp, self.ram[1]))
                self.site = prev = pc
                info = ins.info
                mn = info.mnemonic
                sp0 = self.sp
                if mn == "jsr":
                    self.jsr_fetch = pc + 2 & 0xFFFF
                patched = self.patched(pc, mn, info.mode)
                self.step()
                self.jsr_fetch = -1
                if info.jam:
                    return "jam", pc, f"opcode ${ins.raw[0]:02X}"
                self.settle(pc, mn, info.mode, ins.operand, sp0, self.pc, patched, self.ram[1])
        except _Stop as stop:
            return stop.reason, stop.pc, stop.detail

    def _tick(self) -> None:
        """A new frame: the script's events for it, and a phase switch if it names one."""
        name = self.player.at(self.frame)
        if name is not None:
            self.enter(name)


def noise(steps: int) -> int:
    """Oscillator 3 (`$D41B`) at step `steps`: a value that follows the whole count, not its low
    bits. `Timed`'s `steps * 37` repeats with the frame (6,000 steps add 48: 16 values), so a
    program that reads it at the same point of every frame (a random pick between moves) gets
    the same few picks and can repeat one cycle of moves forever."""
    return (steps * 0x9E3779B1 & 0xFFFFFFFF) >> 24


def basic_sys(prg: bytes) -> int | None:
    """The `SYS` of a BASIC line at `$0801` in a PRG that loads below `$0801` and covers it
    (the analysis's `basic` pass reads the same line), else None."""
    from rc64.analyze.load.packer import sys_entry  # noqa: PLC0415

    load = prg[0] | prg[1] << 8 if len(prg) >= 2 else 0
    if not load < 0x0801 < load + len(prg) - 2:
        return None
    return sys_entry(b"\x01\x08" + prg[2 + 0x0801 - load :])


def start[R: Recorder](
    cls: type[R],
    data: bytes,
    fmt: str,
    rom: dict[str, bytes],
    script: inputs.Script | None,
    entry: int | None = None,
) -> R:
    """A `cls` machine with the input (`prg`, `vsf` or `crt`) loaded, ready to run."""
    if fmt == "prg":
        if len(data) < 3:
            raise RecordError("the file is shorter than a load address and a byte")
        m = cls(rom, script)
        m.load_prg(data, entry)
    elif fmt == "crt":
        try:
            cart, chips = crt.parse_crt(data)
        except crt.CartError as exc:
            raise RecordError(str(exc)) from exc
        m = cls(rom, script, dict(chips), (int(cart["game"]), int(cart["exrom"])))
        m.load_cart(data)
    elif fmt == "vsf":
        m = cls(rom, script)
        m.load_vsf(data)
    else:
        raise RecordError(
            f"the machine recorder runs PRG, snapshot, cartridge and SID input, not {fmt}"
        )
    return m


def record(
    data: bytes,
    fmt: str,
    rom: dict[str, bytes],
    frames: int,
    script: inputs.Script | None = None,
    name: str = "",
    date: str | None = None,
    entry: int | None = None,
) -> Trace:
    """Run the input (`prg`, `vsf` or `crt`) for `frames` frames on the timed machine and return its
    trace (nothing is written). `entry` starts a PRG somewhere other than its `SYS`."""
    if frames < 1:
        raise RecordError("a run is at least one frame")
    if fmt != "sid":
        m = start(Recorder, data, fmt, rom, script, entry)
    if fmt == "sid":
        from rc64.trace import tune  # noqa: PLC0415

        m = tune.TuneRecorder(rom, script)
        reason, pc, detail = tune.record_tune(m, data, frames)
        ran = frames
    else:
        reason, pc, detail = m.run_frames(frames)
        ran = min(m.frame, frames)
    m.finish()
    tr = m.trace
    tr.input_sha256 = hashlib.sha256(data).hexdigest()
    tr.input_name = name
    tr.frames, tr.ran, tr.steps = frames, ran, m.steps
    tr.stop = {"reason": reason, "pc": hx(pc), "frame": m.frame}
    if detail:
        tr.stop["detail"] = detail
    tr.script = script.to_json() if script is not None else None
    tr.date = date or datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")
    schema.validate(tr.to_json(), "trace")
    return tr

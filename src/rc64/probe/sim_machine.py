"""The `machine` backend: rc64's timed machine (`rc64.trace.timed`) resumed from the session's
machine, run by frames with the frame's interrupt and the step's input.

A step of `N` frames ends at the `N`-th frame boundary from its start; a step that starts
inside a frame counts that frame as its first. At a boundary the frame's interrupt is raised;
it is taken before the next instruction at which `I` is clear, as the recorder takes it. The
step stops early on an `--until` condition, the step budget, the time limit, or a backend stop:
`jam`, `unloaded` (the PC in I/O or an empty cartridge area; every RAM byte of a snapshot
counts as loaded) or `rom_missing` (the PC in a ROM whose image is not installed).

The clock (the instructions run: the raster, `$DC04` and the SID's noise read it), a pending
interrupt and the chips' interrupt latches are saved in the snapshot's `RC64TIMED` module, so
a step of 10 frames then 10 more leaves the machine one step of 20 leaves. Results are
`inferred`: this is not a C64 (no cycle timing, no collisions, no video), and the reads it
could only assume are listed.
"""

from __future__ import annotations

import struct
from typing import Any

from rc64 import kbdata
from rc64.analyze.state.banking import layer
from rc64.load import roms
from rc64.probe import ran, watch
from rc64.probe.backends import BackendError, StepOutcome, StepRequest
from rc64.probe.machine import Machine
from rc64.trace import inputs
from rc64.trace.timed import FRAME, ROM_AREAS, Timed

STATE = struct.Struct("<QBBBB")  # clock, pending (bit 1: the CIA 1 one behind the raster), VIC
# latch, CIA 1 latch, CIA 2 latch
DEFAULT_FRAMES = 1

# registers this machine answers without knowing what a C64 would read there
ASSUMED: dict[int, str] = {
    0xD011: "raster counted from instructions",
    0xD012: "raster counted from instructions",
    0xD013: "no light pen: as written",
    0xD014: "no light pen: as written",
    0xD019: "the frame's one interrupt",
    0xD01E: "no collisions",
    0xD01F: "no collisions",
    0xD419: "no paddles",
    0xD41A: "no paddles",
    0xD41B: "noise from the clock",
    0xD41C: "no envelope",
    0xDC04: "timer from the clock",
    0xDC05: "timer not counted",
    0xDC06: "timer not counted",
    0xDC07: "timer not counted",
    0xDC0D: "the frame's one interrupt",
    0xDD00: "serial lines idle",
    0xDD04: "timer not counted",
    0xDD05: "timer not counted",
    0xDD06: "timer not counted",
    0xDD07: "timer not counted",
    0xDD0D: "no NMI source",
}


class _Machine(Timed):
    def __init__(self, rom: dict[str, bytes], player: inputs.Player) -> None:
        self.pages: list[str] = []
        super().__init__(rom)
        self.player: inputs.Player = player
        self.pending = False
        self.frame = 0
        self.count = 0  # instructions in this step
        self.watcher: watch.Watcher | None = None
        self.ram_written: set[int] = set()
        self.io_written: dict[int, tuple[int, int]] = {}
        self.assumed: dict[int, str] = {}
        self.ran = ran.Ran()

    # ---- the machine in and out ---------------------------------------------------------------

    def load(self, m: Machine) -> None:
        self.ram[:] = m.ram
        self.ram[0], self.ram[1] = m.port_dir, m.port_data
        self.io[0:0x40] = m.vic
        self.io[0x400:0x420] = m.sid
        self.io[0xC00:0xC10] = m.cia1[:16]
        self.io[0xD00:0xD10] = m.cia2[:16]
        self.colour[:] = bytes(v & 0x0F for v in m.colour)
        self.cia1_mask = m.cia1[13] & 0x1F
        c = m.cpu
        self.a, self.x, self.y, self.sp, self.pc, self.p = (
            c["a"],
            c["x"],
            c["y"],
            c["sp"],
            c["pc"],
            c["p"],
        )
        if m.timed is not None and len(m.timed) >= STATE.size:
            clock, pending, vic, icr1, icr2 = STATE.unpack(m.timed[: STATE.size])
            self.steps, self.pending, self.vic_irq = clock, bool(pending), vic
            self.second = clock // FRAME if pending & 2 else -1
            self.icr = {1: icr1, 2: icr2}
        self.port = (self.ram[1] & self.ram[0] | ~self.ram[0]) & 0xFF
        self._view()

    def save(self, m: Machine) -> Machine:
        out = m.copy()
        out.ram[2:] = self.ram[2:]
        out.port_dir, out.port_data = self.ram[0], self.ram[1]
        out.vic[:] = self.io[0:0x40]
        out.sid[:] = self.io[0x400:0x420]
        out.cia1[:16] = self.io[0xC00:0xC10]
        out.cia1[13] = self.cia1_mask
        out.cia2[:16] = self.io[0xD00:0xD10]
        out.timers_latched()
        out.colour[:] = self.colour
        out.cpu = self.cpu()
        out.timed = STATE.pack(
            self.steps,
            int(self.pending) | (2 if self.second == self.steps // FRAME else 0),
            self.vic_irq & 0xFF,
            self.icr[1],
            self.icr[2],
        )
        return out

    # ---- what the CPU sees --------------------------------------------------------------------

    def _view(self) -> None:
        super()._view()
        self.pages = [layer(self.port, p << 12) for p in range(16)]

    def peek(self, space: str, a: int) -> int:
        if space == "ram":
            return self.ram[a]
        if 0xD800 <= a < 0xDC00:
            return self.colour[a - 0xD800]
        return self.io[a - 0xD000]

    def _io_read(self, addr: int) -> int:
        v = super()._io_read(addr)
        c = watch.chip(addr)
        why = ASSUMED.get(c) if c is not None else "nothing on the expansion port"
        if why is not None:
            self.assumed[c if c is not None else addr] = why
        if addr < 0xD400:
            rb = kbdata.readback(0xD000 + (addr & 0x3F))
            if rb is not None:
                v = v & ~(rb.fixed1 | rb.fixed0) & 0xFF | rb.fixed1
        return v

    def write(self, addr: int, value: int) -> None:
        addr &= 0xFFFF
        io = 0xD000 <= addr < 0xE000 and layer(self.port, addr, "write") == "io"
        super().write(addr, value)
        w = self.watcher
        if io:
            c = watch.chip(addr)
            key = c if c is not None else addr
            n, _v = self.io_written.get(key, (0, 0))
            self.io_written[key] = (n + 1, value & 0xFF)
            if w is not None and c is not None and c in w.io:
                w.wrote("io", c, self.frame, self.count, self.site)
            return
        if addr < 2:
            n, _v = self.io_written.get(addr, (0, 0))
            self.io_written[addr] = (n + 1, value & 0xFF)
        else:
            self.ram_written.add(addr)
        if w is not None and addr in w.ram:
            w.wrote("ram", addr, self.frame, self.count, self.site)

    def _check(self, pc: int) -> tuple[str, str] | None:
        lay = self.pages[pc >> 12]
        if lay in ROM_AREAS:
            if ROM_AREAS[lay] not in self.rom:
                kind = ROM_AREAS[lay]
                return (
                    "rom_missing",
                    f"${pc:04X} is in the {kind} ROM, whose image is not installed",
                )
            return None
        if lay == "ram" and pc >= 2:
            return None
        return "unloaded", f"${pc:04X} is {lay}: nothing loaded there"

    # ---- the run ------------------------------------------------------------------------------

    def run_step(
        self, end: int | None, w: watch.Watcher, limits: watch.Limits, start_sp: int
    ) -> tuple[str, str]:
        self.watcher = w
        self.site = self.pc
        self.player.at(0)
        first = True
        while True:
            if self.pending and not self.flags["i"]:
                self.irq()
                self.pending = self.second >= 0
            pc = self.pc
            bad = self._check(pc)
            if bad is not None:
                return bad
            if not first:
                if pc in w.pc_stops:
                    return f"pc ${pc:04X}", ""
                if w.on_return and self.mem[pc] in (0x40, 0x60) and self.sp >= start_sp:
                    return "returned", ""
            first = False
            self.site = pc
            self.count += 1
            mem = self.mem
            op, b1 = mem[pc], mem[pc + 1 & 0xFFFF]
            self.ran.note(pc, op, b1, self.x)
            cell = b1 | mem[pc + 2 & 0xFFFF] << 8 if op == ran.JMP_IND else None
            self.step()
            if self.halted:
                return "jam", f"opcode ${self.mem[pc]:02X}"
            if op in ran.TRANSFERS:
                self.ran.went(pc, op, cell, self.pc)
            if self.steps % FRAME == 0:
                self.pending = True
                self.frame += 1
                if end is not None and self.steps >= end:
                    return "frames", ""
                self.player.at(self.frame)
            if w.hit is not None:
                return w.hit, ""
            why = limits.over(self.count)
            if why is not None:
                return why, ""


class MachineBackend:
    name = "machine"
    authority = "inferred"

    def available(self) -> tuple[bool, str]:
        have = sorted(roms.locate().images)
        return True, "rc64's timed machine; ROM images: " + (", ".join(have) or "none")

    def step(self, machine: Machine, request: StepRequest, info: dict[str, Any]) -> StepOutcome:
        try:
            watches, until = watch.from_request(request.options)
            script = inputs.from_json(request.input) if request.input is not None else None
        except (watch.WatchError, inputs.ScriptError) as exc:
            raise BackendError(str(exc)) from None
        if request.frames is not None and request.frames < 1:
            raise BackendError("--frames: at least one frame")
        frames = request.frames
        if frames is None and not until and request.max_steps is None:
            frames = DEFAULT_FRAMES
        if machine.cart() is not None:
            raise BackendError("a cartridge runs on the vice backend only")
        t = _Machine(roms.locate().images, inputs.Player(script))
        t.load(machine)
        end = (t.steps // FRAME + frames) * FRAME if frames is not None else None
        w = watch.Watcher(watches, until, t.peek)
        limits = watch.Limits(request.max_steps, request.time_limit or watch.DEFAULT_TIME_LIMIT)
        start_sp = int(info.get("start_sp", machine.cpu["sp"]))
        reason, detail = t.run_step(end, w, limits, start_sp)
        out = t.save(machine)
        res = watch.result(
            reason, detail, out.cpu, t.frame, t.count, w, t.ram_written, t.io_written, t.assumed
        )
        res["frames"] = t.frame
        res["start_pc"] = f"${machine.cpu['pc']:04X}"
        res.update(t.ran.to_json())
        return StepOutcome(out, res)

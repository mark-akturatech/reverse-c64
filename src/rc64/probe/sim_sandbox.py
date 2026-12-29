"""The `sandbox` backend: one routine on `rc64 run`'s machine (`rc64.trace.machine`), from the
session's machine.

No interrupts, no frames, no input: the step runs from the session's PC until the routine
returns (an `RTS` or `RTI` met with the stack pointer at or above the session's starting one;
the step stops before it), a JAM or `BRK`, a missing ROM, the PC outside loaded RAM and ROM, the
step budget (1,000,000 instructions unless given), the time limit or an `--until` condition.
The I/O registers are a register file; a read of bits the KB's read model does not know is
assumed, and listed. Frames and an input script are refused by name.
"""

from __future__ import annotations

from typing import Any

from rc64.analyze.data.memory_roles import fold_io
from rc64.load.image import Image
from rc64.probe import ran, watch
from rc64.probe.backends import BackendError, StepOutcome, StepRequest
from rc64.probe.machine import Machine
from rc64.trace import machine as box
from rc64.trace.sandbox import MAX_STEPS

RTS_RTI = (0x40, 0x60)


class _Box(box.Machine):
    def __init__(self, m: Machine) -> None:
        img = Image()
        img.data[:] = m.ram
        img.mask[:] = b"\x01" * 0x10000
        super().__init__(img, {})
        self.mem[0], self.mem[1] = m.port_dir, m.port_data
        self.io[0:0x40] = m.vic
        self.io[0x400:0x420] = m.sid
        self.io[0xC00:0xC10] = m.cia1[:16]
        self.io[0xD00:0xD10] = m.cia2[:16]
        self.io[0x800:0xC00] = bytes(v & 0x0F for v in m.colour)
        c = m.cpu
        self.a, self.x, self.y, self.sp, self.pc, self.p = (
            c["a"],
            c["x"],
            c["y"],
            c["sp"],
            c["pc"],
            c["p"],
        )
        self.watcher: watch.Watcher | None = None
        self.count = 0
        self.ram_written: set[int] = set()
        self.io_written: dict[int, tuple[int, int]] = {}
        self.ran = ran.Ran()

    def save(self, m: Machine) -> Machine:
        out = m.copy()
        out.ram[2:] = self.mem[2:]
        out.port_dir, out.port_data = self.mem[0], self.mem[1]
        out.vic[:] = self.io[0:0x40]
        out.sid[:] = self.io[0x400:0x420]
        out.cia1[:16] = self.io[0xC00:0xC10]
        out.cia2[:16] = self.io[0xD00:0xD10]
        out.timers_latched()
        out.colour[:] = bytes(v & 0x0F for v in self.io[0x800:0xC00])
        out.cpu = {"a": self.a, "x": self.x, "y": self.y, "sp": self.sp, "pc": self.pc, "p": self.p}
        return out

    def peek_watch(self, space: str, a: int) -> int:
        if space == "ram":
            return self.mem[a]
        v = self.io[fold_io(a)[0] - 0xD000]
        return v & 0x0F if 0xD800 <= a < 0xDC00 else v

    def write(self, addr: int, value: int) -> None:
        addr &= 0xFFFF
        io = self.layer(addr, "write") == "io"
        super().write(addr, value)
        w = self.watcher
        if io:
            c = watch.chip(addr)
            key = c if c is not None else addr
            n, _v = self.io_written.get(key, (0, 0))
            self.io_written[key] = (n + 1, value & 0xFF)
            if w is not None and c is not None and c in w.io:
                w.wrote("io", c, 0, self.count, self.site)
            return
        if addr < 2:
            n, _v = self.io_written.get(addr, (0, 0))
            self.io_written[addr] = (n + 1, value & 0xFF)
        else:
            self.ram_written.add(addr)
        if w is not None and addr in w.ram:
            w.wrote("ram", addr, 0, self.count, self.site)

    def run_step(self, w: watch.Watcher, limits: watch.Limits, start_sp: int) -> tuple[str, str]:
        self.watcher = w
        first = True
        try:
            while True:
                pc = self.pc
                if not self.executable(pc):
                    return "unloaded", f"${pc:04X}: no loaded byte and no ROM here"
                op = self.peek(pc)[0]
                if not first:
                    if pc in w.pc_stops:
                        return f"pc ${pc:04X}", ""
                    if op in RTS_RTI and self.sp >= start_sp:
                        return "returned", ""
                first = False
                if op == 0x00:
                    return "brk", ""
                self.site = pc
                self.count += 1
                b1, b2 = self.peek(pc + 1 & 0xFFFF)[0], self.peek(pc + 2 & 0xFFFF)[0]
                self.ran.note(pc, op, b1, self.x)
                self.step()
                if self.halted:
                    return "jam", f"opcode ${op:02X}"
                if op in ran.TRANSFERS:
                    self.ran.went(pc, op, b1 | b2 << 8, self.pc)
                if w.hit is not None:
                    return w.hit, ""
                why = limits.over(self.count)
                if why is not None:
                    return why, ""
        except box.Stop as stop:
            self.pc = stop.pc if stop.reason == "rom_missing" else self.pc
            return stop.reason, stop.detail


class SandboxBackend:
    name = "sandbox"
    authority = "inferred"

    def available(self) -> tuple[bool, str]:
        return True, "rc64 run's machine: one routine, no interrupts"

    def step(self, machine: Machine, request: StepRequest, info: dict[str, Any]) -> StepOutcome:
        if request.frames is not None:
            raise BackendError(
                "the sandbox runs one routine, not frames (use --max-steps or --until, "
                "or a machine session)"
            )
        if request.input is not None or request.options.get("held"):
            raise BackendError(
                "the sandbox runs one routine and reads no input (use a machine session)"
            )
        try:
            watches, until = watch.from_request(request.options)
        except watch.WatchError as exc:
            raise BackendError(str(exc)) from None
        b = _Box(machine)
        w = watch.Watcher(watches, until, b.peek_watch)
        limits = watch.Limits(
            request.max_steps if request.max_steps is not None else MAX_STEPS,
            request.time_limit or watch.DEFAULT_TIME_LIMIT,
        )
        start_sp = int(info.get("start_sp", machine.cpu["sp"]))
        reason, detail = b.run_step(w, limits, start_sp)
        out = b.save(machine)
        assumed = {
            a: ("unknown bits read as a default" if 0xD000 <= a < 0xE000 else "nothing there")
            for a, yes in b.log.reads.items()
            if yes
        }
        res = watch.result(
            reason, detail, out.cpu, None, b.count, w, b.ram_written, b.io_written, assumed
        )
        res["start_pc"] = f"${machine.cpu['pc']:04X}"
        res.update(b.ran.to_json())
        return StepOutcome(out, res)

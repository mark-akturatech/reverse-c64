"""The behaviour comparison's two sides on the machine recorder (see `rc64.trace.compare`).

`Side` is the machine recorder without the trace: it runs the program on the timed machine
with the recorder's input handling and stops, and keeps per cell the last writer
(`compare.Watch`). `run_machine` starts both sides, runs a snapshot build's launcher to the
handover, sets the build's clock to the original's there and runs the frames.

(`rc64.trace.builds.machine` starts a build on a plain `Recorder` for `rc64 smoke`; the
comparison needs this subclass on both sides, so it loads them itself.)
"""

from __future__ import annotations

from typing import Any

from rc64.analyze.state.banking import layer
from rc64.load import crt, vsf
from rc64.trace import inputs
from rc64.trace.compare import IO, CompareError, State, Watch, io_key
from rc64.trace.recorder import Recorder, RecordError, _Stop
from rc64.trace.timed import FRAME, LINES, Timed

HANDOVER_FRAMES = 200


# ---- the machine recorder's side -----------------------------------------------------------------


class Side(Recorder):
    """The machine recorder without the trace: it runs the program and keeps, per cell, the
    last writer (`Watch`)."""

    def __init__(
        self,
        rom: dict[str, bytes],
        script: inputs.Script | None = None,
        cart: dict[int, bytes] | None = None,
        lines: tuple[int, int] = (1, 1),
    ) -> None:
        super().__init__(rom, script, cart, lines)
        self.watch = Watch()
        self.cia2_mask = 0
        self.raster_lines = 0  # raster lines this side's counter is ahead by
        self.guard = bytearray(0x10000)  # unrestored cells not yet written
        self.first_read: set[int] = set()
        self.ram0: dict[int, int] = {}
        self.cpu0: dict[str, int] = {}

    def raster(self) -> int:
        return (super().raster() + self.raster_lines) % LINES

    def read(self, addr: int) -> int:
        a = addr & 0xFFFF
        if 0xD000 <= a < 0xE000:
            if self.pages[0xD] == "io":
                self.watch.read(io_key(a))
        elif self.guard[a]:
            self.first_read.add(a)
        return Timed.read(self, a)

    def write(self, addr: int, value: int) -> None:
        a = addr & 0xFFFF
        if 0xD000 <= a < 0xE000 and layer(self.port, a, "write") == "io":
            key = io_key(a)
            if key == IO | 0xDD0D:
                v = value & 0x1F
                self.cia2_mask = self.cia2_mask | v if value & 0x80 else self.cia2_mask & ~v
        else:
            key = a
            self.guard[a] = 0
            self.written[a] = 1
        self.watch.write(key)
        Timed.write(self, a, value)

    # ---- starting -------------------------------------------------------------------------------

    def load_original(self, data: bytes, unrestored: list[int]) -> None:
        """A snapshot as saved. The CIA timer registers get their latches (what the machine
        takes a timer register to hold, and what the launcher leaves there), not the counts
        the snapshot was taken at."""
        self.load_vsf(data)
        snap = vsf.parse(data)
        for base, regs in ((0xC00, snap.cia1), (0xD00, snap.cia2)):
            if len(regs) >= 20:
                self.io[base + 4 : base + 8] = regs[16:20]
        if len(snap.cia2) > 13:
            self.cia2_mask = snap.cia2[13] & 0x1F
        self.begin(unrestored)

    def begin(self, unrestored: list[int]) -> None:
        """The frames compared start here: the clock, the writers and the guard start over."""
        self.steps = self.frame = 0
        self.watch = Watch()
        self.player = inputs.Player(self.script)
        self.guard = bytearray(0x10000)
        for a in unrestored:
            self.guard[a] = 1
        self.first_read = set()
        self.ram0 = {a: self.ram[a] for a in unrestored}
        self.cpu0 = {"a": self.a, "x": self.x, "y": self.y, "sp": self.sp, "p": self.p & 0xCF}

    def launch(self, pc: int, sp: int, unrestored: list[int]) -> int:
        """Run a snapshot build's launcher to the handover; the instructions it took."""
        limit = HANDOVER_FRAMES * FRAME
        while self.steps < limit:
            at = self.pc
            ins = self.step()
            if self.halted:
                raise CompareError(
                    "launcher_never_handed_over",
                    f"the launcher jammed at ${at:04X} (opcode ${ins.raw[0]:02X})",
                )
            if ins.mnemonic == "rti" and self.pc == pc and self.sp == sp:
                steps = self.steps
                self.begin(unrestored)
                return steps
        raise CompareError(
            "launcher_never_handed_over",
            f"no RTI to ${pc:04X} with SP ${sp:02X} in {HANDOVER_FRAMES} frames "
            f"(the build is at ${self.pc:04X})",
        )

    # ---- the frames -----------------------------------------------------------------------------

    def run_frames(self, frames: int) -> tuple[str, int, str]:
        """The recorder's frame loop without the folding: (reason, pc, detail)."""
        w = self.watch
        guard = self.guard
        pending = False
        prev = self.pc
        self.player.at(self.frame)
        try:
            while True:
                if self.steps and self.steps % FRAME == 0 and self.steps // FRAME > self.frame:
                    self.frame += 1
                    if self.frame >= frames:
                        return "frames", self.pc, ""
                    self.player.at(self.frame)
                    pending = True
                if pending and not self.flags["i"]:
                    pending = False
                    w.interrupt()
                    self.irq()
                    pending = self.second >= 0
                pc = self.pc
                self._check(pc, prev)
                if guard[pc]:
                    self.first_read.add(pc)
                ins = self.fetch()
                w.begin(pc, ins.info.mnemonic)
                prev = pc
                self.step()
                w.end()
                if ins.info.jam:
                    return "jam", pc, f"opcode ${ins.raw[0]:02X}"
        except _Stop as stop:
            return stop.reason, stop.pc, stop.detail

    def state(self, stop: tuple[str, int, str]) -> State:
        io = self.io
        regs = {IO | 0xD000 + r: io[r] for r in range(0x2F) if r not in (0x19, 0x1E, 0x1F)}
        regs[IO | 0xD019] = self.vic_irq
        regs.update({IO | 0xD400 + r: io[0x400 + r] for r in range(0x19)})
        regs.update({IO | 0xD800 + i: c for i, c in enumerate(self.colour)})
        for base, mask in ((0xDC00, self.cia1_mask), (0xDD00, self.cia2_mask)):
            off = base - 0xD000
            regs.update({IO | base + r: io[off + r] for r in range(8)})
            regs[IO | base + 13] = mask & 0x1F
            regs.update({IO | base + r: io[off + r] & 0xEF for r in (14, 15)})
        return State(
            bytes(self.ram),
            (self.ram[0], self.ram[1]),
            regs,
            self.pc,
            dict(self.cpu0),
            stop,
            self.frame,
            dict(self.watch.last),
            set(self.first_read),
            dict(self.ram0),
        )


def _cart(data: bytes) -> tuple[dict[int, bytes], tuple[int, int]]:
    try:
        cart, chips = crt.parse_crt(data)
    except crt.CartError as exc:
        raise CompareError("bad_input", str(exc)) from exc
    return dict(chips), (int(cart["game"]), int(cart["exrom"]))


def run_machine(
    original: bytes,
    fmt: str,
    build: bytes,
    frames: int,
    rom: dict[str, bytes],
    script: inputs.Script | None = None,
    unrestored: list[int] | None = None,
    raster: int = 0,
) -> tuple[State, State, dict[str, Any]]:
    """Both sides on the machine recorder: (the original's state, the build's, the handover).
    `fmt` is the input's format (`vsf` or `crt`); `unrestored` the cells the launcher says it
    cannot restore; `raster` starts the build that many raster lines ahead."""
    if frames < 1:
        raise CompareError("bad_frames", "a comparison is at least one frame")
    try:
        if fmt == "vsf":
            cells = sorted(unrestored or [])
            o = Side(rom, script)
            o.load_original(original, cells)
            cpu = vsf.parse(original).cpu
            b = Side(rom, script)
            b.load_prg(build)
            steps = b.launch(cpu["pc"], cpu["sp"], cells)
            handover = {"pc": f"${cpu['pc']:04X}", "sp": f"${cpu['sp']:02X}", "steps": steps}
        elif fmt == "crt":
            sides = []
            for data in (original, build):
                chips, lines = _cart(data)
                m = Side(rom, script, chips, lines)
                m.load_cart(data)
                m.begin([])
                sides.append(m)
            o, b = sides
            handover = {"pc": f"${o.pc:04X}", "sp": f"${o.sp:02X}", "steps": 0}
        else:
            raise CompareError(
                "bad_input", f"the comparison runs snapshot and cartridge inputs, not {fmt}"
            )
    except (RecordError, vsf.SnapshotError) as exc:
        raise CompareError("bad_input", str(exc)) from exc
    b.raster_lines = raster
    so = o.state(o.run_frames(frames))
    # (banking lines are process-wide in the KB's PLA lookup: each side sets its own on load,
    # and for a cartridge both sides have the same)
    sb = b.state(b.run_frames(frames))
    return so, sb, handover

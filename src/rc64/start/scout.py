"""The recording machine of a release's path from power-on.

`Scout` is the machine recorder's machine (`rc64.trace.recorder`: loading, boot, ROMs,
interrupt a frame, the input pins) on a beam of its own (`rc64.start.beam`: cycles, raster lines
and the interrupts at them) with its own bookkeeping. Per RAM address: the step of the
last write (`stamp`), the first and last step an instruction started there since that write
(`first`, `last`), whether the main line or an interrupt ran it (`side`), and the last read
(`seen`). When a byte that ran is written again its interval goes to `old`, so a byte counts
as new code after each rewrite.

A *candidate* is a transfer into code that has not run since it was written: `written` when the
target was written since the running stage began (`since`), `in_place` when it was there before
and the transfer comes after an answered screen or out of the ROM (BASIC's `SYS`). Whether a
candidate is a hand-over is a property of the whole run (`handovers`): no main-line instruction
that ran before it runs again after it.

Steps count executed instructions; a frame is 312 raster lines, about `FRAME` steps. The run is a
function of the input and the events played, and `state`/`restore` save it between runs.
"""

from __future__ import annotations

import base64
import bisect
import zlib
from array import array
from collections import deque
from dataclasses import asdict, dataclass
from typing import Any

from rc64.load import disk
from rc64.start import drive as drv
from rc64.start.beam import CYCLES, Beam
from rc64.trace import inputs, recorder
from rc64.trace.timed import FRAME, ROM_AREAS, Timed

LOW = 0x0400  # below: zero page, stack, the system's work areas
KEY_CELLS = frozenset({0xC5, 0xC6, 0xCB, 0x0277, 0x028D})  # what the KERNAL's scan leaves
LINE_WAIT = (0xE5CD, 0xE5D4)  # the KERNAL waits for a key of a typed line
RAM_TEST = (0xFD6E, 0xFD86)  # the KERNAL tries every byte of RAM and puts it back
GETIN_WAIT = 0xF142  # GETIN looks into the keyboard buffer
JMPS = {0x4C: "jmp", 0x6C: "jmp_ind", 0x60: "rts", 0x40: "rti", 0x20: "jsr"}
MANY = 400  # candidates after which a `jsr` is no longer noted (generated subroutines)
SPLITS = 4  # intervals kept per address before later ones close by are joined
NESTED = 4  # returns kept per stack slot
INLINE = 256  # bytes of arguments behind a `JSR` that its subroutine may return past
BUS = 0xDD00


@dataclass
class Candidate:
    step: int  # the transfer's own step: everything up to it ran before
    frame: int
    src: int
    dst: int
    how: str
    kind: str  # written, in_place
    rom: bool  # the transfer came out of the ROM
    run: tuple[int, int]  # the contiguous written run around the target (end exclusive)
    fresh: int  # bytes written since the stage before began
    sp: int
    code: str  # the first bytes at the target
    irq: int  # the interrupt handler installed at that moment
    files: int  # files loaded before it


class Scout(Beam):
    FIELDS = ("a", "x", "y", "sp", "pc", "steps", "halted", "port", "cia1_mask", "vic_irq",
              "b_due", "frame", "since", "answered", "in_irq", "irq_step", "collided",
              "collided_frame", "epoch", "epoch_frame", "mark")  # fmt: skip
    BYTES = ("ram", "io", "colour", "loaded", "side", "before", "need", "spent")
    ARRAYS = ("stamp", "first", "last", "seen", "by")

    def __init__(
        self,
        rom: dict[str, bytes],
        script: inputs.Script | None = None,
        cart: dict[int, bytes] | None = None,
        lines: tuple[int, int] = (1, 1),
    ) -> None:
        zero = bytes(4 * 0x10000)
        self.stamp, self.first, self.last, self.seen = (array("I", zero) for _ in range(4))
        self.by = array("I", zero)  # the instruction that wrote the byte (0: the file, the boot)
        self.before = bytearray(0x10000)  # the byte's value before that instruction wrote there
        self.need = bytearray(0x10000)  # used after `mark` as it was at `mark`
        # read by a later stage than the one that put it there: packed data, a mover's source. (A
        # decruncher also reads back what it has just unpacked: that is the program.)
        self.spent = bytearray(0x10000)
        self.mark = 0
        self.side = bytearray(0x10000)  # 1 the main line, 2 an interrupt
        self.old: dict[int, list[list[int]]] = {}  # address -> [stamp, first, last, side]
        self.cands: list[Candidate] = []
        self.since = 1  # the step the running stage began at
        self.epoch = 1  # the step the stage's last screen was answered at
        self.epoch_frame = 0  # ... and its frame
        self.answered = False  # the running stage's screen has been answered
        self.in_irq, self.irq_step = 0, 0
        self.new_code: deque[int] = deque(maxlen=4096)  # per frame: starts run for the first time
        self.new_bytes: deque[int] = deque(maxlen=4096)  # per frame: bytes new to the stage
        self.nc = self.nb = 0
        self.polls: dict[tuple[int, int, int], int] = {}  # (site, address, columns) -> last frame
        self.clears: set[int] = set()  # steps of transfers that leave no key waiting (`$C6`)
        # stack slot -> the returns pushed there and not taken, also once the subroutine has
        # pulled its own to read what is behind the `JSR` and called others from the same place
        self.calls: dict[int, list[int]] = {}
        self.drive = drv.Drive(None)
        self.traps = False
        super().__init__(rom, script, cart, lines)

    # ---- what the CPU does ----------------------------------------------------------------------

    def note_write(self, a: int, value: int | None) -> None:
        pass  # (`write` keeps its own)

    def read(self, addr: int) -> int:
        a = addr & 0xFFFF
        v = Timed.read(self, a)
        page = self.pages[a >> 12]
        if RAM_TEST[0] <= self.site < RAM_TEST[1] and self._ram_test():
            return v
        if page == "ram":
            self.seen[a] = self.steps
            if self.stamp[a] < self.since:
                self.spent[a] = 1
            if self.mark and self.stamp[a] <= self.mark:
                self.need[a] = 1
            if a in KEY_CELLS and not self.in_rom(self.site):
                self.polls[self.site, a, 0] = self.frame
        elif page == "io" and a & 0xFFFE == 0xDC00 and not self.in_rom(self.site):
            self.polls[self.site, a, self.io[0xC00]] = self.frame
        return v

    def write(self, addr: int, value: int) -> None:
        a = addr & 0xFFFF
        if a >> 12 == 0xD and self.pages[0xD] == "io":
            if a & 0xFF0F == BUS and not self.in_rom(self.site) and self.drive.box is not None:
                self._bus(value)
            Timed.write(self, a, value)
            return
        if RAM_TEST[0] <= self.site < RAM_TEST[1] and self._ram_test():
            Timed.write(self, a, value)
            return
        s = self.stamp[a]
        if s < self.epoch and a >= LOW:
            self.nb += 1
        if self.by[a] != self.site:
            self.before[a] = self.ram[a]
            self.by[a] = self.site
        if self.first[a]:
            self._retire(a)
        self.stamp[a] = self.steps
        self.spent[a] = 0
        if 0x100 <= a < 0x200 and self.ret_slots:
            self.ret_slots.pop(a, None)
            self.ret_slots.pop(a - 1, None)
        Timed.write(self, a, value)

    def _ram_test(self) -> bool:
        """The running code is the KERNAL's memory test, in the ROM or in a copy of it: what it
        reads is not used, and what it writes is what was there."""
        lo, hi = RAM_TEST
        rom = self.rom.get("kernal") or b""
        return self.mem[lo:hi] == rom[lo - 0xE000 : hi - 0xE000]

    def _bus(self, value: int) -> None:
        """A store that pulls the serial clock or data line outside the KERNAL."""
        if value & 0x38 & self.io[0xD02]:
            raise recorder._Stop("needs_drive", self.site, "drives the serial bus itself")

    def _retire(self, a: int) -> None:
        got = self.old.setdefault(a, [])
        iv = [self.stamp[a], self.first[a], self.last[a], self.side[a]]
        if len(got) >= SPLITS and iv[1] - got[-1][2] < 2 * FRAME:
            got[-1][2] = iv[2]  # (code rewritten over and over by the same program)
            got[-1][3] |= iv[3]
        else:
            got.append(iv)
        self.first[a] = self.last[a] = 0
        self.side[a] = 0

    # ---- the run --------------------------------------------------------------------------------

    def attach(self, box: disk.Container | None, data: bytes = b"",
               alone: bytes | None = None) -> None:  # fmt: skip
        self.drive = drv.Drive(box, data, alone)

    def _trap(self, pc: int) -> None:
        def status(bits: int) -> None:
            self.write(0x90, self.ram[0x90] | bits)

        try:
            self.a = self.drive.call(pc, self.a, status)
        except drv.NeedsDrive as exc:
            raise recorder._Stop("needs_drive", pc, str(exc)) from None
        self.flags["c"] = self.flags["i"] = 0
        lo = self.pull()
        self.pc = ((self.pull() << 8 | lo) + 1) & 0xFFFF

    def _check(self, pc: int, prev: int) -> None:
        if self.pages[pc >> 12] == "ram" and not self.loaded[pc] and self.stamp[pc]:
            return
        super()._check(pc, prev)

    def new_frame(self) -> None:
        self.new_code.append(self.nc)
        self.new_bytes.append(self.nb)
        self.nc = self.nb = 0
        self._tick()

    def go(self, until: int, stop: tuple[int, int] | None = None) -> tuple[str, int, str]:
        """Run to frame `until`, or to the first time the PC is `stop[0]` after `stop[1]` steps
        (`at`): (reason, pc, detail)."""
        prev, flags = self.pc, self.flags
        at, after = stop if stop is not None else (-1, 0)
        first, last, side = self.first, self.last, self.side
        try:
            while True:
                n = self.steps
                if self.wrapped:
                    self.wrapped = False
                    self.frame += 1
                    self.new_frame()
                    if self.frame >= until:
                        return "frames", self.pc, ""
                if not flags["i"] and self.raised():
                    sp0, back = self.sp, self.pc
                    self.irq()
                    self.ret_slots[0x100 + (sp0 - 1 & 0xFF)] = back
                    self.in_irq, self.irq_step = self.in_irq + 1, n
                pc = self.pc
                if pc == at and n >= after:
                    return "at", pc, ""
                if self.pages[pc >> 12] != "ram" or not (self.loaded[pc] or self.stamp[pc]):
                    self._check(pc, prev)
                rom = self.pages[pc >> 12] in ROM_AREAS
                if rom:
                    if pc in drv.TRAPS and pc >= 0xE000:
                        self._trap(pc)
                        self.steps += 1
                        self._spend(40)
                        continue
                    if LINE_WAIT[0] <= pc <= LINE_WAIT[1] or pc == GETIN_WAIT:
                        self.polls[pc, 0xC6, 0] = self.frame
                else:
                    if not first[pc]:
                        first[pc] = n + 1
                        self.nc += 1
                    last[pc] = n + 1
                    if self.mark and self.stamp[pc] <= self.mark:
                        self.need[pc] = self.need[pc + 1 & 0xFFFF] = self.need[pc + 2 & 0xFFFF] = 1
                    if self.in_irq and n - self.irq_step > 2 * FRAME:
                        self.in_irq = 0  # (a handler that never returned is the main line)
                    side[pc] |= 2 if self.in_irq else 1
                self.site = prev = pc
                op, sp0 = self.mem[pc], self.sp
                self.step()
                if self.halted:
                    return "jam", pc, f"opcode ${op:02X}"
                self._spend(CYCLES[op] + (op & 0x1F == 0x10 and self.pc != pc + 2))
                how = JMPS.get(op)
                if how is not None:
                    self._handed(pc, how, sp0, rom)
                elif op == 0x9A:
                    self.in_irq = 0
        except recorder._Stop as got:
            return got.reason, got.pc, got.detail

    def _handed(self, pc: int, how: str, sp0: int, rom: bool) -> None:
        dst = self.pc
        if self.steps in self.clears:
            self.ram[0xC6] = self.mem[0xC6] = 0
        if how == "jsr":
            slot = 0x100 + (sp0 - 1 & 0xFF)
            self.ret_slots[slot] = pc + 3 & 0xFFFF
            self.calls[slot] = [*self.calls.get(slot, [])[1 - NESTED :], pc + 3 & 0xFFFF]
        elif how in ("rts", "rti"):
            if how == "rti" and self.in_irq:
                self.in_irq -= 1
            slot = 0x100 + (sp0 + (1 if how == "rts" else 2) & 0xFF)
            called = self.calls.get(slot) or []
            if called and called[-1] == dst:
                called.pop()
            if self.ret_slots.pop(slot, None) == dst:
                return
            if how == "rts" and any(back < dst <= back + INLINE for back in called):
                return  # (a subroutine returning past the text or values behind its `JSR`)
        if self.first[dst] or self.pages[dst >> 12] != "ram" or dst < 2:
            return
        if rom and self.in_irq:
            return  # (an interrupt reaching its handler through the KERNAL)
        if self.stamp[dst] >= self.since:
            if how == "jsr" and len(self.cands) > MANY:
                return
            kind = "written"
        elif (self.answered and how != "jsr") or (rom and how in ("jmp_ind", "rts")):
            kind = "in_place"
        else:
            return
        run = self.run_of(dst)
        fresh = sum(1 for t in self.stamp if t >= self.since) if kind == "written" else 0
        self.cands.append(Candidate(
            self.steps, self.frame, pc, dst, how, kind, rom, run, fresh, self.sp,
            bytes(self.ram[dst : dst + 16]).hex(), self.handler(), len(self.drive.files),
        ))  # fmt: skip
        if kind == "written":
            self.since = self.epoch = self.steps + 1
            self.epoch_frame = self.frame
            self.answered = False

    def handler(self) -> int:
        """Where an interrupt goes now: `$FFFE` with the KERNAL out, else `$0314`."""
        at = 0x0314 if self.pages[0xF] != "ram" else 0xFFFE
        return self.ram[at] | self.ram[at + 1] << 8

    def run_of(self, a: int) -> tuple[int, int]:
        """The contiguous run of bytes around `a` that hold something: written, or the file's."""
        w = bool(self.stamp[a])
        s = e = a
        while s > 2 and bool(self.stamp[s - 1]) == w and (w or self.loaded[s - 1]):
            s -= 1
        while e < 0xFFFF and bool(self.stamp[e + 1]) == w and (w or self.loaded[e + 1]):
            e += 1
        return s, e + 1

    def answer(self) -> None:
        """The running stage's screen is answered here: what follows may be the next stage."""
        self.answered = True
        self.epoch, self.epoch_frame = self.steps + 1, self.frame
        self.new_code.clear()
        self.new_bytes.clear()

    # ---- the whole run --------------------------------------------------------------------------

    def intervals(self) -> list[tuple[int, int, int, int, int]]:
        """(first, last, stamp, address, side) of every start that ran, by first step."""
        out = [(f, la, s, a, sd) for a, got in self.old.items() for s, f, la, sd in got]
        for a, f in enumerate(self.first):
            if f:
                out.append((f, self.last[a], self.stamp[a], a, self.side[a]))
        return sorted(out)

    def handovers(self) -> list[Candidate]:
        """The candidates no main-line instruction survives, in order."""
        firsts, ends, top = [], [], 0
        for f, la, _s, _a, sd in self.intervals():
            if sd & 1:
                top = max(top, la)
                firsts.append(f)
                ends.append(top)
        out = []
        for c in self.cands:
            i = bisect.bisect_right(firsts, c.step)
            if i and ends[i - 1] <= c.step and not self._returned(c):
                out.append(c)
        return out

    def _returned(self, c: Candidate) -> bool:
        """A `jsr` whose caller went on: a call from set-up code that runs once, no hand-over."""
        a = c.src + 3 & 0xFFFF
        return c.how == "jsr" and self.first[a] > c.step and self.stamp[a] <= c.step

    # ---- saving ---------------------------------------------------------------------------------

    def state(self) -> dict[str, Any]:
        def pack(b: bytes) -> str:
            return base64.b64encode(zlib.compress(b, 1)).decode()

        return {
            **{k: getattr(self, k) for k in self.FIELDS},
            "flags": dict(self.flags),
            "icr": sorted(self.icr.items()),
            "bytes": {k: pack(bytes(getattr(self, k))) for k in self.BYTES},
            "arrays": {k: pack(getattr(self, k).tobytes()) for k in self.ARRAYS},
            "old": sorted(self.old.items()),
            "cands": [asdict(c) for c in self.cands],
            "new": [list(self.new_code), list(self.new_bytes), self.nc, self.nb],
            "polls": [[*k, v] for k, v in self.polls.items()],
            "ret_slots": sorted(self.ret_slots.items()),
            "calls": sorted(self.calls.items()),
            "drive": self.drive.state(),
            "beam": self.beam_state(),
        }

    def restore(self, s: dict[str, Any]) -> None:
        """The machine as `state` saved it (the ROMs, the disk and the player stay)."""

        def unpack(t: str) -> bytes:
            return zlib.decompress(base64.b64decode(t))

        for k in self.FIELDS:
            setattr(self, k, s[k])
        self.flags.update(s["flags"])
        self.icr = dict(s["icr"])
        for k in self.BYTES:
            getattr(self, k)[:] = unpack(s["bytes"][k])
        for k in self.ARRAYS:
            setattr(self, k, array("I", unpack(s["arrays"][k])))
        self.old = {int(a): [list(iv) for iv in got] for a, got in s["old"]}
        self.cands = [Candidate(**{**c, "run": tuple(c["run"])}) for c in s["cands"]]
        self.new_code, self.new_bytes = (deque(v, maxlen=4096) for v in s["new"][:2])
        self.nc, self.nb = s["new"][2:]
        self.polls = {(a, b, c): f for a, b, c, f in s["polls"]}
        self.ret_slots = dict(s["ret_slots"])
        self.calls = {k: list(v) for k, v in s["calls"]}
        self.drive.restore(s["drive"])
        self.beam_restore(s["beam"])
        self._view()

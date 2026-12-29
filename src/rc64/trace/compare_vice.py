"""The behaviour comparison on the VICE recorder: two emulator runs, one after the other, with
the same input script, and the state of each fetched through the binary monitor.

Only a user's `rc64 verify --run --backend vice` gets here with a real emulator (`session`
goes through `capture.Session`, the one place a process is started); the tests hand `run` a
fake monitor instead.

**One run.** The program is brought to its first instruction as the VICE recorder does
(`capture.start`: a snapshot by undump, a PRG by autostart to its `SYS`, a cartridge by reset).
A snapshot build then runs its launcher to the **handover**: an exec checkpoint on the
snapshot's PC, and the stop counts when the stack pointer is the snapshot's and the last
instruction in the CPU history is an `RTI`. The checkpoint is set after one instruction has
run, since the launcher starts at `$080D` and the snapshot's PC may be that very address
(an assumption to confirm on a live run: a checkpoint on the address the emulator stands on).
A stop there that is not the handover (the launcher's own code at that address) is stepped
over and the checkpoint set again, which is slow when the snapshot's PC lies inside one of the
launcher's loops; `HANDOVER_SECONDS` bounds it.
At the handover the registers and the launcher's unrestored cells are fetched. The frames are
then run by `capture.Capture` (counted instructions, the CPU history read back with no hole,
the script applied at its frames), folded by `WatchFold`: the trace fold with a `Watch`, so
every written cell has its last writer and whether that stored a timing read, exactly as on
the machine recorder. At frame N the RAM (the `ram` bank), the chip registers (the `io` bank)
and the CPU registers are fetched. The emulator may stand one instruction past the frame's
end; that instruction's writes have no writer here.

**What is compared** is what `rc64.trace.compare.diff` compares, with one difference: a real
chip gives back only what reads back, so a chip register is compared on the bits the KB says
read back what was written (`kbdata.readback`); colour RAM on its four bits. The raster
counter, the timers, the interrupt latches and the SID are therefore not compared here.

**The phase**. The launcher restores no raster position or timer phase, so
at the handover the build's machine is saved (`dump`) and put into the original snapshot
(`vsf.graft`: its RAM, `$00`/`$01`, CPU registers and colour RAM; the chips' state, their clocks
and pending interrupts the original's) and loaded: the frames compared start in the same phase
on both sides, as the machine recorder sets the build's clock to the original's. The chip cells
that read back are first compared as the build's dump and the original snapshot hold them; one
the launcher did not restore is `behaviour` "at the handover".

**Power-on**. A cartridge's two runs start from a power cycle with VICE's RAM
pattern free of random bits and the machine recorder's registers at the reset vector's target
(`capture.start`), so the RAM nobody writes and the registers there are the same on both.
Input is held in the machine on both sides alike (`send.py`).
"""

from __future__ import annotations

import contextlib
import tempfile
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from rc64 import kbdata
from rc64.analyze.state import banking
from rc64.load import crt, vsf
from rc64.trace import inputs
from rc64.trace.compare import IO, CompareError, State, Watch, io_key
from rc64.trace.vice import capture, history
from rc64.trace.vice.monitor import (
    HISTORY_REGS,
    JAM,
    STOPPED,
    Item,
    Monitor,
    MonitorError,
    MonitorTimeout,
)

HANDOVER_SECONDS = 60.0  # (in warp the 200 frames of the machine recorder's limit take one)
Opener = Callable[[Path | None], contextlib.AbstractContextManager[Monitor]]


@contextlib.contextmanager
def session(cart: Path | None) -> Iterator[Monitor]:
    """Start the emulator (a cartridge attached, if one is given) and connect its monitor."""
    try:
        exe = capture.find()
    except capture.CaptureError as exc:
        raise CompareError("no_emulator", str(exc)) from exc
    port = capture.free_port()
    with capture.Session(capture.command_line(exe, port, cart), port) as mon:
        yield mon


class WatchFold(history.ViceFold):
    """The VICE fold, also keeping each cell's last writer and the unrestored cells read
    before anything wrote them."""

    def __init__(
        self,
        memory: bytes,
        script: inputs.Script | None,
        frames: int,
        cycles: int,
        unrestored: list[int],
    ) -> None:
        super().__init__(memory, script, frames, cycles)
        self.watch = Watch()
        self.guard = bytearray(0x10000)
        for a in unrestored:
            self.guard[a] = 1
        self.first_read: set[int] = set()
        self._cur: Item | None = None

    def _one(self, cur: Item, nxt: Item | None) -> None:
        self._cur = cur
        super()._one(cur, nxt)

    def note_exec(self, pc: int, n: int, state: tuple[int | None, ...]) -> None:
        super().note_exec(pc, n, state)
        cur = self._cur
        assert cur is not None
        ins = self._decoded[pc, cur[6]]
        self.watch.begin(pc, ins.info.mnemonic)
        if self.guard[pc]:
            self.first_read.add(pc)
        io = self.io_visible()
        for a in history.effects(ins, cur[2], cur[3], cur[4], cur[5], self.peek)[0]:
            if 0xD000 <= a < 0xE000:
                if io:
                    self.watch.read(io_key(a))
            elif self.guard[a]:
                self.first_read.add(a)

    def note_write(self, a: int, value: int | None) -> None:
        if 0xD000 <= a < 0xE000 and self.io_visible():
            self.watch.write(io_key(a))
        else:
            self.guard[a] = 0
            self.watch.write(a)
        super().note_write(a, value)

    def settle(self, *args: Any) -> None:
        super().settle(*args)
        self.watch.interrupt()  # (what is written before the next instruction is an entry)


def irq_entry(snap: vsf.Snapshot) -> int:
    """Where an interrupt taken at the snapshot's PC enters: the KERNAL's `$FF48` with the
    KERNAL in, else the RAM vector at `$FFFE`."""
    if snap.effective_port & 2:
        return 0xFF48
    return snap.ram[0xFFFE] | snap.ram[0xFFFF] << 8


def _handover(mon: Monitor, ids: dict[str, int], pc: int, sp: int, irq: int | None = None) -> None:
    """Let the launcher run until its `RTI` lands on `pc` with the stack pointer `sp`. With
    `irq` (where an interrupt enters, `irq_entry`), an interrupt the CPU takes straight after
    that `RTI` (one that came due while the launcher ran with interrupts off) also stops it,
    at its entry: no instruction at `pc` runs first, so the checkpoint there would see the
    handler's own `RTI` instead. The registers are then set back to the handover (PC, SP and
    the status the interrupt pushed), as they were when the `RTI` ended."""
    hist = {n: ids[n] for n in HISTORY_REGS}
    why = f"no RTI to ${pc:04X} with SP ${sp:02X} in {HANDOVER_SECONDS:g} s"
    deadline = time.monotonic() + HANDOVER_SECONDS
    entry = None
    try:
        mon.advance(1)
        mon.wait_event((STOPPED,), 60.0)
        if irq is not None and irq != pc:
            entry = mon.checkpoint_exec(irq, temporary=False)
        armed = False
        while True:
            if not armed:
                at = mon.checkpoint_exec(pc)
                armed = True
            mon.exit()
            left = deadline - time.monotonic()
            if left <= 0:
                raise MonitorTimeout("")
            ev = mon.wait_event((STOPPED, JAM), left)
            if ev.type == JAM:
                raise CompareError(
                    "launcher_never_handed_over", f"the launcher jammed at ${ev.pc:04X}"
                )
            last = history.ordered(mon.history(1, hist))
            after_rti = bool(last) and last[-1][6][:1] == b"\x40"
            if ev.pc == irq and ev.pc != pc:
                if after_rti and mon.registers().get(ids["SP"]) == sp - 3 & 0xFF:
                    pushed = mon.memory_get(
                        0x100 + (sp - 2 & 0xFF), 0x100 + (sp - 2 & 0xFF), _ram(mon)
                    )
                    with contextlib.suppress(MonitorError):
                        mon.checkpoint_delete(at)  # (the one on `pc` was not hit)
                    mon.registers_set({ids["PC"]: pc, ids["SP"]: sp, ids["FL"]: pushed[0] & 0xEF})
                    return
                continue  # (an interrupt elsewhere: the checkpoint on `pc` still stands)
            if ev.pc != pc:
                continue  # (another stop on the way: the checkpoint still stands)
            armed = False  # (a temporary checkpoint is gone once it is hit)
            if mon.registers().get(ids["SP"]) == sp and after_rti:
                return
            # the launcher's own code passing over this address: step off it before the
            # checkpoint is set again, or the emulator would stop where it stands
            mon.advance(1)
            mon.wait_event((STOPPED,), 60.0)
    except MonitorTimeout as exc:
        raise CompareError("launcher_never_handed_over", why) from exc
    finally:
        if entry is not None:
            with contextlib.suppress(MonitorError):
                mon.checkpoint_delete(entry)


def _ram(mon: Monitor) -> int:
    bank = mon.banks_available().get("ram")
    if bank is None:
        raise CompareError("no_bank", "the monitor names no memory bank ram")
    return bank


CHIP_CELLS = (*range(0xD000, 0xD02F), *range(0xDC00, 0xDC10), *range(0xDD00, 0xDD10))


def _readback(io: Callable[[int], int]) -> dict[int, int]:
    """The VIC-II and CIA cells that read back (`kbdata.readback`), on those bits."""
    regs: dict[int, int] = {}
    for a in CHIP_CELLS:
        rb = kbdata.readback(a)
        if rb is None:
            continue
        mask = rb.written
        for bits, _ddr in rb.ports:
            mask |= bits
        if mask:
            regs[IO | a] = io(a) & mask
    return regs


def chips(snap: vsf.Snapshot) -> dict[int, int]:
    """The chip cells that read back as a snapshot holds them (its VIC-II and CIA modules)."""
    tables = ((0xD000, snap.vic), (0xDC00, snap.cia1[:16]), (0xDD00, snap.cia2[:16]))

    def io(a: int) -> int:
        for base, regs in tables:
            if base <= a < base + len(regs):
                return regs[a - base]
        return 0

    return _readback(io)


def fetch(mon: Monitor, ids: dict[str, int]) -> tuple[bytes, tuple[int, int], dict[int, int], int]:
    """(RAM, `$00/$01`, the chip cells that read back, PC) of the stopped emulator."""
    banks = mon.banks_available()
    missing = [b for b in ("ram", "io") if b not in banks]
    if missing:
        raise CompareError("no_bank", f"the monitor names no memory bank {', '.join(missing)}")
    ram = mon.memory_get(0, 0x7FFF, banks["ram"]) + mon.memory_get(0x8000, 0xFFFF, banks["ram"])
    io = mon.memory_get(0xD000, 0xDFFF, banks["io"])
    port = mon.memory_get(0, 1)
    regs = _readback(lambda a: io[a - 0xD000])
    for a in range(0xD800, 0xDC00):
        regs[IO | a] = io[a - 0xD000] & 0x0F
    return ram, (port[0], port[1]), regs, mon.registers()[ids["PC"]]


def _graft(mon: Monitor, base: bytes) -> dict[int, int]:
    """At the handover: the build's machine (VICE's dump) put into the original snapshot
    `base` (its RAM, `$00`/`$01`, CPU registers and colour RAM; the chips, their clocks and
    pending interrupts stay the original's, `vsf.graft`) and loaded, so the frames compared
    start in the original's raster position and timer phase. The build's chip
    cells at the handover, as its dump holds them."""
    with tempfile.TemporaryDirectory(prefix="rc64-graft-") as tmp:
        saved, grafted = Path(tmp) / "build.vsf", Path(tmp) / "graft.vsf"
        mon.dump(str(saved))
        try:
            got = vsf.parse(saved.read_bytes())
            full = vsf.complete(base)
            port = (got.port_data, got.port_dir)
            grafted.write_bytes(vsf.graft(full, got.ram, got.cpu, port, got.colour))
        except vsf.SnapshotError as exc:
            raise CompareError("vice_run", f"the handover's machine: {exc}") from exc
        mon.undump(str(grafted))
    return chips(got)


def side(
    mon: Monitor,
    fmt: str,
    path: Path,
    data: bytes,
    handover: tuple[int, int] | None,
    frames: int,
    script: inputs.Script | None,
    unrestored: list[int],
    cycles: int = capture.CYCLES,
    base: bytes | None = None,
    step: int | None = None,
) -> State:
    """One run on the emulator behind `mon`: start `path`, reach the handover (a snapshot
    build's `(pc, sp)`, its machine then grafted into the original snapshot `base`), run the
    frames, fetch the state. `step`: at most so many instructions between two polls."""
    io0: dict[int, int] = {}
    try:
        capture.start(mon, fmt, path, data)
        ids = mon.registers_available()
        need = [n for n in (*HISTORY_REGS, "FL") if n not in ids]
        if need:
            raise CompareError("no_register", f"the monitor names no register {', '.join(need)}")
        if handover is not None:
            irq = irq_entry(vsf.parse(base)) if base is not None else None
            _handover(mon, ids, *handover, irq)
            if base is not None:
                io0 = _graft(mon, base)
        got = mon.registers()
        names = (("a", "A"), ("x", "X"), ("y", "Y"), ("sp", "SP"))
        cpu0 = {k: got[ids[n]] & 0xFF for k, n in names}
        cpu0["p"] = got[ids["FL"]] & 0xCF
        ram0: dict[int, int] = {}
        if unrestored:
            banks = mon.banks_available()
            bank = banks.get("ram", 0)
            lo, hi = min(unrestored), max(unrestored)
            cells = mon.memory_get(lo, hi, bank)
            ram0 = {a: cells[a - lo] for a in unrestored}
        cap = capture.Capture(mon, script, frames, cycles)
        cap.step = min(cap.step, step or cap.step)
        fold = WatchFold(cap.memory(), script, frames, cycles, unrestored)
        fold.clock0 = cap.fold.clock0  # (the clock after the last instruction before the run)
        cap.fold = fold
        reason, at = cap.run_frames(frames)
        fold.flush()
        ram, port, regs, pc = fetch(mon, ids)
    except (capture.CaptureError, history.HistoryError) as exc:
        raise CompareError("vice_run", str(exc)) from exc
    except MonitorError as exc:
        raise CompareError("vice_run", f"the binary monitor: {exc}") from exc
    stop = (reason, at if reason != "frames" else pc, "")
    return State(
        ram,
        port,
        regs,
        pc,
        cpu0,
        stop,
        min(fold.frame, frames),
        dict(fold.watch.last),
        set(fold.first_read),
        ram0,
        io0,
    )


def run_vice(
    original: Path,
    fmt: str,
    build: Path,
    frames: int,
    script: inputs.Script | None = None,
    unrestored: list[int] | None = None,
    open_: Opener = session,
    cycles: int = capture.CYCLES,
) -> tuple[State, State, dict[str, Any]]:
    """Both sides on the emulator, the original first: (its state, the build's, the handover).
    `open_(cart)` gives the monitor of a fresh emulator, closed when its run is done."""
    if frames < 1:
        raise CompareError("bad_frames", "a comparison is at least one frame")
    cells = sorted(unrestored or [])
    data, built = original.read_bytes(), build.read_bytes()
    if fmt == "vsf":
        try:
            cpu = vsf.parse(data).cpu
        except vsf.SnapshotError as exc:
            raise CompareError("bad_input", str(exc)) from exc
        banking.set_lines(1, 1)
        with open_(None) as mon:
            o = side(mon, "vsf", original.resolve(), data, None, frames, script, cells, cycles)
        o.io0 = chips(vsf.parse(data))
        with open_(None) as mon:
            hand = (cpu["pc"], cpu["sp"])
            b = side(mon, "prg", build.resolve(), built, hand, frames, script, cells, cycles, data)
        return o, b, {"pc": f"${cpu['pc']:04X}", "sp": f"${cpu['sp']:02X}"}
    if fmt != "crt":
        raise CompareError(
            "bad_input", f"the comparison runs snapshot and cartridge inputs, not {fmt}"
        )
    try:
        cart, _chips = crt.parse_crt(data)
    except crt.CartError as exc:
        raise CompareError("bad_input", str(exc)) from exc
    banking.set_lines(int(cart["game"]), int(cart["exrom"]))
    states = []
    for path, body in ((original, data), (build, built)):
        with open_(path) as mon:
            states.append(side(mon, "crt", path.resolve(), body, None, frames, script, [], cycles))
    o, b = states
    return o, b, {"pc": "reset", "sp": "$FF"}

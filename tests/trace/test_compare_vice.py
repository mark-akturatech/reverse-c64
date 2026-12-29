"""The behaviour comparison's VICE path against a fake monitor: the handover on a
checkpoint, memory and registers fetched at the handover and at frame N, last writers from
the CPU history. `FakeEmulator` answers the monitor's commands from rc64's own timed machine;
no emulator is started (the trap below refuses one)."""

from __future__ import annotations

import contextlib
import struct
from collections.abc import Iterator
from pathlib import Path

import pytest
from comparehelp import copy, relaunch, rom, snapshot
from emulator_trap import no_emulator  # noqa: F401
from fake_monitor import REG_IDS, FakeMonitor, event, history_body, names_body, pc_body, regs_body
from fake_monitor import reply as answer

from conftest import needs_kickass
from rc64 import verify_run
from rc64.load import vsf
from rc64.store import schema
from rc64.trace import compare, compare_vice
from rc64.trace.compare_machine import Side
from rc64.trace.timed import FRAME
from rc64.trace.vice import monitor as m
from rc64.trace.vice.monitor import Monitor

pytestmark = needs_kickass
STEP_CYCLES = 3
CYCLES = FRAME * STEP_CYCLES  # a frame of the fake's clock is a frame of the timed machine
BANKS = {"default": 0, "ram": 1, "io": 2}


class FakeEmulator:
    """An emulator's answers from a live timed machine: undump and autostart load it, exit
    runs it to a checkpoint, advance steps it, and every instruction run joins the history.
    Its frame interrupt comes every `FRAME` instructions from the load, launcher included, so
    a build's interrupts fall elsewhere in its frames than the original's: nothing is aligned,
    as on the real thing."""

    def __init__(self) -> None:
        self.side: Side | None = None
        self.items: list[tuple[dict[int, int], int, bytes]] = []
        self.checkpoints: dict[int, bool] = {}  # address -> temporary
        self.commands: list[int] = []
        self.pending = False
        self.raised = 0  # (the step a frame's interrupt came due at)
        self.dumps = 0

    @property
    def s(self) -> Side:
        assert self.side is not None, "nothing loaded"
        return self.side

    def _regs(self) -> dict[int, int]:
        s = self.s
        return {0: s.a, 1: s.x, 2: s.y, 3: s.pc, 4: s.sp, 5: s.p}

    def _step(self) -> None:
        s = self.s
        if self._due():
            return  # (an exec checkpoint on the entry stops here, as on VICE)
        raw = bytes(s.mem[s.pc + i & 0xFFFF] for i in range(3))
        self.items.append((self._regs(), len(self.items) * STEP_CYCLES, raw))
        s.step()

    def _due(self) -> bool:
        """Take an interrupt that is due, as the CPU does before its next instruction."""
        s = self.s
        if s.steps and s.steps % FRAME == 0 and s.steps != self.raised:
            self.pending, self.raised = True, s.steps
        if self.pending and not s.flags["i"]:
            self.pending = False
            s.irq()
            return True
        return False

    def _stopped(self) -> list[object]:
        return [event(0x31, regs_body(self._regs())), event(m.STOPPED, pc_body(self.s.pc))]

    def _snapshot(self) -> bytes:
        """The machine as VICE's dump would save it (`vsf.build`'s modules)."""
        s = self.s
        io = s.io
        cpu = {"a": s.a, "x": s.x, "y": s.y, "sp": s.sp, "pc": s.pc, "p": s.p}
        cias = [bytes(io[b : b + 16]) + bytes(io[b + 4 : b + 8]) for b in (0xC00, 0xD00)]
        return vsf.build(bytes(s.ram), cpu, (s.ram[1], s.ram[0]), bytes(io[:64]), cias[1],
                         cias[0], None, bytes(s.colour))  # fmt: skip

    def _memory(self, start: int, end: int, bank: int) -> bytes:
        s = self.s
        if bank == BANKS["ram"]:
            src = bytes(s.ram)
        elif bank == BANKS["io"]:
            src = bytes(0xD000) + bytes(s.io[:0x800]) + bytes(s.colour) + bytes(s.io[0xC00:])
            src += bytes(0x2000)
        else:
            src = bytes(s.ram[:2]) + bytes(s.mem[2:])
        return src[start : end + 1]

    def __call__(self, ctype: int, body: bytes) -> list[object]:
        self.commands.append(ctype)
        if ctype == m.REGISTERS_AVAILABLE:
            return [answer(ctype, names_body(REG_IDS))]
        if ctype == m.BANKS_AVAILABLE:
            out = struct.pack("<H", len(BANKS))
            for name, bank in BANKS.items():
                raw = name.encode()
                out += bytes([3 + len(raw)]) + struct.pack("<H", bank) + bytes([len(raw)]) + raw
            return [answer(ctype, out)]
        if ctype == m.UNDUMP:
            self.side = Side(rom())
            self.side.load_original(Path(body[1:].decode()).read_bytes(), [])
            return [answer(ctype, pc_body(self.side.pc))]
        if ctype == m.DUMP:
            Path(body[3 : 3 + body[2]].decode()).write_bytes(self._snapshot())
            self.dumps += 1
            return [answer(ctype)]
        if ctype == m.AUTOSTART:
            self.side = Side(rom())
            self.side.load_prg(Path(body[4:].decode()).read_bytes())
            return [answer(ctype)]
        if ctype == m.CHECKPOINT_SET:
            (addr,) = struct.unpack_from("<H", body, 0)
            self.checkpoints[addr] = bool(body[7])
            return [answer(m.CHECKPOINT_INFO, struct.pack("<I", len(self.checkpoints)))]
        if ctype == m.EXIT:
            resumed = [answer(ctype), event(m.RESUMED, pc_body(self.s.pc))]
            for _ in range(2_000_000):
                self._due()
                if self.s.pc in self.checkpoints:
                    if self.checkpoints[self.s.pc]:
                        del self.checkpoints[self.s.pc]
                    return [*resumed, *self._stopped()]
                self._step()
            return resumed  # (never stops: the client times out)
        if ctype == m.ADVANCE:
            (count,) = struct.unpack_from("<H", body, 1)
            for _ in range(count):
                self._step()
            return [answer(ctype), *self._stopped()]
        if ctype == m.REGISTERS_GET:
            return [answer(ctype, regs_body(self._regs()))]
        if ctype == m.REGISTERS_SET:
            (n,) = struct.unpack_from("<H", body, 1)
            names = {0: "a", 1: "x", 2: "y", 3: "pc", 4: "sp", 5: "p"}
            for i in range(n):
                _size, rid, value = struct.unpack_from("<BBH", body, 3 + 4 * i)
                setattr(self.s, names[rid], value)
            return [answer(m.REGISTERS_GET, regs_body(self._regs()))]
        if ctype == m.MEM_GET:
            _fx, start, end, _ms, bank = struct.unpack("<BHHBH", body)
            data = self._memory(start, end, bank)
            return [answer(ctype, struct.pack("<H", len(data)) + data)]
        if ctype == m.CPU_HISTORY:
            (count,) = struct.unpack_from("<I", body, 1)
            return [answer(ctype, history_body(self.items[-count:] if count else []))]
        if ctype == m.RESOURCE_GET:
            return [answer(ctype, b"\x01\x04" + struct.pack("<i", 1 << 20))]
        if ctype in (m.RESOURCE_SET, m.JOYPORT_SET, m.KEYBOARD_FEED, m.QUIT):
            return [answer(ctype)]
        return [answer(0, b"", 0x83)]


class LateInterrupt(FakeEmulator):
    """An interrupt comes due while a build's launcher runs with interrupts off, so the CPU
    takes it straight after the launcher's `RTI`, before any instruction at the handover."""

    def __init__(self) -> None:
        super().__init__()
        self.launcher = False

    def _step(self) -> None:
        s = self.s
        if self.launcher and s.mem[s.pc] == 0x40 and s.pc < 0x200:  # (the trampoline's RTI)
            self.pending, self.launcher = True, False
        super()._step()

    def __call__(self, ctype: int, body: bytes) -> list[object]:
        self.launcher = self.launcher or ctype == m.AUTOSTART
        return super().__call__(ctype, body)


class Emulators:
    """`open_` for `run_vice`: a fresh fake emulator and monitor per run."""

    def __init__(self, kind: type[FakeEmulator] = FakeEmulator) -> None:
        self.runs: list[FakeEmulator] = []
        self.errors: list[str] = []
        self.kind = kind

    @contextlib.contextmanager
    def __call__(self, cart: Path | None) -> Iterator[Monitor]:
        assert cart is None
        emu = self.kind()
        self.runs.append(emu)
        with FakeMonitor(handler=emu) as fake:
            yield fake.connect(timeout=30.0)
            self.errors += fake.errors


def _states(
    name: str,
    label: str,
    frames: int,
    build: Path | None = None,
    kind: type[FakeEmulator] = FakeEmulator,
) -> tuple[compare.State, compare.State, Emulators, compare.Built]:
    s = snapshot(name, label)
    b = compare.built(s.ws, "restore")
    emus = Emulators(kind)
    o, bs, hand = compare_vice.run_vice(
        s.ws.input_path, "vsf", build or b.path, frames, None, b.clobbered, emus, CYCLES
    )
    assert emus.errors == [] and hand == {"pc": f"${s.sym(label):04X}", "sp": "$F6"}
    return o, bs, emus, b


def test_two_runs_are_fetched_and_compared_through_the_monitor() -> None:
    o, b, emus, built = _states("cmp_raster", "loop", 3)
    s = snapshot("cmp_raster", "loop")
    orig, build = emus.runs
    # the original by undump, the build by autostart and a checkpoint on the snapshot's PC
    assert m.UNDUMP in orig.commands and m.CHECKPOINT_SET not in orig.commands
    assert m.AUTOSTART in build.commands and build.commands.count(m.CHECKPOINT_SET) >= 2
    assert o.cpu0 == b.cpu0 and o.cpu0["sp"] == 0xF6
    assert (o.frames, b.frames, o.stop[0], b.stop[0]) == (3, 3, "frames", "frames")
    assert o.ram0.keys() == b.ram0.keys() == set(built.clobbered)
    diffs, compared, skipped = compare.diff(o, b, built.keep, built.clobbered, lambda pc: "r")
    # the build's machine at the handover was grafted into the original snapshot (one dump,
    # a second undump), so both ran from the same raster position: the raster line read at
    # the end is the same too (vice-verify D2; it was a `timing` difference before)
    assert (build.dumps, build.commands.count(m.UNDUMP), orig.dumps) == (1, 1, 0)
    assert diffs == []
    assert o.ram[s.sym("seed")] == b.ram[s.sym("seed")]
    assert o.ram[s.sym("turns")] == b.ram[s.sym("turns")] > 0
    assert o.io0 == b.io0 and compare.IO | 0xD020 in o.io0
    assert skipped and compared["colour"] == 1024 and compared["screen"] == 1000
    # only what reads back is compared on a real chip: no raster counter, timer or SID
    keys = {k - compare.IO for k in o.regs}
    assert 0xD020 in keys and 0xD011 in keys and 0xDC0E in keys
    assert not keys & {0xD012, 0xD019, 0xDC04, 0xDC0D, 0xD418}


def test_an_interrupt_straight_after_the_launchers_rti_is_the_handover() -> None:
    """The CPU takes an interrupt that came due in the launcher before the first instruction
    at the snapshot's PC: the handover is caught at the interrupt's entry and the registers set
    back to the RTI's end, so the handler does not run before the frames compared."""
    o, b, emus, built = _states("cmp_irq", "loop", 3, kind=LateInterrupt)
    build = emus.runs[1]
    assert isinstance(build, LateInterrupt) and not build.launcher  # (its interrupt came)
    assert build.commands.count(m.REGISTERS_SET) == 1
    assert o.cpu0 == b.cpu0
    diffs, _c, _s = compare.diff(o, b, built.keep, built.clobbered, lambda pc: "r")
    assert diffs == []
    s = snapshot("cmp_irq", "loop")
    assert o.ram[s.sym("entries")] == b.ram[s.sym("entries")] > 0


def test_a_register_the_launcher_leaves_out_shows_through_the_monitor(tmp_path: Path) -> None:
    s = snapshot("cmp_raster", "loop")

    def change(restore: dict[str, list[int]]) -> None:
        restore["vic"] = [*restore["vic"][:0x20], 0x02, *restore["vic"][0x21:]]  # the border

    prg, _clobbered = relaunch(s.ws, tmp_path, change)
    (tmp_path / "restore.prg").write_bytes(prg)
    o, b, _emus, built = _states("cmp_raster", "loop", 2, tmp_path / "restore.prg")
    diffs, _c, _s = compare.diff(o, b, built.keep, built.clobbered, lambda pc: "r")
    border = [d for d in diffs if d.cell == "$D020"]
    # (the original's chips run on from the handover, so it shows as the build's dump has it)
    assert [(d.cls, d.build, d.writer_build, d.note) for d in border] == [
        ("behaviour", "$02", None, "at the handover: the launcher did not restore it")
    ]


def test_a_launcher_that_never_hands_over_times_out_by_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from programs import assemble  # noqa: PLC0415

    s = snapshot("cmp_raster", "loop")
    other = tmp_path / "other.prg"
    other.write_bytes(assemble("cmp_run"))  # (never returns to the snapshot's PC)
    monkeypatch.setattr(compare_vice, "HANDOVER_SECONDS", 0.5)
    with pytest.raises(compare.CompareError, match="launcher_never_handed_over"):
        compare_vice.run_vice(s.ws.input_path, "vsf", other, 2, None, [], Emulators(), CYCLES)


def test_the_command_runs_the_vice_backend_through_the_opener(tmp_path: Path) -> None:
    ws = copy(snapshot("cmp_raster", "loop"), tmp_path)
    emus = Emulators()
    v = verify_run.run(ws, None, 2, None, "vice", opener=emus)
    # (the fake's frame is the timed machine's, not a PAL frame's cycles: the comparison ran
    # fewer instructions than two frames of it, which is all this checks)
    schema.validate(v, "verify_run")
    assert (v["backend"], v["target"], len(emus.runs)) == ("vice", "restore", 2)
    assert v["counts"]["behaviour"] == 0 and v["status"] == "PASS"
    assert "the build's clock is set" not in " ".join(v["notes"])

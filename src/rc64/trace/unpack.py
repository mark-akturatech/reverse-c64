"""`rc64 unpack`: run a packed program's own decruncher on the sandbox machine and keep the
machine it leaves behind.

The program is loaded as `LOAD` would leave it, into the post-boot machine of the KB
(`kb/tables/post_boot.json`: its cells and its `machine` part, the vectors, colours and CIA
state BASIC READY leaves), and started at its `SYS` address with the return address of the
`SYS` on the stack. Every RAM byte written is stamped with the number of the instruction that
wrote it.

A *stage* starts when the PC enters RAM written after the running code's own stage began: the
stub copying the decruncher somewhere and jumping there is one stage, the decruncher jumping
into the program it wrote is the next. A return (`RTS`/`RTI` to the instruction after a `JSR`
or `BRK` that ran) goes back to the caller's stage and starts none, and so does a transfer
into code that has run since it was written (a stub calling the decruncher it relocated, again
and again) or into another entry of the code a stage came from (written by the same stage, in
the same contiguous run), so a decruncher may call older code or the ROM. Which stage is the
program:

- a packer whose signature matched names its exit stage (`signature:<name>`);
- otherwise the first transfer into a contiguous written run of at least `MIN_PROGRAM` bytes
  that holds no code still in place from earlier stages (a relocated decruncher has been
  running; the program has not) and that is not a copy of bytes of the input (a stub moving
  the decruncher and its packed data elsewhere writes a run that big too) (`size`);
- `stage` or `stop_at` override both (`user`).

It refuses rather than guesses: a read of the keyboard or joysticks, a KERNAL device call, a
JAM, a return to BASIC, a jump into memory nothing loaded or wrote, the step budget, or no
stage at all is an error naming the reason and the PC, and nothing is saved. No emulator is
started.
"""

from __future__ import annotations

import bisect
import hashlib
import json
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from rc64 import kbdata
from rc64.analyze.data.memory_roles import fold_io
from rc64.analyze.load.packer import sys_entry
from rc64.analyze.util import hx
from rc64.load import vsf
from rc64.load.image import Image
from rc64.trace.machine import Machine, Stop

MIN_PROGRAM = 1024  # bytes: the smallest written run the size rule takes for a program
MAX_STEPS = 50_000_000
START_SP = 0xF6  # the stack pointer BASIC leaves for a SYS (its return address above it)
BASIC_RETURN = 0xE147  # where the SYS's return address points (in BASIC's SYS routine)
COPY_PROBE = 64  # bytes at a stage's target looked up in the input to spot a relocation copy
# KERNAL entries that talk to a device: a decruncher never needs them, a loader does
DEVICE_CALLS = {
    0xFFD5: "LOAD",
    0xFFC0: "OPEN",
    0xFFC6: "CHKIN",
    0xFFCF: "CHRIN",
    0xFFE4: "GETIN",
    0xFFA5: "ACPTR",
    0xFFB4: "TALK",
    0xFFB1: "LISTEN",
    0xFF9F: "SCNKEY",
}
# CIA 1 ports, mirrors folded. ($DD00 is read by every VIC bank switch, so a serial transfer is
# caught by its KERNAL calls or the step budget instead.)
DEVICE_REGS = {0xDC00: "joystick 2 / keyboard columns", 0xDC01: "joystick 1 / keyboard rows"}
ICR = {0xDC0D: "cia1", 0xDD0D: "cia2"}


@dataclass
class Stage:
    number: int
    src: int  # the last instruction of the stage before
    dst: int  # where the new stage starts
    step: int
    written: int  # RAM bytes written since the stage before began
    run: tuple[int, int]  # the contiguous written run the target lies in (end exclusive)

    def to_json(self) -> dict[str, Any]:
        return {
            "stage": self.number,
            "from": hx(self.src),
            "to": hx(self.dst),
            "step": self.step,
            "written": self.written,
            "run": [hx(self.run[0]), hx(self.run[1])],
        }


class UnpackError(Exception):
    def __init__(
        self, reason: str, pc: int, detail: str = "", stages: list[Stage] | None = None
    ) -> None:
        super().__init__(f"{reason} at {hx(pc)}" + (f": {detail}" if detail else ""))
        self.reason, self.pc, self.detail = reason, pc, detail
        self.stages = stages or []  # the stages seen before the run stopped


@dataclass
class Result:
    stages: list[Stage]
    chosen: Stage
    rule: str  # signature:<name>, size or user
    packer: str | None
    steps: int
    written: tuple[int, int]  # lowest and highest address written by the run (end exclusive)
    machine: _Unpacker
    input_sha256: str
    input_name: str = ""
    notes: list[str] = field(default_factory=list)

    def report(self) -> dict[str, Any]:
        return {
            "packer": self.packer,
            "rule": self.rule,
            "entry": hx(self.chosen.dst),
            "program": [hx(self.chosen.run[0]), hx(self.chosen.run[1])],
            "written": [hx(self.written[0]), hx(self.written[1])],
            "steps": self.steps,
            "stages": [s.to_json() for s in self.stages],
            "input": self.input_name,
            "input_sha256": self.input_sha256,
            "notes": self.notes,
        }


class _Unpacker(Machine):
    """The sandbox machine, stamping every RAM write with the instruction that made it and
    keeping the CIA interrupt masks as the chips do (set and clear, not the last byte)."""

    def __init__(self, img: Image, seed: dict[int, int], allow_devices: bool) -> None:
        super().__init__(img, seed)
        self.stamp = [0] * 0x10000  # instruction number of the last write (0 = never)
        self.allow_devices = allow_devices
        mach = kbdata.table("post_boot").get("machine", {})
        self.icr_mask = {
            chip: int(mach.get(chip, {}).get("icr_mask", "$00")[1:], 16) for chip in ICR.values()
        }

    def write(self, addr: int, value: int) -> None:
        addr &= 0xFFFF
        if self.layer(addr, "write") == "io":
            base, _chip = fold_io(addr)
            if base in ICR:  # bit 7 set: the other bits enable; clear: they disable
                chip = ICR[base]
                bits = value & 0x1F
                old = self.icr_mask[chip]
                self.icr_mask[chip] = old | bits if value & 0x80 else old & ~bits
        else:
            self.stamp[addr] = self.steps  # (`steps` already counts the running instruction)
        super().write(addr, value)

    def read(self, addr: int) -> int:
        a = addr & 0xFFFF
        if not self.allow_devices and self.layer(a) == "io":
            base, _chip = fold_io(a)
            if base in DEVICE_REGS:
                raise Stop("device_read", self.site, f"reads {hx(a)} ({DEVICE_REGS[base]})")
        return super().read(addr)


def post_boot(prg: bytes, entry: int | None = None) -> tuple[Image, dict[int, int], int]:
    """(image, seed cells, entry) of a PRG loaded into the post-boot machine as `LOAD` and
    `RUN` would leave it. The entry is `entry`, else the `SYS` address of the BASIC program at
    `$0801`. Only the PRG's bytes count as loaded."""
    if len(prg) < 3:
        raise UnpackError("no_program", 0, "the file is shorter than a load address and a byte")
    load = prg[0] | prg[1] << 8
    body = prg[2:]
    end = load + len(body)
    if end > 0x10000:
        raise UnpackError("no_program", load, f"{len(body)} bytes from {hx(load)} pass $FFFF")
    start = entry if entry is not None else sys_address(prg)
    if not 0 <= start <= 0xFFFF:
        raise UnpackError("no_sys", 0x0801, f"the entry {start} is not an address")
    pb = kbdata.table("post_boot")
    mach = pb.get("machine", {})
    ram = bytearray(0x10000)
    ram[0x0400:0x07E8] = b"\x20" * 1000  # the cleared screen
    seed: dict[int, int] = {}
    cells = {**mach.get("ram", {}), **mach.get("io", {}), **pb["cells"]}
    for k, v in cells.items():
        a, b = int(k[1:], 16), int(v[1:], 16)
        if 0xD000 <= a < 0xE000:
            seed[a] = b
        else:
            ram[a] = b
    colour = int(mach.get("colour_ram", "$0E")[1:], 16)
    for a in range(0xD800, 0xD800 + 1000):
        seed.setdefault(a, colour)
    cia1 = mach.get("cia1", {})
    if "ta_latch" in cia1:
        latch = int(cia1["ta_latch"][1:], 16)
        seed.setdefault(0xDC04, latch & 0xFF)
        seed.setdefault(0xDC05, latch >> 8)
    if "cra" in cia1:
        seed.setdefault(0xDC0E, int(cia1["cra"][1:], 16) & 0xEF)  # (force-load reads as 0)
    ram[0x2B:0x2D] = b"\x01\x08"  # TXTTAB
    for z in (0x2D, 0x2F, 0x31):  # VARTAB, ARYTAB, STREND: where LOAD leaves them
        ram[z], ram[z + 1] = end & 0xFF, end >> 8 & 0xFF
    ret = BASIC_RETURN - 1  # the SYS's return address, as JSR leaves it
    ram[0x0100 + START_SP + 1], ram[0x0100 + START_SP + 2] = ret & 0xFF, ret >> 8
    ram[load:end] = body
    img = Image(format="unpack")
    img.data[:] = ram
    img.mask[load:end] = b"\x01" * len(body)
    img.load_address = load
    return img, seed, start


def sys_address(prg: bytes) -> int:
    """The address of the first `SYS` in the BASIC program at the load address (`$0801`)."""
    if len(prg) < 2 or prg[0] | prg[1] << 8 != 0x0801:
        raise UnpackError("no_sys", 0, "the program does not load at $0801; pass --entry")
    got = sys_entry(prg)
    if got is None:
        raise UnpackError("no_sys", 0x0801, "the BASIC program has no SYS address; pass --entry")
    if got > 0xFFFF:
        raise UnpackError("no_sys", 0x0801, f"SYS {got} is not an address; pass --entry")
    return got


def _run_of(m: _Unpacker, a: int) -> tuple[int, int]:
    """The contiguous run of written bytes around `a` (end exclusive)."""
    s = e = a
    while s > 0 and m.stamp[s - 1]:
        s -= 1
    while e < 0xFFFF and m.stamp[e + 1]:
        e += 1
    return s, e + 1


def unpack(
    prg: bytes,
    entry: int | None = None,
    stage: int | None = None,
    stop_at: int | None = None,
    max_steps: int = MAX_STEPS,
    allow_device_reads: bool = False,
    exit_stage: int | None = None,
    packer: str | None = None,
    name: str = "",
) -> Result:
    """Run the decruncher and return the machine at the chosen stage (nothing is written).
    `exit_stage` and `packer` come from a matched signature."""
    img, seed, start = post_boot(prg, entry)
    m = _Unpacker(img, seed, allow_device_reads)
    m.pc = start
    m.sp = START_SP
    for f, v in kbdata.table("post_boot").get("flags", {}).items():
        m.flags[f.lower()] = int(v)  # (the SYS enters with the flags BASIC holds: I clear)
    body = prg[2:]
    stages: list[Stage] = []
    ran = [0] * 0x10000  # the instruction number each address last executed at (0 = never)
    count = Counter[int]()  # executions per address, to name the busiest when the budget ends
    cur = 1  # the instruction number the running code's stage began at (1: the first)
    returns: dict[int, int] = {}  # return address of a JSR/BRK that ran -> its caller's stage
    owner = [0] * 0x10000  # the stage (its first instruction) each address last executed in
    starts = [1]  # first instruction of stage 0 and of every stage since (write generations)
    opened: list[tuple[int, tuple[int, int], int]] = []  # (generation, run, start) per stage
    last_stage = 1
    prev, prev_mn = m.pc, ""
    chosen: tuple[Stage, str] | None = None
    try:
        while m.steps < max_steps:
            pc = m.pc
            lay = m.layer(pc)
            if pc in DEVICE_CALLS and lay == "kernal" and not allow_device_reads:
                raise Stop("device_read", prev, f"calls {DEVICE_CALLS[pc]} ({hx(pc)})")
            if prev_mn in ("rts", "rti") and pc in returns:
                cur = returns[pc]
            elif lay == "ram" and ran[pc] > m.stamp[pc] > 0:
                cur = owner[pc]  # back into code that ran since it was written: its stage
            elif (
                lay == "ram"
                and m.stamp[pc] >= cur
                and (joined := _joins(m, pc, starts, opened)) is not None
            ):
                cur = joined  # another entry into code an open stage came from (same copy)
            elif lay == "ram" and m.stamp[pc] >= cur:
                n = m.steps + 1
                since = sum(1 for t in m.stamp if t >= last_stage)
                st = Stage(len(stages) + 1, prev, pc, m.steps, since, _run_of(m, pc))
                stages.append(st)
                opened.append((bisect.bisect_right(starts, m.stamp[pc]), st.run, n))
                starts.append(n)
                cur = last_stage = n
                pick = _choose(st, m, ran, body, stage, stop_at, exit_stage, packer)
                if pick is not None:
                    chosen = (st, pick)
                    break
            if lay == "ram" and not m.executable(pc):
                raise Stop("unloaded", prev, f"jumps to {hx(pc)}, which nothing loaded or wrote")
            ran[pc] = m.steps + 1
            owner[pc] = cur
            count[pc] += 1
            m.site = prev = pc
            ins = m.step()
            prev_mn = ins.mnemonic
            if ins.info.jam:
                raise Stop("jam", pc, f"opcode ${m.peek(pc)[0]:02X}")
            if prev_mn in ("jsr", "brk"):
                returns[(pc + (3 if prev_mn == "jsr" else 2)) & 0xFFFF] = cur
            elif prev_mn == "rts" and m.pc == BASIC_RETURN and m.layer(m.pc) != "ram":
                raise Stop(
                    "exit_not_reached" if exit_stage is not None else "no_stage",
                    pc,
                    f"the program returned to BASIC after {len(stages)} stages",
                )
        else:
            busy = ", ".join(f"{hx(a)} ({n} times)" for a, n in count.most_common(3))
            if not stages:
                raise Stop("no_stage", m.pc, f"no stage in {max_steps} steps; busiest {busy}")
            if exit_stage is not None and len(stages) < exit_stage:
                raise Stop(
                    "exit_not_reached",
                    m.pc,
                    f"the {packer} signature names stage {exit_stage}; {len(stages)} seen",
                )
            raise Stop("step_budget", m.pc, f"{max_steps} steps; busiest {busy}")
    except Stop as exc:
        raise UnpackError(exc.reason, exc.pc, exc.detail, stages) from exc
    assert chosen is not None  # (the loop only leaves by a choice or a Stop)
    written = [a for a in range(0x10000) if m.stamp[a]]
    res = Result(
        stages,
        chosen[0],
        chosen[1],
        packer,
        m.steps,
        (written[0], written[-1] + 1) if written else (0, 0),
        m,
        hashlib.sha256(prg).hexdigest(),
        name,
    )
    if exit_stage is not None and chosen[1] != f"signature:{packer}":
        res.notes.append(f"the {packer} signature names stage {exit_stage}; the user chose another")
    assumed = sorted(a for a, guess in m.log.reads.items() if guess)
    if assumed:
        res.notes.append(
            "reads the machine could only assume (the result may depend on them): "
            + ", ".join(hx(a) for a in assumed[:16])
            + (f" and {len(assumed) - 16} more" if len(assumed) > 16 else "")
        )
    return res


def _joins(
    m: _Unpacker, pc: int, starts: list[int], opened: list[tuple[int, tuple[int, int], int]]
) -> int | None:
    """The start of the stage a fresh entry at `pc` belongs to, if one was opened in bytes of
    the same write generation and the same written run (a stub jumping to a second entry of
    the decruncher it copied), else None."""
    gen = bisect.bisect_right(starts, m.stamp[pc])
    s, e = _run_of(m, pc)
    for g, (rs, re), start in opened:
        if g == gen and rs < e and s < re:
            return start
    return None


def _choose(
    st: Stage,
    m: _Unpacker,
    ran: list[int],
    body: bytes,
    stage: int | None,
    stop_at: int | None,
    exit_stage: int | None,
    packer: str | None,
) -> str | None:
    if stage is not None or stop_at is not None:
        hit = st.number == stage or st.dst == stop_at
        return "user" if hit else None
    if exit_stage is not None:
        return f"signature:{packer}" if st.number == exit_stage else None
    s, e = st.run
    if e - s < MIN_PROGRAM:
        return None
    # code that ran and is still there (executed after its last write) is the decruncher's;
    # a stub the program has since overwritten is not
    if any(ran[a] > m.stamp[a] for a in range(s, e)):
        return None
    # a verbatim copy of the input (the decruncher and its data moved elsewhere) is not the
    # program: it has not been unpacked yet
    probe = bytes(m.mem[st.dst : min(e, st.dst + COPY_PROBE)])
    if len(probe) >= 16 and probe in body:
        return None
    return "size"


def snapshot(res: Result) -> bytes:
    """The machine at the chosen stage as a VICE snapshot, with an origin module rc64 reads."""
    m = res.machine
    ram = bytes(m.mem)
    io = m.io
    cpu = {"a": m.a, "x": m.x, "y": m.y, "sp": m.sp, "pc": res.chosen.dst, "p": m.p}
    cia = []
    for base, chip in ((0xC00, "cia1"), (0xD00, "cia2")):
        regs = bytearray(io[base : base + 16]) + bytes(8)
        regs[13] = m.icr_mask[chip]  # (the mask the chip holds, not the last byte written)
        regs[16:18] = io[base + 4 : base + 6]  # (timers do not run here: latch = last write)
        regs[18:20] = io[base + 6 : base + 8]
        cia.append(bytes(regs))
    snap = vsf.build(
        ram,
        cpu,
        port=(m.mem[1], m.mem[0]),
        vic=bytes(io[0:0x40]),
        cia1=cia[0],
        cia2=cia[1],
        colour=bytes(b & 0x0F for b in io[0x800:0xC00]),
        sid=bytes(io[0x400:0x420]),
    )
    origin = json.dumps(
        {
            "tool": "rc64 unpack",
            "input": res.input_name,
            "input_sha256": res.input_sha256,
            "rule": res.rule,
            "packer": res.packer,
            "entry": hx(res.chosen.dst),
        },
        sort_keys=True,
    ).encode()
    return snap + vsf.module(vsf.ORIGIN, 1, 0, origin)

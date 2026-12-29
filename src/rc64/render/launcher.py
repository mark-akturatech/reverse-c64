"""A runnable PRG that puts a 64 KB memory image back and continues at the snapshot PC.

`build_runnable(target, keep, fills, restore, cpu, workdir)` returns `(prg, plan)`. The PRG loads
to $0801, is started with RUN, restores `target` on every address in `keep`, restores the chip
registers in `restore` and the CPU state in `cpu`, and continues the program with an RTI. It
writes `workdir/launcher.asm` (generated KickAssembler source) and assembles it. `fills` are
`(start, end, value)` runs with `end` exclusive; runs of 16 or more equal kept bytes are found
here as well, so passing none is fine. `junk` is the byte put in don't-care cells of the image
($02, a JAM opcode, so that running into a pruned byte stops visibly).

PRG layout:

    $0801          BASIC stub, `10 SYS 2061`
    $080D          launcher and depacker code, chip register tables, trampoline image, copy
                   table, packed colour RAM
    stream_start   the packed image, to the end of the PRG (at most $D000: KERNAL LOAD would
                   write anything higher into I/O)

The image is memory from `launcher_end` (a few bytes above `stream_start`) up to `image_end`,
which may be as high as $10000. Kept bytes are in place in it. Kept bytes below it (zero page,
the stack, everything the launcher sits on) are stored in its holes: cells that are not kept, or
that belong to a run of equal bytes, which a forward overlapping copy regenerates from its first
byte. Packing is LZ (`rc64.render.launcher_pack`), unpacked in place from the top down.

    1. $01 = $35: unpack colour RAM. $01 = $34 (all RAM): unpack the image.
    2. The copy engine (self-modified absolute addressing, no zero page, no stack): the
       trampoline to its place, every stored chunk whose destination is outside the launcher,
       then the fill runs.
    3. $01 = $35 (I/O visible): SID, VIC, CIA1, CIA2.
    4. Trampoline, in the stack page below the snapshot SP (or, when SP is too low, in a run of
       don't-care RAM in $0200-$9FFF): copy the bytes that belong where the launcher sits, write
       the RTI frame, set SP, $00 and $01, load A, X and Y, RTI.

The 6510 source itself is in `rc64.render.launcher_asm`. `execute` runs a PRG on the concrete
6510 core as LOAD and RUN would; `check_runnable` compares the result with the target, and
`build_runnable` runs it over two different garbage backgrounds before it returns.

Not restored: cells $00/$01 as RAM, the three RTI frame slots and the trampoline's cells (all in
`Plan.clobbered`), raster position, timer phase and pending interrupts, the time-of-day clocks,
SID envelope and oscillator state, sprite collision latches, drive state. An NMI (RESTORE, or a
CIA2 timer that underflows between its restore and the RTI) is not guarded against.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rc64 import toolchain
from rc64.cpu.core import Core
from rc64.render.launcher_asm import ZP, Asm, Chunk, code, trampoline
from rc64.render.launcher_pack import pack

MEM = 0x10000
LOAD = 0x0801
START = 0x080D
IO, IO_END = 0xD000, 0xE000
VISIBLE_END = 0xA000  # RAM below this is visible under every processor port value
MIN_FILL = 16  # shorter fill runs are stored like any other bytes
MIN_SPREAD = 32  # below the image, shorter runs are stored: an entry and a split cost more
MIN_HOLE = 8  # a table entry costs six bytes, so smaller holes are not worth one
MAX_LATE = 42  # the trampoline indexes its table with X
PHASES = ("ram", "late")
_SET = re.compile(rb"\x01+")
_RUN = re.compile(rb"(.)\1{%d,}" % (MIN_FILL - 1), re.S)
_FLIP = bytes([1]) + bytes(255)


class LauncherError(Exception):
    """The launcher cannot be built: the image does not fit, or the self-check failed."""


@dataclass
class Plan:
    """Where everything is. Ranges are half open."""

    stream_start: int  # the launcher's own code and tables occupy $0801 up to here
    launcher_end: int  # the image starts here; kept cells below it are stored in its holes
    image_end: int  # the image ends here, at most $10000
    end: int  # the PRG, and with it the packed image, ends here
    chunks: list[Chunk]  # every copy, in execution order
    fills: list[tuple[int, int, int]]  # regenerated (start, end, value) runs
    trampoline: int
    trampoline_size: int
    trampoline_in_stack: bool
    stored: int  # bytes stored in holes
    capacity: int  # hole bytes that were available
    prg_size: int = 0
    clobbered: list[int] = field(default_factory=list)  # cells the launcher cannot restore


@dataclass
class Run:
    """The outcome of executing a PRG on the concrete core."""

    core: Core
    finished: bool  # the RTI was executed
    under_io: bytes | None  # $D000-$DFFF as RAM, taken when I/O was first banked in
    io: dict[int, int]  # the last value written to each I/O address


@dataclass
class _Hole:
    start: int
    end: int
    rank: (
        int  # 0 don't-care, 1 don't-care above the last kept byte, 2 fill run: tried in this order
    )
    late_ok: bool  # readable with I/O banked in, so the trampoline can use it
    used: int = 0
    phase: int = 0

    @property
    def free(self) -> int:
        return self.end - self.start - self.used


@dataclass
class _Layout:
    start: int  # of the packed stream
    lend: int
    end: int  # of the image
    tbase: int
    tsize: int
    in_stack: bool
    reserve: tuple[int, int]
    ops: tuple[list[Chunk], list[Chunk]]
    stored: int
    image: bytearray
    capacity: int
    stream: bytes = b""


def _runs(mask: bytes | bytearray, lo: int, hi: int) -> list[tuple[int, int]]:
    """Maximal runs of set cells of `mask` inside [lo, hi)."""
    return [(m.start(), m.end()) for m in _SET.finditer(mask, lo, hi)] if lo < hi else []


def _keep_mask(keep: Iterable[int] | bytes | bytearray) -> bytearray:
    if isinstance(keep, bytes | bytearray):
        if len(keep) != MEM:
            raise ValueError("a keep mask must be 64 KB")
        return bytearray(1 if b else 0 for b in keep)
    mask = bytearray(MEM)
    for a in keep:
        mask[a] = 1
    return mask


def _cpu(cpu: dict[str, int]) -> dict[str, int]:
    """The six registers, masked; A, X, Y and P have defaults, PC and SP do not."""
    if "pc" not in cpu or "sp" not in cpu:
        raise LauncherError("the snapshot has no CPU state: pc and sp are needed")
    full = {"a": 0, "x": 0, "y": 0, "p": 0x24} | cpu
    return {k: full[k] & (0xFFFF if k == "pc" else 0xFF) for k in ("a", "x", "y", "sp", "pc", "p")}


class _Builder:
    def __init__(
        self,
        target: bytes,
        keep: Iterable[int] | bytes | bytearray,
        fills: list[tuple[int, int, int]],
        restore: dict[str, Any],
        cpu: dict[str, int],
        junk: int,
    ) -> None:
        if len(target) != MEM:
            raise ValueError("the target image must be 64 KB")
        self.target, self.restore, self.cpu, self.junk = bytes(target), restore, _cpu(cpu), junk
        self.sp = self.cpu["sp"]
        self.kept = _keep_mask(keep)
        self.frame = [0x100 + ((self.sp - i) & 0xFF) for i in range(3)]
        for a in (0, 1, *self.frame):
            self.kept[a] = 0
        self.colour = bytes(v & 0x0F for v in restore.get("colour") or [])[:1024]
        self.colour_stream = pack(self.colour)[0] if self.colour else b""
        self.code = code(restore, bool(self.colour))[0]
        self.values: dict[int, int] = {}
        self.fruns: list[tuple[int, int, int]] = []
        claimed = bytearray(MEM)
        found = [(m.start(), m.end(), m.group()[0]) for m in _RUN.finditer(self.target)]
        for start, end, value in [*fills, *found]:
            ok = bytearray(MEM)
            for a in range(max(start, 2), min(end, MEM)):
                if self.kept[a] and self.target[a] == value and not claimed[a]:
                    ok[a] = claimed[a] = 1
            self.fruns += [(s, e, value) for s, e in _runs(ok, 0, MEM)]

    def tramp_size(self, late: int) -> int:
        return trampoline([], late, self.cpu, self.restore.get("port") or {}).size

    def place(self, size: int, kept: bytearray, lend: int, min_end: int) -> tuple[int, bool]:
        """The trampoline's address: below SP in the stack page, else in don't-care RAM."""
        if self.sp - 2 - size >= 0:
            return 0x100 + self.sp - 2 - size, True
        free = kept.translate(_FLIP)
        low = [r for r in _runs(free, 0x200, LOAD) if r[1] - r[0] >= size]
        if low:
            return min(low, key=lambda r: r[1] - r[0])[0], False
        if VISIBLE_END - size >= min_end:
            return VISIBLE_END - size, False
        mid = [r for r in _runs(free, lend, min(min_end, VISIBLE_END)) if r[1] - r[0] >= size]
        if mid:
            return min(mid, key=lambda r: r[1] - r[0])[1] - size, False
        raise LauncherError(
            f"no room for the {size}-byte trampoline: SP=${self.sp:02X} leaves "
            f"{max(self.sp - 2, 0)} bytes of stack below it and there is no don't-care run "
            f"that long in $0200-$9FFF"
        )

    def plan(self) -> _Layout:
        """Settle the table sizes, pack, and widen the in-place margin until unpacking is safe."""
        margin = 4
        for _ in range(12):
            reserve = (1, 0)
            for _ in range(60):
                lay, need = self.attempt(reserve, margin)
                if need[0] <= reserve[0] and need[1] <= reserve[1]:
                    break
                reserve = (max(need[0], reserve[0]), max(need[1], reserve[1]))
            else:
                raise LauncherError("the launcher layout did not settle")
            lay.stream, wanted = pack(bytes(lay.image[lay.lend : lay.end]))
            if wanted <= margin:
                if lay.start + len(lay.stream) > IO:
                    raise LauncherError(
                        f"does not fit: the packed image is {len(lay.stream)} bytes "
                        f"({lay.end - lay.lend} unpacked) and would end at "
                        f"${lay.start + len(lay.stream) - 1:04X}; a PRG cannot load past $CFFF"
                    )
                return lay
            margin = wanted + 2
        raise LauncherError("the in-place margin of the packed image did not settle")

    def attempt(self, reserve: tuple[int, int], margin: int) -> tuple[_Layout, tuple[int, int]]:
        """Lay everything out for the reserved table sizes; also return the sizes needed."""
        if reserve[1] > MAX_LATE:
            raise LauncherError(
                f"does not fit: the bytes under the launcher need {reserve[1]} chunks, the "
                f"trampoline handles {MAX_LATE} (the holes are too fragmented)"
            )
        tsize = self.tramp_size(reserve[1])
        tsrc = START + self.code.size
        start = tsrc + tsize + 6 * reserve[0] + 1 + len(self.colour_stream)
        lend = start + margin
        kept = bytearray(self.kept)
        min_end = max(lend, kept.rfind(1) + 1)
        if lend >= IO:
            raise LauncherError(f"does not fit: the launcher alone would end at ${lend:04X}")
        tbase, in_stack = self.place(tsize, kept, lend, min_end)
        kept[tbase : tbase + tsize] = bytes(tsize)
        free = kept.translate(_FLIP)
        free[tbase : tbase + tsize] = bytes(tsize)

        # Holes never cross $D000 or $E000: with I/O banked in, $D000-$DFFF is not readable RAM.
        bands = ((lend, IO), (IO, IO_END), (IO_END, MEM))
        holes = [
            _Hole(s, e, 1 if s >= min_end else 0, lo != IO)
            for lo, hi in bands
            for s, e in _runs(free, lo, hi)
            if e - s >= MIN_HOLE
        ]
        moved = bytearray(kept)
        moved[lend:] = bytes(MEM - lend)
        values: dict[int, int] = {}  # first cell of a regenerated run -> its value
        regen: list[Chunk] = []
        for s, e, value in self.fruns:
            for lo, hi in ((2, LOAD), *bands):
                for ps, pe in _runs(kept, max(s, lo), min(e, hi)):
                    if pe - ps < (MIN_FILL if lo >= lend else MIN_SPREAD):
                        continue
                    values[ps] = value
                    if lo >= lend:
                        holes.append(_Hole(ps + 1, pe, 2, lo != IO))
                    else:  # only the first byte is stored; the rest is spread from it
                        moved[ps + 1 : pe] = bytes(pe - ps - 1)
                        regen.append(Chunk(ps, ps + 1, pe - ps - 1, PHASES[0], "fill"))

        needs = [(1, s, self.target[s:e]) for s, e in _runs(moved, LOAD, lend)]
        low = sorted(_runs(moved, 2, LOAD), key=lambda r: r[0] - r[1])
        needs += [(0, s, self.target[s:e]) for s, e in low]
        capacity = sum(h.free for h in holes)

        def no_room(what: str) -> LauncherError:
            big = sorted(needs, key=lambda n: -len(n[2]))[:5]
            ranges = ", ".join(
                f"${n[1]:04X}-${n[1] + len(n[2]) - 1:04X} ({len(n[2])})" for n in big
            )
            return LauncherError(
                f"does not fit: {sum(len(n[2]) for n in needs)} bytes to store, {what} in "
                f"${lend:04X}-$FFFF (launcher is {lend - LOAD} bytes, {sum(kept)} bytes kept); "
                f"largest stored ranges: {ranges}"
            )

        if sum(len(n[2]) for n in needs) > capacity:
            raise no_room(f"{capacity} bytes of holes")
        order = sorted(holes, key=lambda h: (h.rank, h.start if h.rank == 1 else -h.free))
        image = bytearray(self.target)
        for s, e in _runs(free, lend, MEM):
            image[s:e] = bytes([self.junk]) * (e - s)
        image[tbase : tbase + tsize] = bytes([self.junk]) * tsize
        ops: tuple[list[Chunk], list[Chunk]] = ([], [])
        ops[0].append(Chunk(tsrc, tbase, tsize, PHASES[0], "trampoline"))
        cursor = stored = 0
        for phase, dst, data in needs:
            pos, queue = 0, order[cursor:]
            if phase:  # few chunks matter more than anything here: try one hole that fits
                queue = [h for h in order if h.late_ok]
                fits = [h for h in queue if h.free >= len(data)]
                if fits:
                    queue = [min(fits, key=lambda h: (h.rank, h.start if h.rank == 1 else h.free))]
            for h in queue:
                n = min(h.free, len(data) - pos)
                if n:
                    src = h.start + h.used
                    image[src : src + n] = data[pos : pos + n]
                    ops[phase].append(Chunk(src, dst + pos, n, PHASES[phase], "move"))
                    h.used, h.phase, pos, stored = (
                        h.used + n,
                        max(h.phase, phase),
                        pos + n,
                        stored + n,
                    )
                if pos == len(data):
                    break
            else:
                raise no_room(
                    f"{sum(h.free for h in holes if h.late_ok)} bytes of usable holes left"
                )
            while cursor < len(order) and not order[cursor].free:
                cursor += 1
        ops[0].extend(regen)
        for h in sorted(holes, key=lambda h: h.start):
            if h.rank == 2 and h.used:  # the cell before a fill hole still holds the value
                ops[h.phase].append(Chunk(h.start - 1, h.start, h.used, PHASES[h.phase], "fill"))
        end = max([min_end] + [h.start + h.used for h in holes if h.used])
        self.values = values
        layout = _Layout(
            start, lend, end, tbase, tsize, in_stack, reserve, ops, stored, image, capacity
        )
        return layout, (len(ops[0]), len(ops[1]))

    def source(self, lay: _Layout) -> str:
        tramp = trampoline(lay.ops[1], lay.reserve[1], self.cpu, self.restore.get("port") or {})
        where = "the stack page below SP" if lay.in_stack else "don't-care RAM"
        stream_end = lay.start + len(lay.stream)
        out = [
            "// Generated by rc64.render.launcher. Do not edit: build it again instead.",
            "//",
            f"// $0801-${lay.start - 1:04x}  BASIC stub, launcher, trampoline image, copy table",
            f"// ${lay.start:04x}-${stream_end - 1:04x}  the packed image; it unpacks to"
            f" ${lay.lend:04x}-${lay.end - 1:04x}",
            f"// trampoline: {lay.tsize} bytes at ${lay.tbase:04x}, in {where}",
            f"// continues at ${self.cpu['pc']:04x} with SP = ${self.sp:02x}",
            "",
            f".const TRAMP = ${lay.tbase:04x}",
            f".const STREAM_END = ${stream_end:04x}",
            f".const IMAGE_END = ${lay.end & 0xFFFF:04x}",
            f".const COLOUR_TOP = ${0xD800 + len(self.colour):04x}",
            *(f".const {name} = ${addr:02x}" for name, addr in ZP.items()),
            "",
            '* = $0801 "BASIC stub"',
            "        .word basic_end, 10",
            "        .byte $9e,$32,$30,$36,$31,$00       // SYS 2061",
            "basic_end:",
            "        .word 0",
            "",
            '* = $080d "Launcher"',
            *self.code.lines,
            "",
            "// The trampoline. It runs at TRAMP, after the copy engine has put it there.",
            "tramp_image:",
            ".pseudopc TRAMP {",
            *tramp.lines,
        ]
        if lay.tsize > tramp.size:
            out.append(f"        .fill {lay.tsize - tramp.size}, 0")
        tail = Asm()
        tail.asm("// The copy table, run with all RAM visible: moves, then fill runs.")
        tail.table("table_a", lay.ops[0], lay.reserve[0])
        if self.colour:
            tail.asm("// Colour RAM, packed.")
            tail.data(self.colour_stream)
        tail.asm("colour_end:\nlauncher_end:")
        tail.lines.append(
            f'.errorif launcher_end != ${lay.start:04x}, "the launcher is not the planned size"'
        )
        tail.asm(f"// The packed image, {len(lay.stream)} bytes for {lay.end - lay.lend}.")
        tail.data(lay.stream)
        return "\n".join([*out, "}", "", *tail.lines]) + "\n"

    def to_plan(self, lay: _Layout) -> Plan:
        chunks = [c for ops in lay.ops for c in ops]
        fills = [(c.src, c.dst + c.length, self.values[c.src]) for c in chunks if c.kind == "fill"]
        clobbered = sorted({0, 1, *self.frame, *range(lay.tbase, lay.tbase + lay.tsize)})
        end = lay.start + len(lay.stream)
        return Plan(
            stream_start=lay.start,
            launcher_end=lay.lend,
            image_end=lay.end,
            end=end,
            chunks=chunks,
            fills=sorted(fills),
            trampoline=lay.tbase,
            trampoline_size=lay.tsize,
            trampoline_in_stack=lay.in_stack,
            stored=lay.stored,
            capacity=lay.capacity,
            prg_size=end - LOAD + 2,
            clobbered=clobbered,
        )


def execute(prg: bytes, garbage: int = 0xA5, max_steps: int = 8_000_000) -> Run:
    """Run a launcher PRG on the concrete core, as LOAD and RUN would, until its RTI is done.

    Memory starts as `garbage` everywhere, with the PRG at its load address. The core has flat
    RAM and no banking, so $D000-$DFFF is captured when I/O is first banked in and every later
    write there is recorded as an I/O write.
    """
    load = prg[0] | prg[1] << 8
    mem = bytearray([garbage]) * MEM
    mem[load : load + len(prg) - 2] = prg[2:]
    mem[0], mem[1] = 0x2F, 0x37
    core = Core(mem[:MEM])
    core.pc, core.sp = START, 0xF6
    run = Run(core, False, None, {})
    state = {"port": 0x37}

    def on_write(addr: int, value: int) -> None:
        if addr == 1:
            visible, was = value & 4 and value & 3, state["port"] & 4 and state["port"] & 3
            state["port"] = value
            if visible and not was:  # the last time I/O comes in is the one before the chips
                run.under_io = bytes(core.mem[IO:IO_END])
        elif IO <= addr < IO_END and state["port"] & 4 and state["port"] & 3:
            run.io[addr] = value

    core.on_write = on_write
    # The launcher has one RTI and the PC only ever rests on an opcode: stop there, then do it.
    if core.run_until(lambda c: c.mem[c.pc] == 0x40, max_steps):
        core.step()
        run.finished = True
    return run


def check_runnable(
    prg: bytes,
    target: bytes,
    keep: Iterable[int] | bytes | bytearray,
    restore: dict[str, Any],
    cpu: dict[str, int],
    plan: Plan,
    garbage: int = 0xA5,
) -> list[str]:
    """Execute `prg` and list every way the result differs from the target (empty: correct)."""
    run, cpu = execute(prg, garbage), _cpu(cpu)
    core = run.core
    if not run.finished:
        return [f"no RTI after {core.steps} steps (PC=${core.pc:04X})"]
    problems = []
    kept = _keep_mask(keep)
    for a in plan.clobbered:
        kept[a] = 0
    ram = bytearray(core.mem)
    ram[IO:IO_END] = run.under_io or bytes(IO_END - IO)
    if run.under_io is None and any(kept[IO:IO_END]):
        problems.append("I/O was never banked in, so RAM under it cannot be checked")
    bad = [a for a in range(MEM) if kept[a] and ram[a] != target[a]]
    if bad:
        first = ", ".join(f"${a:04X}" for a in bad[:8])
        problems.append(f"{len(bad)} kept bytes differ from the target, first: {first}")
    want = {k: cpu[k] for k in ("a", "x", "y", "sp", "pc")}
    got = {"a": core.a, "x": core.x, "y": core.y, "sp": core.sp, "pc": core.pc}
    problems += [
        f"{k.upper()} is ${got[k]:02X}, not ${v:02X}" for k, v in want.items() if got[k] != v
    ]
    if (core.p ^ cpu["p"]) & 0xCF:
        problems.append(f"P is ${core.p:02X}, not ${cpu['p']:02X}")
    port = restore.get("port") or {}
    if (core.mem[0], core.mem[1]) != (port.get("dir", 0x2F), port.get("data", 0x37)):
        problems.append(f"processor port is ${core.mem[0]:02X}/${core.mem[1]:02X}")
    expect = code(restore, False)[1]
    expect.update(
        {0xD800 + i: v & 0x0F for i, v in enumerate((restore.get("colour") or [])[:1024])}
    )
    wrong = [a for a, v in expect.items() if run.io.get(a) != v]
    if wrong:
        first = ", ".join(f"${a:04X}" for a in sorted(wrong)[:8])
        problems.append(f"{len(wrong)} I/O registers not written as expected, first: {first}")
    return problems


def build_runnable(
    target: bytes,
    keep: Iterable[int] | bytes | bytearray,
    fills: list[tuple[int, int, int]],
    restore: dict[str, Any],
    cpu: dict[str, int],
    workdir: Path,
    *,
    junk: int = 0x02,
) -> tuple[bytes, Plan]:
    """Build the launcher PRG (with its $0801 load address) and the plan it was built from.

    Raises LauncherError when the kept bytes do not fit, when no place for the trampoline
    exists, when KickAssembler fails, or when executing the result does not reproduce `target`.
    """
    builder = _Builder(target, keep, fills, restore, cpu, junk & 0xFF)
    layout = builder.plan()
    plan = builder.to_plan(layout)
    workdir.mkdir(parents=True, exist_ok=True)
    main = workdir / "launcher.asm"
    main.write_text(builder.source(layout))
    result = toolchain.assemble(main, workdir)
    if not result.ok or result.prg is None:
        raise LauncherError("KickAssembler failed on launcher.asm: " + "; ".join(result.errors))
    prg = result.prg.read_bytes()
    if len(prg) != plan.prg_size or prg[:2] != b"\x01\x08" or not prg.endswith(layout.stream):
        raise LauncherError(f"launcher.prg is {len(prg)} bytes, planned {plan.prg_size}")
    for garbage in (0xA5, 0x5A):
        problems = check_runnable(prg, builder.target, builder.kept, restore, cpu, plan, garbage)
        if problems:
            raise LauncherError(
                f"self-check failed (garbage ${garbage:02X}): " + "; ".join(problems)
            )
    return prg, plan

"""The behaviour comparison: the original input and a runnable build run side by side, and
what differs between them afterwards (`rc64 verify --run`).

Two machines are started, the original from the input's machine state (a snapshot as saved, a
cartridge at its reset vector) and the build from its file (a snapshot build's PRG as `LOAD`
and `RUN` leave it, a cartridge at its reset vector). A snapshot build runs its launcher
first: the frames are counted from the **handover**, the launcher's `RTI` landing on the
snapshot's PC with the snapshot's stack pointer (the PC alone is not enough: the launcher sits
at `$080D`, where a program may start too). A launcher that has not handed over after
`compare_machine.HANDOVER_FRAMES` frames fails the comparison by name
(`launcher_never_handed_over`). Both sides then run the same number of frames with the same
input script.

**What is compared**, where both runs ended: the CPU registers at the handover; every RAM
byte the build keeps (its keep set, recorded by `rc64 build --target` in
`build/<target>.json`); the text screen wherever `$DD00` and `$D018` put it, kept or not;
colour RAM; `$00/$01`; the chip registers; where each run stopped and the routine its PC is
in. Chip registers on the machine recorder are the values last written (the raster compare
latch at `$D011/$D012`, the SID's write-only registers, the CIA timer latches, the CIA
interrupt masks as the writes to `$DC0D/$DD0D` leave them, the control registers without
their load strobe), which is more than a real machine reads back. Not compared: the time of
day clocks, the serial registers, the collision latches, anything the timed machine has no
state for. A chip the input snapshot holds no state for (`unknown_cells`: a snapshot made
without its module) starts at zero on the machine and as the launcher leaves it in the build,
and neither is the original's state: its cells are compared only once the original writes
them, and a note says how many that was.

**Classes.** A difference is `timing` only when the instruction that last wrote the cell in
*each* run stored a register holding a value read from the raster (`$D011`, `$D012`), a CIA
timer (`$DC04-$DC07`, `$DD04-$DD07`) or the SID's oscillator and envelope outputs (`$D41B`,
`$D41C`) within the frames compared. The taint goes from the read into A, X or Y, follows
transfers and arithmetic between them, and ends at one store: a value loaded back from a
tainted cell, pulled from the stack or decided by a branch on such a read is not tainted.
That errs one way only: a timing difference may be listed as `behaviour`, never the reverse.
Every other difference is `behaviour`.

**Cells the launcher cannot restore** (its `RTI` frame and its trampoline, `clobbered` in the
build's record) hold other bytes than the original's at the handover. Such a cell is compared
like any other once either run writes it. One that a run reads (or executes) first is a
`behaviour` difference. One that neither run touched in the frames compared is not compared:
it is counted and listed as `unrestored`, never left out silently.

**The clocks.** On the machine recorder (`rc64.trace.compare_machine`) the build's clock is
set to the original's at the handover (`raster` moves the build's raster counter by whole
lines, for tests), so equal state gives equal runs: the machine recorder shows what the build
does differently, not what a launcher's different timing does. The VICE path
(`rc64.trace.compare_vice`) does not align anything.
"""

from __future__ import annotations

import functools
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rc64.analyze.data.memory_roles import fold_io
from rc64.trace import inputs

IO = 0x10000  # added to an address: the chip register there, not the RAM under it
INTERRUPT = -1  # the "instruction" that pushes an interrupt's return address and status
LISTED = 50  # differences kept in the saved result
TIMING = frozenset(
    IO | a for a in (0xD011, 0xD012, 0xD41B, 0xD41C, *range(0xDC04, 0xDC08), *range(0xDD04, 0xDD08))
)
_STORES = {"sta": "a", "stx": "x", "sty": "y", "pha": "a", "shx": "x", "shy": "y"}
_BOTH = ("sax", "sha", "tas")  # stores of A & X
_INTO_A = ("adc", "sbc", "usbc", "and", "ora", "eor", "slo", "rla", "sre", "rra", "isc")
Writer = tuple[int, str, bool]  # the instruction's address, its mnemonic, tainted?
Routine = Callable[[int], str]


class CompareError(RuntimeError):
    """The comparison could not be made; `reason` names why."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(f"{reason}: {detail}")
        self.reason, self.detail = reason, detail


@functools.cache
def _io_keys() -> tuple[int, ...]:
    return tuple(IO | fold_io(0xD000 + i)[0] for i in range(0x1000))


def io_key(addr: int) -> int:
    """The cell of the chip register at `addr`, mirrors folded."""
    return _io_keys()[addr - 0xD000]


def cell_name(key: int) -> str:
    if key >= IO:
        return f"${key - IO:04X}"
    return f"${key:04X}" + (" (RAM under I/O)" if 0xD000 <= key < 0xE000 else "")


class Watch:
    """Per written cell, the instruction that wrote it last and whether the value it stored
    came from a timing register (see the module docstring)."""

    def __init__(self) -> None:
        self.last: dict[int, Writer] = {}
        self.a = self.x = self.y = False
        self.pc, self.mn, self.hit, self.open = INTERRUPT, "", False, False

    def begin(self, pc: int, mn: str) -> None:
        if self.open:
            self.end()
        self.pc, self.mn, self.hit, self.open = pc, mn, False, True

    def read(self, key: int) -> None:
        if key in TIMING:
            self.hit = True

    def write(self, key: int) -> None:
        mn = self.mn
        reg = _STORES.get(mn)
        if reg is not None:
            tainted = bool(getattr(self, reg))
        else:
            tainted = mn in _BOTH and (self.a or self.x)
        self.last[key] = (self.pc, mn, tainted)

    def end(self) -> None:
        """The instruction has run: where its result leaves the taint."""
        mn, hit = self.mn, self.hit
        self.open = False
        if mn == "lda" or mn == "pla":
            self.a = hit
        elif mn == "ldx":
            self.x = hit
        elif mn == "ldy":
            self.y = hit
        elif mn == "lax" or mn == "las":
            self.a = self.x = hit
        elif mn in _INTO_A:
            self.a = self.a or hit
        elif mn == "tax":
            self.x = self.a
        elif mn == "tay":
            self.y = self.a
        elif mn == "txa":
            self.a = self.x
        elif mn == "tya":
            self.a = self.y
        elif mn == "tsx":
            self.x = False
        elif mn == "ane":
            self.a = self.a or self.x
        elif mn == "lxa":
            self.x = self.a
        elif mn == "sbx":
            self.x = self.a or self.x

    def interrupt(self) -> None:
        """What is written next is an interrupt's entry, not an instruction's store."""
        if self.open:
            self.end()
        self.pc, self.mn = INTERRUPT, ""


@dataclass
class State:
    """One side where its run ended, in the terms the two are compared in."""

    ram: bytes  # the 64 KB of RAM
    port: tuple[int, int]  # $00, $01
    regs: dict[int, int]  # compared chip cells by key (`IO | address`)
    pc: int
    cpu0: dict[str, int]  # the registers at the handover
    stop: tuple[str, int, str]  # reason, PC, detail
    frames: int  # frames run
    last: dict[int, Writer]
    first_read: set[int] = field(default_factory=set)  # unrestored cells read before written
    ram0: dict[int, int] = field(default_factory=dict)  # those cells at the handover
    io0: dict[int, int] = field(default_factory=dict)  # chip cells at the handover (VICE)

    def screen(self) -> int:
        """Where `$DD00` and `$D018` put the text screen."""
        bank = ~self.regs.get(IO | 0xDD00, 3) & 3
        return bank << 14 | (self.regs.get(IO | 0xD018, 0x10) >> 4 & 0x0F) << 10


@dataclass
class Diff:
    cell: str
    kind: str  # cpu | run | pc | port | register | colour | screen | ram
    original: str
    build: str
    cls: str  # timing | behaviour
    writer_original: str | None = None  # None: not written in the frames compared
    writer_build: str | None = None
    note: str = ""

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "cell": self.cell,
            "kind": self.kind,
            "original": self.original,
            "build": self.build,
            "class": self.cls,
            "writer_original": self.writer_original,
            "writer_build": self.writer_build,
        }
        if self.note:
            out["note"] = self.note
        return out


@dataclass
class Result:
    target: str
    backend: str
    frames: int
    ran: int  # frames both sides ran
    script: dict[str, Any] | None
    handover: dict[str, Any]
    diffs: list[Diff]
    compared: dict[str, int]  # cells compared by kind
    unrestored: list[int]  # launcher cells neither run touched: not compared
    stops: dict[str, dict[str, Any]]
    notes: list[str] = field(default_factory=list)

    def count(self, cls: str) -> int:
        return sum(1 for d in self.diffs if d.cls == cls)

    @property
    def complete(self) -> bool:
        """Did the original run every frame asked for (or stop of its own accord)?"""
        return self.stops["original"]["reason"] in ("frames", "jam")

    def verdict(self) -> str:
        if self.count("behaviour"):
            return "behaviour"
        if not self.complete:
            return "incomplete"
        return "timing" if self.diffs else "equal"


# ---- comparing -----------------------------------------------------------------------------------


def _writer(w: Writer | None) -> str | None:
    if w is None:
        return None
    return "interrupt entry" if w[0] == INTERRUPT else f"${w[0]:04X} {w[1]}"


def _kind(key: int, screens: set[int]) -> str:
    if key >= IO:
        return "colour" if 0xD800 <= key - IO < 0xDC00 else "register"
    if key < 2:
        return "port"
    return "screen" if any(s <= key < s + 1000 for s in screens) else "ram"


def diff(
    o: State,
    b: State,
    keep: bytes | bytearray,
    unrestored: list[int],
    routine: Routine,
    unknown: frozenset[int] = frozenset(),
) -> tuple[list[Diff], dict[str, int], list[int]]:
    """(every difference, cells compared by kind, launcher cells not compared). A chip cell in
    `unknown` (the input holds no state for it) is compared only once the original writes it."""
    out: list[Diff] = []
    for r in ("a", "x", "y", "sp", "p"):
        v0, v1 = o.cpu0.get(r, 0), b.cpu0.get(r, 0)
        if v0 != v1:
            note = "at the handover"
            out.append(Diff(r.upper(), "cpu", f"${v0:02X}", f"${v1:02X}", "behaviour", note=note))
    for k in sorted(o.io0.keys() & b.io0.keys()):
        if o.io0[k] != b.io0[k]:
            h0, h1 = f"${o.io0[k]:02X}", f"${b.io0[k]:02X}"
            note = "at the handover: the launcher did not restore it"
            out.append(Diff(cell_name(k), "register", h0, h1, "behaviour", note=note))

    def stopped(s: State) -> str:
        return f"frame {s.frames}: {s.stop[0]}" + (
            f" at ${s.stop[1]:04X}" if s.stop[0] != "frames" else ""
        )

    if stopped(o) != stopped(b):
        notes = [f"{n}: {s.stop[2]}" for n, s in (("original", o), ("build", b)) if s.stop[2]]
        out.append(Diff("run", "run", stopped(o), stopped(b), "behaviour", note="; ".join(notes)))
    ro, rb = routine(o.pc), routine(b.pc)
    if ro != rb:
        out.append(Diff("PC", "pc", f"{ro} (${o.pc:04X})", f"{rb} (${b.pc:04X})", "behaviour"))
    screens = {o.screen(), b.screen()}
    mask = bytearray(keep)
    for s in screens:
        for a in range(s, s + 1000):
            mask[a & 0xFFFF] = 1
    mask[0] = mask[1] = 0
    skipped: list[int] = []
    for a in unrestored:
        if a < 2 or not mask[a] or a in o.last or a in b.last:
            continue
        mask[a] = 0  # decided here, not by the bytes at the end
        v0, v1 = o.ram0.get(a, o.ram[a]), b.ram0.get(a, b.ram[a])
        if v0 == v1:
            continue
        if a in o.first_read or a in b.first_read:
            out.append(
                Diff(
                    cell_name(a),
                    _kind(a, screens),
                    f"${v0:02X}",
                    f"${v1:02X}",
                    "behaviour",
                    note="read before anything wrote it: the launcher does not restore this cell",
                )
            )
        else:
            skipped.append(a)
    cells: list[tuple[int, int, int]] = [(0, o.port[0], b.port[0]), (1, o.port[1], b.port[1])]
    cells += [(k, v, b.regs.get(k, -1)) for k, v in sorted(o.regs.items())]
    cells += [(a, o.ram[a], b.ram[a]) for a in range(2, 0x10000) if mask[a]]
    compared = {"port": 0, "register": 0, "colour": 0, "screen": 0, "ram": 0}
    for key, v0, v1 in cells:
        if key in unknown and key not in o.last:
            continue
        kind = _kind(key, screens)
        compared[kind] += 1
        if v0 == v1:
            continue
        wo, wb = o.last.get(key), b.last.get(key)
        timing = wo is not None and wb is not None and wo[2] and wb[2]
        out.append(
            Diff(
                cell_name(key),
                kind,
                f"${v0:02X}",
                f"${v1:02X}" if v1 >= 0 else "not read",
                "timing" if timing else "behaviour",
                _writer(wo),
                _writer(wb),
            )
        )
    return out, compared, skipped


def result(
    o: State,
    b: State,
    handover: dict[str, Any],
    keep: bytes | bytearray,
    unrestored: list[int],
    routine: Routine,
    target: str,
    backend: str,
    frames: int,
    script: inputs.Script | None,
    unknown: dict[str, frozenset[int]] | None = None,
) -> Result:
    """`unknown`: the chip cells the input holds no state for, by chip (`unknown_cells`)."""
    cells = frozenset().union(*(unknown or {}).values())
    diffs, compared, skipped = diff(o, b, keep, unrestored, routine, cells)
    notes = [
        f"the input holds no {chip} state: its {len(keys)} registers are compared only where "
        f"the original writes them ({sum(1 for k in keys if k in o.last)} here)"
        for chip, keys in (unknown or {}).items()
    ]
    stops = {
        name: {"reason": s.stop[0], "pc": f"${s.stop[1]:04X}", "frame": s.frames}
        | ({"detail": s.stop[2]} if s.stop[2] else {})
        for name, s in (("original", o), ("build", b))
    }
    return Result(
        target,
        backend,
        frames,
        min(o.frames, b.frames),
        script.to_json() if script is not None else None,
        handover,
        diffs,
        compared,
        skipped,
        stops,
        notes,
    )


def _chip_cells() -> dict[str, frozenset[int]]:
    """The compared cells of each chip (as `compare_machine.Side.state` keeps them)."""
    cia = (*range(8), 13, 14, 15)
    return {
        "VIC-II": frozenset(IO | 0xD000 + r for r in range(0x2F) if r not in (0x1E, 0x1F)),
        "SID": frozenset(IO | 0xD400 + r for r in range(0x19)),
        "colour RAM": frozenset(IO | 0xD800 + i for i in range(0x400)),
        "CIA 1": frozenset(IO | 0xDC00 + r for r in cia),
        "CIA 2": frozenset(IO | 0xDD00 + r for r in cia),
    }


def unknown_cells(data: bytes, fmt: str) -> dict[str, frozenset[int]]:
    """The chips a snapshot holds no state for, with their compared cells. The machine starts
    such a chip at zero, which is no more the original's state than what the launcher leaves
    (the post-boot setup), so neither is compared until the original writes the cell. A
    cartridge starts at its reset vector with every chip as power-on leaves it: none."""
    if fmt != "vsf":
        return {}
    from rc64.load import vsf  # noqa: PLC0415

    snap = vsf.parse(data)
    have = {
        "VIC-II": snap.vic,
        "SID": snap.sid,
        "colour RAM": snap.colour,
        "CIA 1": snap.cia1,
        "CIA 2": snap.cia2,
    }
    return {chip: keys for chip, keys in _chip_cells().items() if not have[chip]}


# ---- a workspace's build -------------------------------------------------------------------------


@dataclass
class Built:
    """A runnable build as `rc64 build --target` recorded it (`build/<target>.json`)."""

    target: str
    path: Path
    data: bytes
    keep: bytearray  # 1 for every address the build keeps
    clobbered: list[int]
    source_digest: str | None


def built(ws: Any, target: str) -> Built:
    """The build of `target` (found by `rc64.trace.builds.find`) and its record;
    `CompareError("not_built")` without them."""
    from rc64.trace import builds  # noqa: PLC0415

    hint = f"run `rc64 build --target {target}`"
    try:
        found = builds.find(ws, target)
    except builds.BuildError as exc:
        raise CompareError("not_built", str(exc)) from exc
    meta = ws.build_dir / f"{target}.json"
    if not meta.is_file():
        raise CompareError("not_built", f"no build/{meta.name}: {hint}")
    rec = json.loads(meta.read_text())
    if rec.get("output") != found.path.name:
        raise CompareError("not_built", f"build/{meta.name} is not of {found.path.name}: {hint}")
    keep = bytearray(0x10000)
    for s, e in rec["keep"]:
        keep[s:e] = b"\x01" * (e - s)
    return Built(
        target, found.path, found.data, keep, list(rec["clobbered"]), rec.get("source_digest")
    )


def routines(facts: Any) -> Routine:
    """Address -> the routine it is in (its record id), else the page it lies in."""
    from rc64.analyze.util import parse_hex  # noqa: PLC0415

    spans = sorted(
        (parse_hex(s), parse_hex(e), r.id) for r in facts.of("routine") for s, e in r.data["ranges"]
    )

    def at(pc: int) -> str:
        for s, e, rid in spans:
            if s <= pc < e:
                return str(rid)
        return f"no routine, page ${pc >> 8:02X}"

    return at

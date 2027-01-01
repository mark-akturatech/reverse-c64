"""The booted start of a PRG: the machine as power-on, `LOAD` and `RUN` leave it when the
program's first instruction is next, run on the timed machine (`rc64.trace.timed`) with the
installed ROM images. No emulator is started.

The KERNAL's reset and BASIC's cold start fill the zero page and the work areas at `$0200`
to `$03FF`; `RUN` (or a typed `SYS` for a program that is not a BASIC program) then runs the
BASIC lines before the `SYS`, which may leave values the program relies on. The cells of the
result are the ones that hold whatever the user did before `RUN`:

- a cell that changes at READY while time passes, a `PRINT` runs or a `LOAD` from a device
  that is not there fails (the jiffy clock, the cursor, BASIC's temporaries, the input and
  keyboard buffers, the file cells), is left out;
- so is a cell whose most specific KB record names KERNAL or BASIC I/O (`kernal-io`, `tape`,
  `iec-bus`, `fastloaders`): a real `LOAD` from tape or disk leaves other values there (the
  device number, the end address); or the machine model (`pal-ntsc`: the PAL flag, which the
  timed machine, with no raster interrupt at the KERNAL's test line, always leaves 0);
- the stack page, the processor port and the PRG's own bytes are left out (the image and the
  KB seed hold those).

The PRG goes into RAM at every address it covers (`inject`), the RAM under the I/O area too:
the chips keep the registers the boot left.

The registers at the program's first instruction are what the `SYS` loads from `$030C`-`$030F`
and where BASIC's stack stands, also kept only when those cells are stable.
"""

from __future__ import annotations

import copy
import functools
import gzip
import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from rc64 import kbdata
from rc64.trace.timed import FRAME, Timed, TimedError

READY_LOOP = (0xE5CD, 0xE5D4)  # BASIC's wait for a key at READY
# the cells a LOAD leaves the end of the file in: VARTAB, ARYTAB and STREND, and the KERNAL's own
# end address, which a packer reads to find the last packed byte
LOAD_ENDS = (0x2D, 0x2F, 0x31, 0xAE)
RUN_STEPS = 8_000_000  # BASIC lines before the SYS (a sine table in BASIC takes ~6M)
# a real LOAD from tape or disk leaves other values there; the machine model (PAL or NTSC)
IO_TOPICS = frozenset({"kernal-io", "tape", "iec-bus", "fastloaders", "pal-ntsc"})
SYS_REGS = range(0x030C, 0x0310)  # A, X, Y and P the SYS loads


@dataclass
class Booted:
    cells: dict[int, int] = field(default_factory=dict)
    cpu: dict[str, int] = field(default_factory=dict)
    flags: dict[str, int] = field(default_factory=dict)
    reached: bool = False
    detail: str = ""
    dropped: dict[str, int] = field(default_factory=dict)

    def to_json(self) -> dict[str, object]:
        return {
            "reached": self.reached,
            "detail": self.detail,
            "kept": len(self.cells),
            "dropped": dict(sorted(self.dropped.items())),
        }


def _type(m: Timed, text: bytes) -> None:
    for i, ch in enumerate(text):
        m.write(0x0277 + i, ch)
    m.write(0xC6, len(text))


def _to_ready(m: Timed, steps: int = 3_000_000) -> bool:
    """Run until BASIC waits for a key again with the keyboard buffer empty."""
    m.run(FRAME)  # (out of the wait loop first)
    for _ in range(steps):
        if READY_LOOP[0] <= m.pc <= READY_LOOP[1] and m.ram[0xC6] == 0:
            return True
        if m.steps % FRAME == 0 and m.steps and not m.flags["i"]:
            m.irq()
        m.step()
    return False


@functools.cache
def _io_cells() -> frozenset[int]:
    """Cells below `$0400` whose most specific KB record names a KERNAL or BASIC I/O topic."""
    best: dict[int, tuple[int, bool]] = {}
    for r in kbdata.records():
        lo_s, _, hi_s = r["key"].partition("-")
        lo, hi = int(lo_s, 16), int(hi_s or lo_s, 16)
        if lo >= 0x400:
            continue
        io = bool(IO_TOPICS & set(r.get("topics") or ()))
        for a in range(lo, min(hi, 0x3FF) + 1):
            if a not in best or hi - lo < best[a][0]:
                best[a] = (hi - lo, io)
    return frozenset(a for a, (_w, io) in best.items() if io)


STATE = ("a", "x", "y", "sp", "pc", "steps", "halted", "port", "cia1_mask", "vic_irq")


def _cache_file(key: str, kind: str = "ready") -> Path:
    """The READY machine for these ROMs and this rc64 source, kept between runs: booting costs
    about a second, and the machine depends on nothing else."""
    from rc64.analyze.cache import source_hash  # noqa: PLC0415

    root = os.environ.get("RC64_CACHE_DIR") or os.path.join(
        os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "rc64"
    )
    tag = hashlib.sha256((key + source_hash()).encode()).hexdigest()[:24]
    return Path(root) / f"{kind}-{tag}.json.gz"


def _save(m: Timed, moved: frozenset[int], path: Path) -> None:
    obj = {k: getattr(m, k) for k in STATE}
    obj |= {"flags": m.flags, "icr": {str(k): v for k, v in m.icr.items()}}
    obj |= {k: bytes(getattr(m, k)).hex() for k in ("ram", "io", "colour")}
    obj["moved"] = sorted(moved)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_bytes(gzip.compress(json.dumps(obj).encode(), mtime=0))
        tmp.replace(path)
    except OSError:
        pass  # (no cache: the next run boots again)


def _load(rom: dict[str, bytes], path: Path) -> tuple[Timed, frozenset[int]] | None:
    try:
        obj = json.loads(gzip.decompress(path.read_bytes()))
        m = Timed(rom)
        for k in STATE:
            setattr(m, k, obj[k])
        m.flags = dict(obj["flags"])
        m.icr = {int(k): v for k, v in obj["icr"].items()}
        for k in ("ram", "io", "colour"):
            getattr(m, k)[:] = bytes.fromhex(obj[k])
        m._view()
        return m, frozenset(obj["moved"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


@functools.cache
def _ready(key: str, rom_items: tuple[tuple[str, bytes], ...]) -> tuple[Timed, frozenset[int]]:
    """The machine at READY and the cells user activity at READY changes (`key`: the ROMs)."""
    path = _cache_file(key)
    got = _load(dict(rom_items), path)
    if got is not None:
        return got
    m = Timed(dict(rom_items))
    m.boot()
    before = bytes(m.ram[:0x400])
    moved: set[int] = set()
    for line in (b'?1:?"X"\r', b'LOAD"*",8\r'):
        m.run(3 * FRAME)
        _type(m, line)
        if not _to_ready(m):
            raise TimedError(f"BASIC did not come back to READY after {line!r}")
        now = bytes(m.ram[:0x400])
        moved |= {a for a in range(0x400) if now[a] != before[a]}
        before = now
    _save(m, frozenset(moved), path)
    return m, frozenset(moved)


def inject(m: Timed, load: int, body: bytes) -> None:
    """The file's bytes into RAM at every address they cover, the RAM under the ROMs and under
    the I/O area too, the chips keeping their registers: as VICE's autostart injects a PRG. (The
    KERNAL's own `LOAD` stores with I/O visible, so a file over `$D000-$DFFF` is meant for a
    loader that banks it out, and its bytes belong in RAM, where the analysis reads them.) A
    file over `$00/$01` sets the port as a store would."""
    end = min(load + len(body), 0x10000)
    for a in range(load, min(end, 2)):
        m.write(a, body[a - load])
    lo = max(load, 2)
    m.ram[lo:end] = body[lo - load : end - load]
    m._view()


def machine(
    prg: bytes, entry: int, rom: dict[str, bytes], basic: bool
) -> tuple[Timed | None, str, frozenset[int], bytes]:
    """The machine at `entry` after a boot, `LOAD` and `RUN` (when `basic`, else a typed
    `SYS entry`): (machine or None, why not, the cells READY activity moves, the RAM as `LOAD`
    left it)."""
    if any(k not in rom for k in ("basic", "kernal")):
        return None, "the BASIC or KERNAL ROM image is not installed", frozenset(), b""
    key = hashlib.sha256(rom["basic"] + rom["kernal"]).hexdigest()
    try:
        ready, moved = _ready(key, tuple(sorted(rom.items())))
    except TimedError as exc:
        return None, str(exc), frozenset(), b""
    m = copy.deepcopy(ready)
    load = prg[0] | prg[1] << 8
    body = prg[2:]
    end = load + len(body)
    inject(m, load, body)
    for z in LOAD_ENDS:
        m.write(z, end & 0xFF)
        m.write(z + 1, end >> 8 & 0xFF)
    line = b"RUN\r" if basic else f"SYS{entry}\r".encode()
    m.run(FRAME)
    loaded = bytes(m.ram)
    _type(m, line)
    if not m.run(RUN_STEPS, stop=entry):
        why = f"{line[:-1].decode()} did not reach ${entry:04X} in {RUN_STEPS:,} steps"
        return None, why, moved, loaded
    return m, "", moved, loaded


def typed(prg: bytes, rom: dict[str, bytes], line: bytes) -> Timed:
    """The machine at READY with the PRG in memory and `line` typed, about to read it: a BASIC
    program with no `SYS` runs from here (`TimedError` when the ROMs are missing)."""
    if any(k not in rom for k in ("basic", "kernal")):
        raise TimedError("the BASIC or KERNAL ROM image is not installed")
    key = hashlib.sha256(rom["basic"] + rom["kernal"]).hexdigest()
    m = copy.deepcopy(_ready(key, tuple(sorted(rom.items())))[0])
    load, end = prg[0] | prg[1] << 8, (prg[0] | prg[1] << 8) + len(prg) - 2
    inject(m, load, prg[2:])
    for z in LOAD_ENDS:
        m.write(z, end & 0xFF)
        m.write(z + 1, end >> 8 & 0xFF)
    m.run(FRAME)
    _type(m, b"\x93")  # (the screen cleared of what the boot typed)
    m.run(2 * FRAME)
    _type(m, line)
    return m


def booted(prg: bytes, entry: int, rom: dict[str, bytes], basic: bool) -> Booted:
    """The stable cells and registers at `entry` of `machine` (`reached` False: no seed).
    Kept between runs per program, ROM set and rc64 source: the BASIC lines before a `SYS`
    can take seconds (a sine table computed in BASIC), and the answer depends on nothing else."""
    if not all(k in rom for k in ("basic", "kernal")):
        return _booted(prg, entry, rom, basic)
    key = hashlib.sha256(
        rom["basic"] + rom["kernal"] + rom.get("chargen", b"") + prg + f"{entry}:{basic}".encode()
    ).hexdigest()
    path = _cache_file(key, "booted")
    try:
        obj = json.loads(gzip.decompress(path.read_bytes()))
        return Booted(
            {int(k): v for k, v in obj["cells"].items()},
            obj["cpu"],
            obj["flags"],
            obj["reached"],
            obj["detail"],
            obj["dropped"],
        )
    except (OSError, ValueError, KeyError, TypeError):
        pass
    out = _booted(prg, entry, rom, basic)
    obj = {**out.__dict__, "cells": {str(k): v for k, v in out.cells.items()}}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_bytes(gzip.compress(json.dumps(obj).encode(), mtime=0))
        tmp.replace(path)
    except OSError:
        pass
    return out


def _booted(prg: bytes, entry: int, rom: dict[str, bytes], basic: bool) -> Booted:
    out = Booted()
    m, out.detail, moved, loaded = machine(prg, entry, rom, basic)
    if m is None:
        return out
    load = prg[0] | prg[1] << 8
    end = load + len(prg) - 2
    out.reached = True
    io = _io_cells()
    drop = {"moved": 0, "io": 0, "loaded": 0}
    for a in list(range(0x02, 0x100)) + list(range(0x200, 0x400)):
        if load <= a < end:
            drop["loaded"] += 1
        elif a in moved:
            drop["moved"] += 1
        elif a in io:
            drop["io"] += 1
        else:
            out.cells[a] = m.ram[a]
    # what the BASIC lines before the SYS wrote above the work areas (a table they POKE), but
    # the screen, where the output lands on whatever line the cursor was
    screen = m.ram[0x0288] << 8
    for a in range(0x0400, 0x10000):
        if m.ram[a] != loaded[a]:
            if screen <= a < screen + 0x400:
                drop["screen"] = drop.get("screen", 0) + 1
            else:
                out.cells[a] = m.ram[a]
    out.dropped = drop
    if all(a in out.cells for a in SYS_REGS):
        out.cpu = {"a": m.a, "x": m.x, "y": m.y, "sp": m.sp}
        out.flags = dict(m.flags)
    return out

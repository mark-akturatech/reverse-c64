"""The `vice` backend: VICE on a virtual display (`rc64.trace.vice.display`), driven through
its binary monitor from the session's machine (probe-vice design V3 to V5). Results are
`observed`.

A step writes the session's machine without its `RC64TIMED` module (only rc64's timed machine
reads it) and its `RC64ORIGIN` (the module `rc64 unpack` and `rc64 load` add), with nothing
held on the keyboard or the control ports (`vsf.released`: a step's input is its own), and
undumps it. Then it runs the machine as the VICE recorder does: the emulator advances a
counted number of instructions, the CPU history since the last poll is read (`Capture.poll`,
which fails the step rather than lose an instruction), and the frame is the CPU clock since
the step's first instruction after the undump over the PAL frame's cycles (`Capture.now`).
Advances shrink towards the next frame end, so the sticks (the monitor's joyport command) and
the watches (read with the memory command) land within `NEAR` cycles of it; keys and port 2's
stick are held in the machine at their frame (a dump and an undump, `send.py`).

A watch named by `--exact` gets a store checkpoint over its range, so the emulator stops at the
write and the change carries the writing instruction (`watch_mode: exact`); the others are read
at frame ends (`frame_end`). `--until pc=$ADDR` sets an exec checkpoint; `--until return` is
refused by name. At the stop the registers, the picture (the monitor's display, cropped to the
rendered picture's 384 by 272, `captured`) and the machine (`dump`, read back) are taken. RAM
`written` is the bytes that differ at the stop (the history gives no store values); `assumed` is
empty: this is the real machine.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import time
from pathlib import Path
from typing import Any

from rc64.analyze.state import banking
from rc64.load import vsf
from rc64.probe import picture, ran, watch
from rc64.probe.backends import BackendError, StepOutcome, StepRequest
from rc64.probe.machine import Machine, MachineError
from rc64.render import png
from rc64.trace import inputs
from rc64.trace.vice import capture, display
from rc64.trace.vice.monitor import JAM, STOPPED, Item, Monitor, MonitorError, MonitorTimeout

DEFAULT_FRAMES = 1
_SP_AFTER = {ran.JMP_IND: 0, ran.RTS: 2, ran.RTI: 3}


class _Reader:
    """Reads watches from the monitor: chip registers from the I/O bank, the rest from RAM."""

    def __init__(self, mon: Monitor) -> None:
        self.mon = mon
        try:
            banks = mon.banks_available()
        except MonitorError:
            banks = {}  # (the CPU's view for everything)
        self.bank = {"ram": banks.get("ram", 0), "io": banks.get("io", 0)}
        self.now: dict[tuple[str, int], int] = {}

    def load(self, watches: list[watch.Watch]) -> None:
        for w in watches:
            a = w.start
            while a <= w.end:
                space = "io" if watch.chip(a) is not None else "ram"
                b = a
                while b < w.end and ("io" if watch.chip(b + 1) is not None else "ram") == space:
                    b += 1
                got = self.mon.memory_get(a, b, self.bank[space])
                for i, v in enumerate(got):
                    c = watch.chip(a + i)
                    self.now[(space, c if c is not None else a + i)] = v
                a = b + 1

    def peek(self, space: str, addr: int) -> int:
        return self.now.get((space, addr), 0)


JAMS = frozenset((*range(0x02, 0x80, 0x10), 0x92, 0xB2, 0xD2, 0xF2))  # the opcodes that stop it


def _changed(w: watch.Watcher, reader: _Reader, which: list[watch.Watch], frame: int, steps: int,
             pc: int) -> None:  # fmt: skip
    """Read `which` and tell the watcher where a byte differs from what it last saw."""
    reader.load(which)
    for wt in which:
        if w.read(wt) != w.cur[wt.name]:
            c = watch.chip(wt.start)
            space, key = ("io", c) if c is not None else ("ram", wt.start)
            w.wrote(space, key, frame, steps, pc)


def _store_address(mon: Monitor, item: Item, ram_bank: int) -> int | None:
    """Where the store or read-modify-write instruction of a trace item wrote (None for an
    instruction that writes no memory). `(zp),Y` and `(zp,X)` read their pointer now."""
    from rc64.cpu import opcodes  # noqa: PLC0415

    _clock, _pc, _a, x, y, _sp, raw = item
    if not raw:
        return None
    op = opcodes.info(raw[0])
    if op.mnemonic not in opcodes.WRITES | opcodes.MODIFIES or op.mode not in opcodes.MEMORY_MODES:
        return None
    b1 = raw[1] if len(raw) > 1 else 0
    word = b1 | (raw[2] if len(raw) > 2 else 0) << 8
    if op.mode in ("zp", "abs"):
        return word if op.mode == "abs" else b1
    if op.mode in ("zpx", "zpy"):
        return (b1 + (x if op.mode == "zpx" else y)) & 0xFF
    if op.mode in ("abx", "aby"):
        return (word + (x if op.mode == "abx" else y)) & 0xFFFF
    zp = (b1 + x) & 0xFF if op.mode == "izx" else b1
    lo, hi = (
        mon.memory_get(zp, zp, ram_bank)[0],
        mon.memory_get((zp + 1) & 0xFF, (zp + 1) & 0xFF, ram_bank)[0],
    )
    return ((lo | hi << 8) + (y if op.mode == "izy" else 0)) & 0xFFFF


def _registers(mon: Monitor) -> dict[str, int]:
    names = mon.registers_available()
    regs = mon.registers()
    want = {"a": "A", "x": "X", "y": "Y", "sp": "SP", "pc": "PC", "p": "FL"}
    out = {}
    for k, n in want.items():
        if n not in names:
            raise BackendError(f"the monitor names no register {n}")
        out[k] = regs.get(names[n], 0) & (0xFFFF if k == "pc" else 0xFF)
    return out


def _picture(mon: Monitor) -> bytes:
    d = mon.display()
    x0, y0, iw, ih = d.inner
    left, top = max(0, x0 - picture.LEFT), max(0, y0 - picture.TOP)
    rows = []
    for y in range(top, min(d.height, top + picture.HEIGHT)):
        row = d.pixels[y * d.width + left : y * d.width + min(d.width, left + picture.WIDTH)]
        rows.append(bytearray(v & 0x0F for v in row))
    return png.encode(rows)


def run(
    mon: Monitor,
    machine: Machine,
    request: StepRequest,
    info: dict[str, Any],
    work: Path,
    cycles: int = capture.CYCLES,
) -> StepOutcome:
    """One step on the emulator behind `mon` (started, stopped in its monitor)."""
    try:
        watches, until = watch.from_request(request.options)
        script = inputs.from_json(request.input) if request.input is not None else None
    except (watch.WatchError, inputs.ScriptError) as exc:
        raise BackendError(str(exc)) from None
    if any(u.kind == "return" for u in until):
        raise BackendError(
            "--until return needs the stack pointer at every instruction: VICE is polled "
            "(give pc=$ADDR, or use a machine or sandbox session)"
        )
    by = {w.name: w for w in watches}
    exact_names = list(request.options.get("exact", []))
    bad = [n for n in exact_names if n not in by]
    if bad:
        raise BackendError(f"--exact {', '.join(bad)}: not a watch of this step")
    if request.frames is not None and request.frames < 1:
        raise BackendError("--frames: at least one frame")
    frames = request.frames
    if frames is None and not until and request.max_steps is None:
        frames = DEFAULT_FRAMES
    limit = request.time_limit or watch.DEFAULT_TIME_LIMIT
    started = time.monotonic()
    plain = machine.copy()
    plain.timed = None  # (VICE gets no module it does not know)
    cart = machine.cart()
    banking.set_lines(*(cart[0] if cart else (1, 1)))
    src, out_path = work / "in.vsf", work / "out.vsf"
    src.write_bytes(vsf.released(vsf.without(plain.to_snapshot(), vsf.ORIGIN)))
    try:
        mon.undump(str(src))
        cap = capture.Capture(mon, script, None, cycles)
        reader = _Reader(mon)
        pc_stops = {u.pc for u in until if u.kind == "pc"}
        for a in sorted(pc_stops):
            mon.checkpoint_exec(a, temporary=False)
        exact = [by[n] for n in exact_names]
        for wt in exact:
            mon.checkpoint_store(wt.start, wt.end)
        reader.load(watches)
        w = watch.Watcher(watches, until, reader.peek)
        stores: dict[int, set[int]] = {
            watch._addr(str(t), "--stores"): set() for t in request.options.get("stores", [])
        }
        res = _loop(mon, cap, w, reader, exact, pc_stops, frames, request.max_steps,
                    limit, started, stores)  # fmt: skip
        reason, detail, frame, count, got = res
        cpu = _registers(mon)
        shot = _picture(mon)
        mon.dump(str(out_path))
    except capture.CaptureError as exc:
        raise BackendError(str(exc)) from None
    except MonitorError as exc:
        raise BackendError(f"the binary monitor: {exc}") from None
    try:
        out = Machine.from_snapshot(out_path.read_bytes())
    except (OSError, MachineError) as exc:
        raise BackendError(f"the machine VICE saved: {exc}") from None
    out.timed = None
    written = [a for a in range(2, 0x10000) if out.ram[a] != machine.ram[a]]
    result = watch.result(reason, detail, cpu, frame, count, w, written, {}, {})
    result["frames"] = frame
    result["start_pc"] = f"${machine.cpu['pc']:04X}"
    result["watch_mode"] = {wt.name: "exact" if wt in exact else "frame_end" for wt in watches}
    result.update(got.to_json())
    if stores:  # (where each named instruction stored, value changed or not: a claim's `write`)
        result["stores"] = {f"${pc:04X}": watch.ranges(got_at) for pc, got_at in
                            sorted(stores.items())}  # fmt: skip
    if cap.send.limits:
        result["limits"] = sorted(cap.send.limits)  # (what VICE could not be given exactly)
    return StepOutcome(out, result, shot)


def _loop(
    mon: Monitor,
    cap: capture.Capture,
    w: watch.Watcher,
    reader: _Reader,
    exact: list[watch.Watch],
    pc_stops: set[int],
    frames: int | None,
    max_steps: int | None,
    limit: float,
    started: float,
    stores: dict[int, set[int]] | None = None,
) -> tuple[str, str, int, int, ran.Ran]:
    """Advance until a stop: (reason, detail, frame, instructions, what ran)."""
    got = ran.Ran()
    frame = count = idle = 0
    last: Item | None = None
    plain = [wt for wt in w.watches if wt not in exact]
    cap.apply(0)
    while True:
        if time.monotonic() - started > limit:
            return "time_limit", "", frame, count, got
        left = (frame + 1) * cap.cycles - cap.now()
        n = max(1, min(cap.step, left // capture.MAX_CYCLES))
        if max_steps is not None:
            n = max(1, min(n, max_steps - count))
        mon.advance(n)
        try:
            ev = mon.wait_event((STOPPED, JAM), max(1.0, limit - (time.monotonic() - started)))
        except MonitorTimeout:
            return "time_limit", "the emulator did not finish an advance", frame, count, got
        jam = ev if ev.type == JAM else next((e for e in mon.events if e.type == JAM), None)
        mon.events.clear()
        new = cap.poll(n)  # (sets the run's clock at its first instruction)
        if cap.fold.clock0 is None and new:
            cap.fold.clock0 = new[0][0]
        for item in new:
            if last is not None:
                _note(got, last, item)
            if stores and item[1] in stores:
                at = _store_address(mon, item, reader.bank["ram"])
                if at is not None:
                    stores[item[1]].add(at)
            last = item
            count += 1
        if last is not None:
            got.note(last[1], last[6][0], last[6][1] if len(last[6]) > 1 else 0, last[3])
        idle = 0 if new else idle + 1
        if idle > 3:
            stuck = _registers(mon)["pc"]
            if mon.memory_get(stuck, stuck)[0] in JAMS:  # (its jam event can come late, too)
                return "jam", f"at ${stuck:04X}", frame, count, got
            raise BackendError("the emulator stopped advancing")
        pc = last[1] if last is not None else ev.pc
        if exact and new:
            _changed(w, reader, exact, frame, count, pc)
        seen = (cap.now() + capture.NEAR) // cap.cycles
        if seen > frame and plain:
            _changed(w, reader, plain, frame, count, ev.pc)
        if seen > frame:
            frame = seen
            if frames is not None and frame >= frames:
                return "frames", "", frame, count, got
            cap.apply(frame)
        if jam is not None:
            return "jam", f"at ${jam.pc:04X}", frame, count, got
        if w.hit is not None:
            return w.hit, "", frame, count, got
        # (where the machine is, not what the event says: VICE can have sent a stop more than was
        # waited for, and then every event is the one of the slice before)
        here = _registers(mon)["pc"] if pc_stops and count else None
        if here in pc_stops:
            _changed(w, reader, plain, frame, count, pc)  # (the watches as they are here)
            return f"pc ${here:04X}", "", frame, count, got
        if max_steps is not None and count >= max_steps:
            return "step_budget", "", frame, count, got


def _note(got: ran.Ran, cur: Item, nxt: Item) -> None:
    """The instruction `cur` ran and `nxt` came after it."""
    _clock, pc, _a, x, _y, sp, raw = cur
    op = raw[0] if raw else 0
    b1 = raw[1] if len(raw) > 1 else 0
    got.note(pc, op, b1, x)
    after = _SP_AFTER.get(op)
    if after is not None and nxt[5] == (sp + after) & 0xFF:  # (S-3: an interrupt came first)
        cell = b1 | (raw[2] if len(raw) > 2 else 0) << 8
        got.went(pc, op, cell, nxt[1])


def power_on(crt: Path) -> bytes:
    """The machine as it is switched on with the cartridge image `crt` in it, before its first
    instruction: VICE's own snapshot, which holds the cartridge. Kept per image and emulator."""
    from rc64.trace import profile_store  # noqa: PLC0415

    exe = capture.find()
    st = Path(exe).stat()
    key = hashlib.sha256(crt.read_bytes() + f"{exe} {st.st_size} {st.st_mtime_ns}".encode())
    kept = profile_store.cache_root() / f"cartridge-{key.hexdigest()[:24]}.vsf"
    if kept.is_file():
        return kept.read_bytes()
    with tempfile.TemporaryDirectory(prefix="rc64-probe-") as tmp:
        out = Path(tmp) / "on.vsf"
        try:
            with display.Display(watch.DEFAULT_TIME_LIMIT) as d:
                d.start()
                port = capture.free_port()
                mon = d.start_vice(capture.command_line(exe, port, crt.resolve()), port)
                mon.reset(power_cycle=True)
                mon.dump(str(out))
            data = out.read_bytes()
        except (display.DisplayError, capture.CaptureError, MonitorError, OSError) as exc:
            raise BackendError(f"the cartridge could not be started: {exc}") from None
    kept.parent.mkdir(parents=True, exist_ok=True)
    part = kept.with_suffix(f".{os.getpid()}.tmp")
    part.write_bytes(data)
    part.replace(kept)
    return data


def hung(machine: Machine) -> StepOutcome:
    """The watchdog ended an emulator that stopped answering: the step stops at its time limit
    and keeps the machine it started from (the last one the monitor gave)."""
    m = machine.copy()
    res: dict[str, Any] = {
        "stop": {
            "reason": "time_limit",
            "pc": f"${m.cpu['pc']:04X}",
            "detail": "the emulator stopped answering; the machine is the one the step "
            "started from",
        },
        "registers": watch.registers(m.cpu),
        "timeline": [],
        "written": [],
        "io_written": [],
        "assumed": [],
        "start_pc": f"${m.cpu['pc']:04X}",
        **ran.Ran().to_json(),
    }
    return StepOutcome(m, res)


class ViceBackend:
    name = "vice"
    authority = "observed"

    def available(self) -> tuple[bool, str]:
        gone = display.missing()
        if gone:
            return False, display.why_missing(gone)
        return True, "VICE on a virtual display (Xvfb)"

    def step(self, machine: Machine, request: StepRequest, info: dict[str, Any]) -> StepOutcome:
        limit = request.time_limit or watch.DEFAULT_TIME_LIMIT
        with tempfile.TemporaryDirectory(prefix="rc64-probe-") as tmp:
            try:
                with display.Display(limit) as d:
                    d.start()
                    port = capture.free_port()
                    mon = d.start_vice(capture.command_line(capture.find(), port), port)

                    try:
                        return run(mon, machine, request, info, Path(tmp))
                    except BackendError:
                        if not d.timed_out:
                            raise
                        return hung(machine)
            except (display.DisplayError, capture.CaptureError) as exc:
                raise BackendError(str(exc)) from None

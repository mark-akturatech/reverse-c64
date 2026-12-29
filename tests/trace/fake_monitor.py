"""A stand-in for VICE's binary monitor: a socket server on a free local port that answers
from a recorded script, or from a handler. No emulator is involved anywhere.

`FakeMonitor(script)` takes the exchange as a list of steps, one per command expected:
`(command type, [replies])`, a reply being `reply(type, body)`, `event(type, body)` (sent with
the event id), `CLOSE` (drop the connection) or `SILENT` (send nothing: the client times out).
What arrived is in `received` (type, body), and a command of another type than the step
expects is in `errors`.

`FakeMonitor(handler=...)` asks a callable for the replies instead. `Canned` is such a
handler: an emulator's worth of answers over a canned CPU history, which it makes by running
the program on rc64's own timed machine beforehand. The advance command moves along the
history, the history command returns the items before the place reached (never more than the
history size), memory get returns the memory as it was there.
"""

from __future__ import annotations

import contextlib
import socket
import struct
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from rc64.load import vsf
from rc64.trace import inputs, recorder
from rc64.trace.timed import FRAME
from rc64.trace.vice import monitor
from rc64.trace.vice.monitor import EVENT_ID, Monitor

CLOSE = "close"
SILENT = "silent"
Reply = Any  # (type, error, is_event, body) or CLOSE or SILENT
Handler = Callable[[int, bytes], list[Reply]]


def reply(rtype: int, body: bytes = b"", error: int = 0) -> Reply:
    return (rtype, error, False, body)


def event(rtype: int, body: bytes = b"") -> Reply:
    return (rtype, 0, True, body)


def pc_body(pc: int) -> bytes:
    return struct.pack("<H", pc)


def regs_body(regs: dict[int, int]) -> bytes:
    out = struct.pack("<H", len(regs))
    for rid, v in regs.items():
        out += struct.pack("<BBH", 3, rid, v)
    return out


def names_body(names: dict[str, int]) -> bytes:
    """A registers-available body: {name: id}, every register 16 bits wide here."""
    out = struct.pack("<H", len(names))
    for name, rid in names.items():
        raw = name.encode()
        out += bytes([3 + len(raw), rid, 16, len(raw)]) + raw
    return out


def banks_body(banks: dict[str, int]) -> bytes:
    """A banks-available body: {name: id}."""
    out = struct.pack("<H", len(banks))
    for name, bid in banks.items():
        raw = name.encode()
        out += bytes([3 + len(raw)]) + struct.pack("<H", bid) + bytes([len(raw)]) + raw
    return out


BANKS = {"default": 0, "cpu": 0, "ram": 1, "rom": 2, "io": 3, "cart": 4}  # VICE 3.10's C64


def history_body(items: list[tuple[dict[int, int], int, bytes]]) -> bytes:
    """A CPU history body from (registers by id, clock, instruction bytes) items."""
    out = struct.pack("<I", len(items))
    for regs, clock, raw in items:
        item = regs_body(regs) + struct.pack("<Q", clock) + bytes([len(raw)]) + raw
        out += bytes([len(item)]) + item
    return out


class FakeMonitor:
    def __init__(
        self, script: list[tuple[int, list[Reply]]] | None = None, handler: Handler | None = None
    ) -> None:
        self.script = list(script or [])
        self.handler = handler
        self.received: list[tuple[int, bytes]] = []
        self.errors: list[str] = []
        self.server = socket.socket()
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(1)
        self.port = int(self.server.getsockname()[1])
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()
        self.clients: list[Monitor] = []

    def connect(self, timeout: float = 5.0) -> Monitor:
        mon = Monitor.connect(self.port, wait=5.0, timeout=timeout)
        self.clients.append(mon)
        return mon

    def close(self) -> None:
        for mon in self.clients:
            mon.close()
        with contextlib.suppress(OSError):
            self.server.shutdown(socket.SHUT_RDWR)  # (wakes an accept still waiting)
        self.server.close()
        self.thread.join(timeout=5)

    def __enter__(self) -> FakeMonitor:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _exactly(self, conn: socket.socket, n: int) -> bytes | None:
        buf = b""
        while len(buf) < n:
            got = conn.recv(n - len(buf))
            if not got:
                return None
            buf += got
        return buf

    def _serve(self) -> None:
        try:
            conn, _ = self.server.accept()
        except OSError:
            return
        with conn:
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            while True:
                try:
                    head = self._exactly(conn, 11)
                    if head is None:
                        return
                    stx, api, length, request, ctype = struct.unpack("<BBIIB", head)
                    body = self._exactly(conn, length) if length else b""
                    if body is None:
                        return
                except OSError:
                    return
                if stx != 2 or api != 2:
                    self.errors.append(f"bad header {head.hex()}")
                self.received.append((ctype, body))
                if self.handler is not None:
                    replies = self.handler(ctype, body)
                elif self.script:
                    want, replies = self.script.pop(0)
                    if want != ctype:
                        self.errors.append(f"expected ${want:02X}, got ${ctype:02X}")
                else:
                    self.errors.append(f"unscripted command ${ctype:02X}")
                    replies = [reply(0, b"", 0x83)]
                for r in replies:
                    if r == CLOSE:
                        return
                    if r == SILENT:
                        continue
                    rtype, error, is_event, rbody = r
                    rid = EVENT_ID if is_event else request
                    try:
                        head = struct.pack("<BBIBBI", 2, 2, len(rbody), rtype, error, rid)
                        conn.sendall(head + rbody)
                    except OSError:
                        return


# ---- an emulator's worth of answers --------------------------------------------------------------

REPLY_MAX = 16_362  # history items one VICE 3.10 reply was seen to carry (tmp/owner/dyncov)
REG_IDS = {"A": 0, "X": 1, "Y": 2, "PC": 3, "SP": 4, "FL": 5}
STEP_CYCLES = 3  # the canned clock: three cycles an instruction
CYCLES = FRAME * STEP_CYCLES  # so a frame here is a frame of the timed machine


class _Logging(recorder.Recorder):
    """The machine recorder, keeping what a CPU history would: one item per instruction (the
    registers it starts with, a clock, three bytes at its address) and a log of memory as the
    CPU sees it after every write."""

    def __init__(self, *args: Any, **kw: Any) -> None:
        self.items: list[tuple[int, int, int, int, int, int, bytes]] = []
        self.log: list[tuple[int, int, int | bytes]] = []  # (items so far, address, byte or view)
        super().__init__(*args, **kw)

    def note_exec(self, pc: int, n: int, state: tuple[int | None, ...]) -> None:
        super().note_exec(pc, n, state)
        raw = bytes(self.mem[pc + i & 0xFFFF] for i in range(3))
        clock = len(self.items) * STEP_CYCLES
        self.items.append((clock, pc, self.a, self.x, self.y, self.sp, raw))

    def write(self, addr: int, value: int) -> None:
        super().write(addr, value)
        a = addr & 0xFFFF
        self.log.append((len(self.items), a, bytes(self.mem) if a < 2 else self.mem[a]))


class Canned:
    def __init__(
        self,
        prg: bytes,
        rom: dict[str, bytes],
        frames: int,
        script: inputs.Script | None = None,
        size: int = 1 << 20,
        newest_first: bool = False,
        lag: bool = False,
        lose: int = 0,
        free: int = 0,
        polls: int = 0,
        largest: int = 1 << 22,
        reply_max: int = REPLY_MAX,
    ) -> None:
        """`size`: the history kept; `lag`: the items show the registers after their instruction;
        `lose`: instructions each advance runs beyond its count
        (a history too short for them has a hole); `free`: instructions run between commands
        once the exit command has let the emulator go (`--play`), the connection closing after
        `polls` history commands; `largest`: the largest history size the resource accepts;
        `reply_max`: the most items one history reply carries. As VICE 3.10 does, the history
        command takes its count modulo 65,536 (zero is error $81)."""
        m = _Logging(rom, script)
        m.load_prg(prg)
        self.start_memory = bytes(m.mem)
        self.reason = m.run_frames(frames + 2)[0]
        self.items, self.log = m.items, m.log
        self.machine = m
        self.memory = bytearray(self.start_memory)
        self.logged = 0
        self.at = 0  # history items run so far
        self.size, self.newest_first, self.lag, self.lose = size, newest_first, lag, lose
        self.free, self.polls, self.largest = free, polls, largest
        self.running = False
        self.joy: list[tuple[int, int, int | None]] = []  # (frame, port, value; None: no effect)
        self.keys: list[tuple[int, bytes]] = []
        self.resources: dict[str, int] = {"MonitorChisLines": size}
        self.devices: list[tuple[int, str, int]] = []  # resources set: (frame, name, value)
        self.advances: list[int] = []
        self.history_calls = 0
        self.reply_max = reply_max
        self.asked: list[int] = []  # the counts history commands asked for
        self.reads: list[tuple[int, int, int]] = []  # memory gets: (bank, start, end)
        # machines loaded back: (frame, keys held as (column, row), port 2's stick)
        self.held: list[tuple[int, frozenset[tuple[int, int]], int]] = []

    def frame(self) -> int:
        return self.at // FRAME

    def _regs(self, i: int) -> dict[int, int]:
        """The registers item `i` starts with (those the monitor shows when stopped there)."""
        if i < len(self.items):
            _c, pc, a, x, y, sp, _r = self.items[i]
        else:
            m = self.machine
            pc, a, x, y, sp = m.pc, m.a, m.x, m.y, m.sp
        return {0: a, 1: x, 2: y, 3: pc, 4: sp, 5: 0x20}

    def _move(self, n: int) -> None:
        self.at = min(len(self.items), self.at + n)
        while self.logged < len(self.log) and self.log[self.logged][0] <= self.at:
            _n, a, v = self.log[self.logged]
            if isinstance(v, bytes):
                self.memory[:] = v
            else:
                self.memory[a] = v
            self.logged += 1

    def dumped(self, path: str) -> None:
        """Save the canned machine where it stands, as VICE's dump would (template modules)."""
        r = self._regs(self.at)
        cpu = {"a": r[0], "x": r[1], "y": r[2], "pc": r[3], "sp": r[4], "p": r[5]}
        Path(path).write_bytes(vsf.build(bytes(self.memory), cpu))

    def undumped_input(self, path: str) -> None:
        """Note the keys and port 2's stick a machine loaded back holds (VICE's `KEYBOARD` and
        `JOYSTICK0` modules); the canned run itself goes on as it was recorded."""
        _machine, mods = vsf._modules(Path(path).read_bytes())
        if "KEYBOARD" not in mods:
            return
        rows = struct.unpack("<16I", mods["KEYBOARD"][2][:64])
        keys = frozenset((c, r) for c in range(8) for r in range(8) if rows[c] >> r & 1)
        joy2 = int.from_bytes(mods["JOYSTICK0"][2][:2], "little")
        self.held.append((self.frame(), keys, joy2))

    def _pc(self) -> int:
        return self._regs(self.at)[3]

    def _history(self, count: int) -> bytes:
        n = min(count, self.size, self.at)
        out = []
        for i in range(self.at - n, self.at):
            clock, pc, _a, _x, _y, _sp, raw = self.items[i]
            regs = dict(self._regs(i + 1 if self.lag else i))
            regs[3] = pc
            out.append((regs, clock, raw))
        return history_body(out[::-1] if self.newest_first else out)

    def __call__(self, ctype: int, body: bytes) -> list[Reply]:
        stopped: list[Reply] = []
        if self.running:  # any command stops the emulator, wherever it has got to
            self._move(self.free)
            self.running = False
            stopped = [
                event(0x31, regs_body(self._regs(self.at))),
                event(0x62, pc_body(self._pc())),
            ]
        m = monitor
        if ctype == m.PING:
            out = [reply(m.PING)]
        elif ctype == m.VICE_INFO:
            out = [reply(m.VICE_INFO, bytes([4, 3, 10, 0, 0, 4, 0, 0, 0, 0]))]
        elif ctype == m.REGISTERS_AVAILABLE:
            out = [reply(m.REGISTERS_AVAILABLE, names_body(REG_IDS))]
        elif ctype == m.REGISTERS_GET:
            out = [reply(m.REGISTERS_GET, regs_body(self._regs(self.at)))]
        elif ctype == m.RESOURCE_GET:
            name = body[1:].decode()
            if name not in self.resources:
                return [*stopped, reply(m.RESOURCE_GET, b"", 0x01)]
            out = [reply(m.RESOURCE_GET, b"\x01\x04" + struct.pack("<i", self.resources[name]))]
        elif ctype == m.RESOURCE_SET:
            n = body[1]
            name, value = body[2 : 2 + n].decode(), int.from_bytes(body[3 + n :], "little")
            if name == "MonitorChisLines" and value > self.largest:
                return [*stopped, reply(m.RESOURCE_SET, b"", 0x81)]
            self.resources[name] = value
            self.devices.append((self.frame(), name, value))
            out = [reply(m.RESOURCE_SET)]
        elif ctype == m.BANKS_AVAILABLE:
            out = [reply(m.BANKS_AVAILABLE, banks_body(BANKS))]
        elif ctype == m.MEM_GET:
            _fx, start, end, _ms, bank = struct.unpack("<BHHBH", body)
            self.reads.append((bank, start, end))
            data = bytes(self.memory[start : end + 1])
            out = [reply(m.MEM_GET, struct.pack("<H", len(data)) + data)]
        elif ctype == m.CPU_HISTORY:
            self.history_calls += 1
            if self.polls and self.history_calls > self.polls:
                return [CLOSE]
            (count,) = struct.unpack_from("<I", body, 1)
            self.asked.append(count)
            count %= 0x10000
            if not count:
                return [*stopped, reply(m.CPU_HISTORY, b"", 0x81)]
            out = [reply(m.CPU_HISTORY, self._history(min(count, self.reply_max)))]
        elif ctype == m.ADVANCE:
            (count,) = struct.unpack_from("<H", body, 1)
            self.advances.append(count)
            before = self.at
            self._move(count + self.lose)
            out = [reply(m.ADVANCE), event(0x63, pc_body(self._regs(before)[3]))]
            if self.at >= len(self.items) and self.reason == "jam":
                out.append(event(0x61, pc_body(self.items[-1][1])))
            out += [event(0x31, regs_body(self._regs(self.at))), event(0x62, pc_body(self._pc()))]
        elif ctype == m.JOYPORT_SET:
            port, value = struct.unpack("<HH", body)
            if port > 1:  # (VICE 3.10: JOYPORT_1 is 0; another port is "object missing")
                out = [reply(m.JOYPORT_SET, b"", 0x01)]
            else:
                # the lines reach the CIA only on a port whose device is the I/O simulation
                dev = self.resources.get(f"JoyPort{port + 1}Device")
                self.joy.append((self.frame(), port, value if dev == 37 else None))
                out = [reply(m.JOYPORT_SET)]
        elif ctype == m.DUMP:
            self.dumped(body[3 : 3 + body[2]].decode())
            out = [reply(m.DUMP)]
        elif ctype == m.UNDUMP:
            self.undumped_input(body[1:].decode())
            out = [reply(m.UNDUMP, pc_body(self._pc()))]
        elif ctype == m.KEYBOARD_FEED:
            self.keys.append((self.frame(), body[1:]))
            out = [reply(m.KEYBOARD_FEED)]
        elif ctype == m.EXIT:
            self.running = True
            out = [reply(m.EXIT), event(0x63, pc_body(self._pc()))]
        elif ctype == m.QUIT:
            out = [reply(m.QUIT), CLOSE]
        else:
            out = [reply(0, b"", 0x83)]
        return [*stopped, *out]

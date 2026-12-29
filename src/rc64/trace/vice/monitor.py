"""A client for VICE's binary monitor: the commands the VICE recorder uses, over a TCP socket.

Source: the VICE 3.10 manual, chapter 13 "Binary monitor"
(https://vice-emu.sourceforge.io/vice_13.html, sections 13.1 to 13.5), and for the options and
resources that switch it on, section 6.17 "Monitor settings" and the text of `x64sc -help`.
Nothing here is taken from the emulator's source or from another client. Where the manual is
silent the docstring of the method says so, and `capture.py` checks what it can at run time.

**Starting it.** `-binarymonitor` enables the server (resource `BinaryMonitorServer`),
`-binarymonitoraddress <name>` sets where it listens (`BinaryMonitorServerAddress`, default
`ip4://127.0.0.1:6502`). The CPU history length is the resource `MonitorChisLines`
(`-monchislines <value>`), "only when enabled in configure": `x64sc -features` lists
`FEATURE_CPUMEMHISTORY`, "the memmap/chis feature in the monitor".

**Framing** (13.1, 13.2). Every multi-byte value is little endian.

    command:   02 | 02 | LL LL LL LL | ID ID ID ID | CT | body
               STX, API version 2, body length (the header is not counted), request id, type
    response:  02 | 02 | LL LL LL LL | RT | EC | ID ID ID ID | body
               STX, API version, body length, response type, error code, request id

A response carries the id of the command that caused it; id `FF FF FF FF` marks an event the
emulator sent by itself. "The transmission of any command causes the emulator to stop": before
the first response to a command sent while it runs come a register response (0x31) and a
stopped event (0x62), both with the event id. Error codes: 00 OK, 01 the object does not
exist, 02 invalid memspace, 80 wrong command length, 81 invalid parameter, 82 API version not
understood, 83 command type not understood, 8F general failure.

**Commands used** (13.4; body layouts, then the response type and body).

    01 memory get      FX | SA SA | EA EA | MS | BI BI
                       side effects?, start, end (inclusive), memspace (0 main, 1 drive
                       8, 2 drive 9 ...), bank id
                    -> 01: ML ML | ML bytes   ("will be zero for start 0x0000, end 0xffff":
                       the client never asks for all 64 KB in one command)
    12 checkpoint set  SA SA | EA EA | ST | EN | OP | TM
                       start, end, stop when hit, enabled, operation (01 load, 02 store,
                       04 exec), temporary
                    -> 11: CN CN CN CN | CH | SA SA | EA EA | ST | EN | OP | TM |
                           HC HC HC HC | IC IC IC IC | CE | MS   (number, hit?, ..., counts)
    13 checkpoint del  CN CN CN CN   the checkpoint's number
                    -> 13: empty
    31 registers get   MS
                    -> 31: RC RC [ IS { RI | RV RV } ... ]   count, then per item its size
                       (not counting the size byte), the register id and its value
    32 registers set   MS | RC RC [ IS { RI | RV RV } ... ]
                    -> 31, as above
    41 dump            SR | SD | FL | FL bytes: save ROMs?, save disks?, the file name
                    -> 41: empty   (the probe's `vice` backend saves the machine it left)
    42 undump          FL | FL bytes: the snapshot's file name
                    -> 42: PC PC
    51 resource get    NL | NL bytes: the resource name
                    -> 51: RT | VL | VL bytes   type (00 string, 01 integer), length, value
    52 resource set    RT | NL | name | VL | value   ("strings will be interpreted if the
                       destination is an integer")
                    -> 52: empty
    71 advance         SO | IC IC   step over subroutines?, instructions to run
                    -> 71: empty; the stopped event (0x62) follows when they have run
    72 keyboard feed   TL | TL bytes of PETSCII: text for the keyboard buffer
                    -> 72: empty
    81 ping            (empty) -> 81: empty
    84 display get     VI | FM   use the VIC-II? (only the C128 has another), format (00:
                       indexed, 8 bits a pixel)
                    -> 84: FL FL FL FL | DW DW | DH DH | XO XO | YO YO | IW IW | IH IH | BP |
                           BL BL BL BL | BL bytes   the length of the fields from DW to BP
                       (13 on VICE 3.10: the buffer length is not counted, seen live; and the
                       response is sized without BL, so its last 4 pixels are cut off), the
                       buffer's width and height (uncropped), the offset and size of the
                       inner screen, bits a pixel, the buffer's length and the pixels, a row
                       after another. The manual does not say which palette
                       the indexes are in: for the VIC-II they are taken as its 16 colours
    82 banks available (empty)
                    -> 82: BC BC [ IS { BI BI | NL | NL bytes } ... ]   bank id and name
    83 registers avail MS
                    -> 83: RC RC [ IS { RI | RS | NL | NL bytes } ... ]   id, size in bits,
                       name. "Do not rely on [the ids] being consistent": the recorder
                       always looks the registers up by name
    85 VICE info       (empty)
                    -> 85: ML | ML bytes | SL | SL bytes   the version, one number a byte
                       ("0x03, 0x05, 0x00, 0x00 for 3.5.0.0"), and the SVN revision
    86 CPU history     MS | HC HC HC HC   memspace, items wanted   (VICE 3.10 or later)
                    -> 86: HC HC HC HC [ IS { RC RC [ RS { RI | RV RV } ... ]
                           CL x8 | IL | IL bytes } ... ]
                       per item: its size, a register array as in 31, the CPU clock (8
                       bytes), the instruction bytes ("a fixed length and must be interpreted
                       by the client"). The manual does not say in which order the items
                       come or whether the registers are those before or after the
                       instruction: the recorder works both out from the data
                       (`capture.py`).
    A2 joyport set     PN PN | PV PV   port, value   -> A2: empty
                       The manual gives no bit layout for the value and does not say how
                       ports are numbered: VICE 3.10 counts from 0 (JOYPORT_1) and takes it
                       only on a port whose device is the I/O simulation (37); the value is
                       the lines as read, low for held. See `send.JOY_PORTS`, `joy_value`.
    AA exit            (empty) -> AA: empty, then the resumed event (0x63). "Exit the monitor
                       until the next breakpoint": the emulator runs on.
    BB quit            (empty) -> BB: empty. Quits VICE.
    CC reset           RS   what (00 system, 01 power cycle) -> CC: empty
    DD autostart       RL | FI FI | FL | FL bytes
                       run after loading?, file index (0), the file name
                    -> DD: empty. "Load a program then return to the monitor."

**Events** (13.5): 31 registers, 61 JAM (`PC PC`), 62 stopped (`PC PC`: "when the machine
stops for the monitor, either due to hitting a checkpoint or stepping"), 63 resumed (`PC PC`),
11 a checkpoint that was hit.

**The client.** One command is in flight at a time: `command` takes a lock, sends, and reads
frames until the response with its request id arrives, so commands from several threads go
out in the order they took the lock and each gets its own answer. Frames read on the way that
belong to no command (events) are queued for `wait_event`. Every read has a deadline:
`MonitorTimeout` when it passes, `MonitorClosed` when the emulator closes the connection (it
quit, or its window was closed), `MonitorError` for an error code or a malformed frame.
"""

from __future__ import annotations

import contextlib
import socket
import struct
import threading
import time
from collections import deque
from dataclasses import dataclass

STX = 0x02
API = 0x02
EVENT_ID = 0xFFFFFFFF

MEM_GET = 0x01
MEM_SET = 0x02
CHECKPOINT_INFO = 0x11
CHECKPOINT_SET = 0x12
CHECKPOINT_DELETE = 0x13
REGISTERS_GET = 0x31
REGISTERS_SET = 0x32
DUMP = 0x41
UNDUMP = 0x42
RESOURCE_GET = 0x51
RESOURCE_SET = 0x52
ADVANCE = 0x71
KEYBOARD_FEED = 0x72
PING = 0x81
BANKS_AVAILABLE = 0x82
REGISTERS_AVAILABLE = 0x83
DISPLAY_GET = 0x84
VICE_INFO = 0x85
CPU_HISTORY = 0x86
JOYPORT_SET = 0xA2
EXIT = 0xAA
QUIT = 0xBB
RESET = 0xCC
AUTOSTART = 0xDD

JAM = 0x61
STOPPED = 0x62
RESUMED = 0x63

ERRORS = {
    0x01: "the object does not exist",
    0x02: "invalid memspace",
    0x80: "wrong command length",
    0x81: "invalid parameter value",
    0x82: "API version not understood",
    0x83: "command type not understood",
    0x8F: "general failure",
}
DRIVE8 = 1  # the memory space of drive 8 (13.4: "0 main memory, 1 drive 8, 2 drive 9, ...")
EXEC = 0x04  # the checkpoint operations
STORE = 0x02
_HEADER = struct.Struct("<BBIBBI")  # STX, API, body length, type, error, request id
# a response in several small writes would otherwise wait for a delayed acknowledgement
_QUICKACK: int | None = getattr(socket, "TCP_QUICKACK", None)


class MonitorError(RuntimeError):
    """The monitor refused a command, or sent something that is not a response."""


class MonitorTimeout(MonitorError):
    pass


class MonitorClosed(MonitorError):
    pass


@dataclass(frozen=True)
class Response:
    type: int
    error: int
    request: int
    body: bytes

    @property
    def pc(self) -> int:
        """The program counter of a JAM, stopped or resumed event."""
        return int.from_bytes(self.body[:2], "little")


# one CPU history item: clock, pc, a, x, y, sp, the instruction bytes
Item = tuple[int, int, int, int, int, int, bytes]
HISTORY_REGS = ("PC", "A", "X", "Y", "SP")


@dataclass(frozen=True)
class Display:
    """The emulator's screen: `pixels` rows of `width` palette indexes, the border included;
    the inner screen is `inner` (x, y, width, height) within it."""

    width: int
    height: int
    inner: tuple[int, int, int, int]
    pixels: bytes


def frame(ctype: int, request: int, body: bytes = b"") -> bytes:
    """A command, as sent."""
    return struct.pack("<BBIIB", STX, API, len(body), request, ctype) + body


def _string(text: str | bytes, what: str) -> bytes:
    raw = text if isinstance(text, bytes) else text.encode()
    if len(raw) > 255:
        raise MonitorError(f"{what} is longer than the 255 bytes a command can carry")
    return bytes([len(raw)]) + raw


def _items(body: bytes, at: int, count: int) -> list[bytes]:
    """`count` length-prefixed array items from `body[at:]`."""
    out = []
    for _ in range(count):
        if at >= len(body):
            raise MonitorError("a response's array is shorter than its count")
        n = body[at]
        out.append(body[at + 1 : at + 1 + n])
        at += 1 + n
    return out


def parse_registers(body: bytes, at: int = 0) -> tuple[dict[int, int], int]:
    """A register array at `body[at:]`: ({id: value}, the offset after it)."""
    (count,) = struct.unpack_from("<H", body, at)
    at += 2
    regs: dict[int, int] = {}
    for _ in range(count):
        n = body[at]
        regs[body[at + 1]] = int.from_bytes(body[at + 2 : at + 1 + n], "little")
        at += 1 + n
    return regs, at


def parse_history(body: bytes, ids: dict[str, int]) -> list[Item]:
    """The items of a CPU history response, in the order sent. `ids` maps the names in
    `HISTORY_REGS` to this emulator's register ids (`registers_available`)."""
    want = [ids[n] for n in HISTORY_REGS]
    (count,) = struct.unpack_from("<I", body, 0)
    out: list[Item] = []
    at = 4
    try:
        for _ in range(count):
            end = at + 1 + body[at]
            regs, p = parse_registers(body, at + 1)
            (clock,) = struct.unpack_from("<Q", body, p)
            n = body[p + 8]
            raw = body[p + 9 : p + 9 + n]
            if p + 9 + n > end:
                raise MonitorError("a CPU history item is longer than its size")
            pc, a, x, y, sp = (regs[i] for i in want)
            out.append((clock, pc, a & 0xFF, x & 0xFF, y & 0xFF, sp & 0xFF, raw))
            at = end
    except (IndexError, struct.error) as exc:
        raise MonitorError("a CPU history response ends inside an item") from exc
    except KeyError as exc:
        raise MonitorError(f"a CPU history item has no register with id {exc}") from exc
    return out


class Monitor:
    def __init__(self, sock: socket.socket, timeout: float = 10.0) -> None:
        self.sock = sock
        with contextlib.suppress(OSError):  # (commands are small and each waits for its answer)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.timeout = timeout
        self.events: deque[Response] = deque()
        self._lock = threading.Lock()
        self._next = 1
        self._buf = bytearray()
        self._resuming = False  # an exit was answered and its resumed event not yet seen
        # the emulator's state as its last event said: stopped (True), running (False), or not
        # known yet (None)
        self.halted: bool | None = None

    @classmethod
    def connect(
        cls, port: int, host: str = "127.0.0.1", wait: float = 30.0, timeout: float = 10.0
    ) -> Monitor:
        """Connect, trying again until `wait` seconds have passed (the emulator opens the port
        some time after it starts)."""
        deadline = time.monotonic() + wait
        while True:
            try:
                return cls(socket.create_connection((host, port), timeout=timeout), timeout)
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise MonitorTimeout(
                        f"no binary monitor on {host}:{port} after {wait:g} s ({exc})"
                    ) from exc
                time.sleep(0.1)

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self.sock.close()

    # ---- frames ---------------------------------------------------------------------------------

    def _fill(self, n: int, deadline: float) -> None:
        while len(self._buf) < n:
            left = deadline - time.monotonic()
            if left <= 0:
                raise MonitorTimeout("the monitor did not answer in time")
            self.sock.settimeout(left)
            try:
                got = self.sock.recv(1 << 16)
            except TimeoutError as exc:
                raise MonitorTimeout("the monitor did not answer in time") from exc
            except OSError as exc:
                raise MonitorClosed(f"the connection to the monitor broke ({exc})") from exc
            if not got:
                raise MonitorClosed("the emulator closed the connection")
            self._buf += got
            if _QUICKACK is not None:  # (Linux forgets it after every read)
                with contextlib.suppress(OSError):
                    self.sock.setsockopt(socket.IPPROTO_TCP, _QUICKACK, 1)

    def _read(self, deadline: float) -> Response:
        self._fill(_HEADER.size, deadline)
        stx, api, length, rtype, error, request = _HEADER.unpack_from(self._buf)
        if stx != STX or api != API:
            raise MonitorError(f"not a monitor response (starts ${stx:02X} ${api:02X})")
        self._fill(_HEADER.size + length, deadline)
        body = bytes(self._buf[_HEADER.size : _HEADER.size + length])
        del self._buf[: _HEADER.size + length]
        return Response(rtype, error, request, body)

    def command(
        self, ctype: int, body: bytes = b"", timeout: float | None = None, expect: int | None = None
    ) -> Response:
        """Send one command and return its response (type `expect`, by default the command's
        own). Events that arrive first are queued."""
        want = ctype if expect is None else expect
        with self._lock:
            request = self._next
            self._next = self._next % 0xFFFFFFFE + 1
            deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
            try:
                self.sock.settimeout(max(0.001, deadline - time.monotonic()))
                self.sock.sendall(frame(ctype, request, body))
            except TimeoutError as exc:
                raise MonitorTimeout("the monitor did not take the command in time") from exc
            except OSError as exc:
                raise MonitorClosed(f"the connection to the monitor broke ({exc})") from exc
            while True:
                r = self._read(deadline)
                if r.request != request:
                    self._queue(r)
                    continue
                if r.error:
                    why = ERRORS.get(r.error, "unknown error")
                    raise MonitorError(f"command ${ctype:02X}: error ${r.error:02X} ({why})")
                if r.type != want:
                    self.events.append(r)  # (a checkpoint list's items, and the like)
                    continue
                return r

    def _queue(self, r: Response) -> None:
        """Queue an event; a stop between an exit's answer and its resumed event is stale and
        dropped (see `exit`)."""
        if r.type == RESUMED:
            self._resuming = False
            self.halted = False
        elif r.type == STOPPED and self._resuming:
            return
        elif r.type in (STOPPED, JAM):
            self.halted = True
        self.events.append(r)

    def wait_event(self, types: tuple[int, ...], timeout: float | None = None) -> Response:
        """The next event of one of `types`; other events before it are dropped."""
        deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
        with self._lock:
            while True:
                while self.events:
                    r = self.events.popleft()
                    if r.type in types:
                        return r
                self._queue(self._read(deadline))

    # ---- the commands ---------------------------------------------------------------------------

    def ping(self) -> None:
        self.command(PING)

    def info(self) -> tuple[str, int]:
        """(the version as `3.10.0.0`, the SVN revision or 0)."""
        b = self.command(VICE_INFO).body
        n = b[0]
        ver = ".".join(str(v) for v in b[1 : 1 + n])
        m = b[1 + n]
        return ver, int.from_bytes(b[2 + n : 2 + n + m], "little")

    def registers_available(self) -> dict[str, int]:
        """{name: id} of the main CPU's registers."""
        b = self.command(REGISTERS_AVAILABLE, b"\x00").body
        out = {}
        for it in _items(b, 2, int.from_bytes(b[:2], "little")):
            out[it[3 : 3 + it[2]].decode("latin-1")] = it[0]
        return out

    def banks_available(self) -> dict[str, int]:
        """{name: id} of the memory banks."""
        b = self.command(BANKS_AVAILABLE).body
        out = {}
        for it in _items(b, 2, int.from_bytes(b[:2], "little")):
            out[it[3 : 3 + it[2]].decode("latin-1")] = int.from_bytes(it[:2], "little")
        return out

    def registers(self) -> dict[int, int]:
        """{id: value} of the main CPU's registers."""
        return parse_registers(self.command(REGISTERS_GET, b"\x00").body)[0]

    def registers_set(self, values: dict[int, int]) -> dict[int, int]:
        body = b"\x00" + struct.pack("<H", len(values))
        for rid, v in values.items():
            body += struct.pack("<BBH", 3, rid, v)
        return parse_registers(self.command(REGISTERS_SET, body, expect=REGISTERS_GET).body)[0]

    def memory_get(self, start: int, end: int, bank: int = 0, space: int = 0) -> bytes:
        """The bytes `start` to `end` inclusive, read without side effects. `space`: the memory
        space (0 the C64's CPU, 1 drive 8's: `DRIVE8`). On VICE 3.10 a read through the CPU's
        view (`bank` 0) that covers all sixteen CIA 1 registers, in any mirror, disturbs the
        running machine even so (a KERNAL `LOAD` cut short, interrupt counters off by one;
        either half alone or one register does not): read RAM through the `ram` bank and
        `$D000-$DFFF` never whole through the CPU. Which path
        inside VICE does it is not known."""
        if not 0 <= start <= end <= 0xFFFF or end - start >= 0xFFFF:
            raise MonitorError("memory get: one command reads 1 to 65,535 bytes")
        b = self.command(MEM_GET, struct.pack("<BHHBH", 0, start, end, space, bank)).body
        n = int.from_bytes(b[:2], "little")
        if n != end - start + 1 or len(b) != 2 + n:
            raise MonitorError(f"memory get: asked for {end - start + 1} bytes, got {n}")
        return b[2:]

    def memory_set(self, start: int, data: bytes, bank: int = 0, space: int = 0,
                   as_cpu: bool = False) -> None:  # fmt: skip
        """Write `data` from `start` on without side effects (a sound proof's image goes
        through the `ram` bank, so `$D000-$DFFF` and the ROM areas take RAM bytes), or with
        `as_cpu` as a store by the CPU would (chips take it)."""
        end = start + len(data) - 1
        if not data or not 0 <= start <= end <= 0xFFFF or len(data) > 0xFFFF:
            raise MonitorError("memory set: one command writes 1 to 65,535 bytes")
        head = struct.pack("<BHHBH", int(as_cpu), start, end, space, bank)
        self.command(MEM_SET, head + bytes(data))

    def history(self, count: int, ids: dict[str, int]) -> list[Item]:
        """At most `count` items of the main CPU's history, in the order sent. VICE 3.10 takes
        the count modulo 65,536 (65,536 gives error $81, 70,000 gives 4,464 items), so a count
        outside 1..65,535 is refused here; one reply carries about 16,000 items whatever the
        count (`capture.HISTORY_ASK`)."""
        if not 1 <= count <= 0xFFFF:
            raise MonitorError(f"CPU history: one request asks for 1 to 65,535 items, not {count}")
        return parse_history(self.command(CPU_HISTORY, struct.pack("<BI", 0, count)).body, ids)

    def display(self) -> Display:
        """The VIC-II's screen as it is now, 8 bits a pixel."""
        b = self.command(DISPLAY_GET, b"\x01\x00", timeout=30.0).body
        try:
            (fields,) = struct.unpack_from("<I", b, 0)
            w, h, xo, yo, iw, ih, bpp = struct.unpack_from("<HHHHHHB", b, 4)
            # VICE 3.10 counts the 13 bytes of fields in FL, not the buffer length after them
            (n,) = struct.unpack_from("<I", b, 4 + fields)
        except struct.error as exc:
            raise MonitorError("display get: the response ends inside its fields") from exc
        at = 4 + fields + 4
        pixels = b[at : at + n]
        if len(b) == 4 + fields + n and 0 < n - len(pixels) <= 4:
            # VICE 3.10 sizes the response without the buffer length's own 4 bytes, so the last
            # 4 pixels (the bottom right corner of the border) never arrive: repeat the last one
            pixels += pixels[-1:] * (n - len(pixels))
        if bpp != 8 or len(pixels) != n or n < w * h:
            raise MonitorError(
                f"display get: {w}x{h} at {bpp} bits, fields {fields}, buffer {n}, "
                f"{len(pixels)} bytes sent"
            )
        return Display(w, h, (xo, yo, iw, ih), pixels[: w * h])

    def resource_get(self, name: str) -> int | str:
        b = self.command(RESOURCE_GET, _string(name, "a resource name")).body
        value = b[2 : 2 + b[1]]
        return int.from_bytes(value, "little") if b[0] == 1 else value.decode("latin-1")

    def resource_set(self, name: str, value: int | str) -> None:
        if isinstance(value, int):
            body = b"\x01" + _string(name, "a resource name") + b"\x04" + struct.pack("<i", value)
        else:
            body = b"\x00" + _string(name, "a resource name") + _string(value, "a resource value")
        self.command(RESOURCE_SET, body)

    def keyboard_feed(self, petscii: bytes) -> None:
        self.command(KEYBOARD_FEED, _string(petscii, "keyboard text"))

    def joyport_set(self, port: int, value: int) -> None:
        self.command(JOYPORT_SET, struct.pack("<HH", port, value))

    def advance(self, count: int, over: bool = False) -> None:
        """Run `count` instructions; a stopped event follows when they have run."""
        if not 1 <= count <= 0xFFFF:
            raise MonitorError("advance: 1 to 65,535 instructions")
        self.command(ADVANCE, struct.pack("<BH", int(over), count))

    def checkpoint_exec(self, addr: int, temporary: bool = True) -> int:
        """Stop when `addr` executes; the checkpoint's number."""
        body = struct.pack("<HHBBBB", addr, addr, 1, 1, EXEC, int(temporary))
        b = self.command(CHECKPOINT_SET, body, expect=CHECKPOINT_INFO).body
        return int.from_bytes(b[:4], "little")

    def checkpoint_delete(self, number: int) -> None:
        self.command(CHECKPOINT_DELETE, struct.pack("<I", number))

    def checkpoint_store(self, start: int, end: int, temporary: bool = False) -> int:
        """Stop after a store to `start`-`end` (inclusive); the checkpoint's number."""
        body = struct.pack("<HHBBBB", start, end, 1, 1, STORE, int(temporary))
        b = self.command(CHECKPOINT_SET, body, expect=CHECKPOINT_INFO).body
        return int.from_bytes(b[:4], "little")

    def reset(self, power_cycle: bool = False) -> None:
        self.command(RESET, bytes([int(power_cycle)]))

    def autostart(self, path: str, run: bool = True) -> None:
        self.command(AUTOSTART, bytes([int(run)]) + b"\x00\x00" + _string(path, "a file name"))

    def undump(self, path: str) -> int:
        """Load a snapshot; the program counter it resumes at."""
        return self.command(UNDUMP, _string(path, "a file name"), timeout=60.0).pc

    def dump(self, path: str) -> None:
        """Save the machine to a snapshot file (no ROMs, no disks)."""
        self.command(DUMP, b"\x00\x00" + _string(path, "a file name"), timeout=60.0)

    def exit(self) -> None:
        """Leave the monitor: the emulator runs on. A stopped event queued before the answer
        (an earlier stop, or the stop the command itself causes when the emulator is running)
        is over once the emulator resumes, so it is dropped, and so is one that arrives before
        the resumed event that follows the answer; a stop after that is the emulator's next:
        a caller waiting for the next stop must not take a stale one for it (seen live on VICE
        3.10: an exit sent while running answers with a stopped event, and taking it re-sent
        exit, which resumed a checkpoint's stop)."""
        self.command(EXIT)
        self.events = deque(e for e in self.events if e.type != STOPPED)
        self._resuming = True  # (until the resumed event: a stop before it is stale too)

    def quit(self) -> None:
        """Quit VICE. The connection may close before the answer comes."""
        with contextlib.suppress(MonitorClosed, MonitorTimeout):
            self.command(QUIT, timeout=2.0)

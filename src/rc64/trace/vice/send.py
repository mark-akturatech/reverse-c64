"""What an input script holds, sent to VICE: for the
recorder (`capture.Capture`: trace, smoke, verify) and the probe's `vice` backend alike.

**Keys and control port 2 are held in VICE's machine.** While the emulator is stepped through
its monitor it reads no window events (a key event lands only while it runs free:
`tmp/vverify/exp/keys-*.txt`), and the keyboard command types PETSCII into the KERNAL's buffer,
which a program that scans the matrix never sees. So at an input change the emulator, stopped,
saves its machine (`dump`), the machine's `KEYBOARD` module gets the held keys' matrix lines and
its `JOYSTICK0` module port 2's stick (`vsf.held`), and the emulator loads it back (`undump`):
the clock and the CPU history go on unbroken, and the keys are held in the matrix from that
instruction, modifiers included, as on the machine recorder. A key held at a step's end is not
held in the next (`vsf.released` at the probe's start).

**Control port 1** goes through the monitor's joyport command: VICE 3.10 reads no snapshot
module into port 1's lines (it reads `JOYSTICK0` into port 2's). Ports count from 0
(`JOY_PORTS`), only a port whose device is the I/O simulation (`JOY_DEVICE`) takes it, and the
value is the lines low for held (`joy_value`). That device reads bits 5-7 low on VICE 3.10, so
while a stick is held on port 1, `$DC01` bits 5-7 read low too (the KERNAL's scan sees RUN/STOP
and Q): a VICE limit, said in the run's detail (`limits`). The port is the I/O simulation only
while a stick is held on it, and a joystick (`JOY_IDLE`) again after.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from rc64.load import vsf
from rc64.trace import inputs

JOY_DEVICE = 37  # `-controlport1device`: "37: Joyport I/O simulation"
JOY_IDLE = 1  # "1: Joystick", the ports' default: nothing held, every line high
JOY_PORTS = {1: 0, 2: 1}  # control port -> the joyport command's port (VICE's JOYPORT_1 = 0)
PORT1_LIMIT = "a stick on control port 1 also held $DC01 bits 5-7 low (VICE 3.10's I/O simulation)"


class SendError(RuntimeError):
    """The input could not be given to the emulator."""


def joy_value(bits: int) -> int:
    """The joyport command's value for the directions held (`inputs.DIRECTIONS`: up 1, down 2,
    left 4, right 8, fire 16, a set bit held): the I/O simulation hands its five lines to the
    CIA as they are, so a held direction is a low line (`$1F` is nothing held)."""
    return ~bits & 0x1F


class Sender:
    """Sends the script's events to the emulator behind `mon` as their frames come."""

    def __init__(self, mon: Any, script: inputs.Script | None) -> None:
        self.mon = mon
        self.player = inputs.Player(script)
        self.joy1 = 0
        self.held: tuple[frozenset[tuple[int, int]], int] = (frozenset(), 0)  # (keys, port 2)
        self.limits: set[str] = set()  # what VICE could not be given exactly
        self.loads = 0  # machines loaded back with new input

    def apply(self, frame: int) -> None:
        """Send the script's events up to `frame`."""
        pl = self.player
        pl.at(frame)
        if pl.joy1 != self.joy1:
            if bool(pl.joy1) != bool(self.joy1):
                self.mon.resource_set("JoyPort1Device", JOY_DEVICE if pl.joy1 else JOY_IDLE)
            if pl.joy1:
                self.mon.joyport_set(JOY_PORTS[1], joy_value(pl.joy1))
                self.limits.add(PORT1_LIMIT)
            self.joy1 = pl.joy1
        want = (frozenset(pl.keys), pl.joy2)
        if want != self.held:
            self._hold(*want)
            self.held = want

    def _hold(self, keys: frozenset[tuple[int, int]], joy2: int) -> None:
        """Load the emulator's machine back with `keys` and port 2's stick held."""
        with tempfile.TemporaryDirectory(prefix="rc64-held-") as tmp:
            saved, held = Path(tmp) / "saved.vsf", Path(tmp) / "held.vsf"
            self.mon.dump(str(saved))
            try:
                held.write_bytes(vsf.held(saved.read_bytes(), keys, joy2))
            except vsf.SnapshotError as exc:
                raise SendError(str(exc)) from exc
            self.mon.undump(str(held))
        self.loads += 1

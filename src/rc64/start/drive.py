"""A disk drive at the KERNAL's serial calls.

The recorded path's machine has no drive. When the PC reaches one of the KERNAL's serial
routines (`TRAPS`), `Drive.call` does what the routine and a 1541 would have done, from the disk
image's own files, and the machine returns to the caller. `LOAD`, `OPEN`, `CHRIN` and the rest
run on in the ROM above it. No timing.

Blocks read through a buffer (`#`, `U1`, `B-P`) come from the image's sectors. A command that runs
code in the drive or reads its memory (`M-W`, `M-E`, `M-R`, `B-E`, `U3`, `&`) belongs to a loader
of the program's own: `NeedsDrive`. A bare access to the serial lines is the machine's to notice.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from rc64.load import disk

LISTEN, TALK, SECOND, TKSA = 0xED0C, 0xED09, 0xEDB9, 0xEDC7
CIOUT, UNTLK, UNLSN, ACPTR = 0xEDDD, 0xEDEF, 0xEDFE, 0xEE13
TRAPS = frozenset({LISTEN, TALK, SECOND, TKSA, CIOUT, UNTLK, UNLSN, ACPTR})
NO_DEVICE, EOI, TIMEOUT = 0x80, 0x40, 0x02  # bits of the KERNAL's status byte `$90`
DEVICE = 8
STATUS = b"00, OK,00,00\r"
OWN_LOADER = (b"M-", b"U", b"B-", b"&")
WHOLE = "(the file itself)"


class NeedsDrive(Exception):
    """The program drives the disk drive itself: only a real one can answer."""


class Drive:
    """Channels over the files of `box` and the sectors of its image `data`; `alone`: a bare PRG,
    the one file of a drive that holds nothing else. With neither, no drive is on the bus."""

    def __init__(self, box: disk.Container | None, data: bytes = b"",
                 alone: bytes | None = None) -> None:  # fmt: skip
        self.box, self.alone = box, alone
        lay = disk.layout_of(data) if box is not None else None
        self.image = disk._Disk(data, lay) if lay is not None else None
        self.listening = self.talking = False
        self.channel = 0
        self.opening = False
        self.name = bytearray()
        self.open: dict[int, tuple[bytes, int]] = {}  # channel -> (what it holds, next byte)
        self.files: list[str] = []  # every file opened for reading, in order

    def state(self) -> dict[str, Any]:
        return {
            "listening": self.listening, "talking": self.talking, "channel": self.channel,
            "opening": self.opening, "name": self.name.hex(), "files": list(self.files),
            "open": [[c, d.hex(), at] for c, (d, at) in sorted(self.open.items())],
        }  # fmt: skip

    def restore(self, s: dict[str, Any]) -> None:
        self.listening, self.talking = s["listening"], s["talking"]
        self.channel, self.opening = s["channel"], s["opening"]
        self.name, self.files = bytearray.fromhex(s["name"]), list(s["files"])
        self.open = {int(c): (bytes.fromhex(d), int(at)) for c, d, at in s["open"]}

    def call(self, pc: int, a: int, status: Callable[[int], None]) -> int:
        """Do the routine at `pc` with `a` in the accumulator; the accumulator it returns.
        `status` sets bits of `$90`."""
        if pc in (LISTEN, TALK):
            here = (self.box is not None or self.alone is not None) and a & 0x1F == DEVICE
            self.listening, self.talking = here and pc == LISTEN, here and pc == TALK
            if not here:
                status(NO_DEVICE)
        elif pc in (SECOND, TKSA):
            self.channel, kind = a & 0x0F, a & 0xF0
            if self.listening:
                self.opening = kind == 0xF0 or self.channel == 15
                self.name = bytearray()
                if kind == 0xE0:
                    self.open.pop(self.channel, None)
                    self.opening = False
        elif pc == CIOUT:
            if self.opening:
                self.name.append(a)
        elif pc == UNLSN:
            if self.listening and self.opening:
                self._open(bytes(self.name))
            self.listening = self.opening = False
        elif pc == UNTLK:
            self.talking = False
        elif pc == ACPTR:
            return self._byte(status)
        return a

    def _open(self, name: bytes) -> None:
        if self.channel == 15:
            if name.startswith(OWN_LOADER) and not self._block(name):
                raise NeedsDrive(f"the drive command {name[:3].decode('latin-1')!r}")
            self.open[15] = (STATUS, 0)
            return
        if name.startswith(b"#"):
            self.open[self.channel] = (bytes(256), 0)
            return
        self.open.pop(self.channel, None)
        body = name.split(b":", 1)[-1] if b":" in name else name
        parts = body.split(b",")
        if (
            name.startswith(b"@")
            or (len(parts) > 2 and parts[2][:1] == b"W")
            or (self.channel == 1)
        ):
            return  # (a save: nothing is written)
        if self.alone is not None:
            self.files.append(WHOLE)
            self.open[self.channel] = (self.alone, 0)
            return
        e = self.box.match(parts[0]) if self.box is not None and parts[0] else None
        data = e.program() if e is not None else None
        if e is not None and data:
            self.files.append(e.text)
            self.open[self.channel] = (data, 0)

    def _block(self, name: bytes) -> bool:
        """`U1` (or `UA`) reads a sector into a channel's buffer, `B-P` moves its pointer."""
        nums = [int(n) for n in re.findall(rb"\d+", name[2:])]
        if name[:2] in (b"U1", b"UA") and len(nums) >= 4 and self.image is not None:
            sec = self.image.sector(nums[2], nums[3])
            if sec is None:
                return False
            self.open[nums[0]] = (sec, 0)
            return True
        if name[:3] == b"B-P" and len(nums) >= 2 and nums[0] in self.open:
            self.open[nums[0]] = (self.open[nums[0]][0], nums[1] & 0xFF)
            return True
        return False

    def _byte(self, status: Callable[[int], None]) -> int:
        got = self.open.get(self.channel) if self.talking else None
        if got is None and self.talking and self.channel == 15:
            got = (STATUS, 0)
        if got is None or got[1] >= len(got[0]):
            status(TIMEOUT | (EOI if got is not None else 0))
            return 0x0D
        data, at = got
        if at + 1 == len(data):
            status(EOI)
            if self.channel == 15:
                at = -1  # (the status is there to read again)
        self.open[self.channel] = (data, at + 1)
        return data[at] if at >= 0 else data[-1]

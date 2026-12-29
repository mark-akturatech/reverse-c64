"""The program image: 64 KB with a loaded mask, the only byte source for the analysis."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any

WHOLE_MEMORY = ("vsf", "mondump")


@dataclass
class Image:
    data: bytearray = field(default_factory=lambda: bytearray(0x10000))
    mask: bytearray = field(default_factory=lambda: bytearray(0x10000))
    format: str = "prg"
    load_address: int | None = None
    source_sha256: str = ""
    raw: bytes = b""
    seed: dict[str, Any] | None = None  # snapshot state, when the input is a snapshot
    cart: dict[str, Any] | None = None  # cartridge type, lines and chips, for a cartridge
    tune: dict[str, Any] | None = None  # PSID/RSID header fields, for a tune
    # a disk or tape image's directory, when the image is its boot file (`disk.Container`)
    container: dict[str, Any] | None = None

    @property
    def whole_memory(self) -> bool:
        """A machine's memory (a snapshot or a monitor dump), not a program loaded into it."""
        return self.format in WHOLE_MEMORY

    def loaded(self, addr: int) -> bool:
        return bool(self.mask[addr & 0xFFFF])

    def byte(self, addr: int) -> int:
        return self.data[addr & 0xFFFF]

    def read(self, addr: int) -> int:
        """Image byte at addr (0 where nothing is loaded)."""
        return self.data[addr & 0xFFFF]

    def put(self, start: int, payload: bytes) -> None:
        for i, b in enumerate(payload):
            a = (start + i) & 0xFFFF
            self.data[a] = b
            self.mask[a] = 1

    def regions(self) -> list[tuple[int, int]]:
        """Contiguous loaded runs as (start, end_exclusive)."""
        out: list[tuple[int, int]] = []
        start = None
        for a in range(0x10001):
            on = a < 0x10000 and self.mask[a]
            if on and start is None:
                start = a
            elif not on and start is not None:
                out.append((start, a))
                start = None
        return out

    def unload(self, start: int, end: int) -> None:
        for a in range(start, end):
            self.mask[a] = 0


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

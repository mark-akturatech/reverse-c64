"""PSID and RSID v2 files with many songs.

The header (big-endian words, 0x7C bytes): magic, version 2, data offset 0x7C, load address 0
(the data part is led by its load address), init, play, songs, start song, speed bits, then
name, author and released as 32-byte Latin-1 strings, flags, start page, page length and two
reserved bytes. Flags: bits 2-3 the clock (1 PAL, 2 NTSC, 3 both), bits 4-5 the SID model
(1 6581, 2 8580, 3 both). An RSID has play 0 and speed 0 (the tune installs its own interrupt)
and flag bit 1 clear (machine code, not BASIC). `load/sid.parse` reads these files back.
"""

from __future__ import annotations

import struct
from typing import Any

HEADER = 0x7C
CLOCKS = {"unknown": 0, "PAL": 1, "NTSC": 2, "both": 3}
MODELS = {"unknown": 0, "6581": 1, "8580": 2, "both": 3}


class PsidError(ValueError):
    pass


def _text(s: str) -> bytes:
    return s.encode("latin-1", "replace")[:32].ljust(32, b"\0")


def write(
    load: int,
    init: int,
    play: int,
    data: bytes,
    songs: int = 1,
    start: int = 1,
    title: str = "",
    author: str = "",
    released: str = "",
    clock: str = "PAL",
    model: str = "6581",
    rsid: bool = False,
    speed: int = 0,
) -> bytes:
    """A PSID (or RSID) v2 file holding `data` at `load` with `songs` songs."""
    if not 1 <= songs <= 256 or not 1 <= start <= songs:
        raise PsidError(f"{songs} songs, start song {start}: a file holds 1 to 256 songs")
    if clock not in CLOCKS or model not in MODELS:
        raise PsidError(f"clock {clock!r} or model {model!r} is not known")
    if load + len(data) > 0x10000:
        raise PsidError(f"{len(data)} bytes at ${load:04X} run past $FFFF")
    if rsid and (play or speed):
        raise PsidError("an RSID has no play address and no speed bits")
    flags = CLOCKS[clock] << 2 | MODELS[model] << 4
    head = struct.pack(
        ">4sHHHHHHHI", b"RSID" if rsid else b"PSID", 2, HEADER, 0, init, play, songs, start, speed
    )
    head += _text(title) + _text(author) + _text(released)
    head += struct.pack(">HBBBB", flags, 0, 0, 0, 0)
    assert len(head) == HEADER
    return head + struct.pack("<H", load) + bytes(data)


def flags(tune: dict[str, Any]) -> dict[str, str]:
    """The clock and SID model a parsed tune's flags name."""
    f = int(tune.get("flags") or 0)
    clock = {v: k for k, v in CLOCKS.items()}[f >> 2 & 3]
    model = {v: k for k, v in MODELS.items()}[f >> 4 & 3]
    return {"clock": clock, "model": model}

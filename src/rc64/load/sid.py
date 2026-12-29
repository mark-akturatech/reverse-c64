"""PSID and RSID tune files: the header, the data part and the tune fields.

The header (big-endian words): magic `PSID`/`RSID`, version (1-4), data offset, load, init and
play addresses, song count, start song, speed bits, then name, author and released as 32-byte
strings; from version 2 also flags, the relocation range and the second and third SID
addresses. A load address of zero means the data's first two bytes hold it. An init address of
zero means the load address. A play address of zero means the tune installs its own interrupt.

Only the data part is the program. Refused by name: a Compute! MUS file (flag bit 0) and an
RSID that is a BASIC program (flag bit 1), neither of which is machine code at a load address.
"""

from __future__ import annotations

import struct
from typing import Any

from rc64.load.image import Image, sha256

HEADER_V1 = 0x76
HEADER_V2 = 0x7C


class SidError(ValueError):
    pass


def _text(raw: bytes) -> str:
    return raw.split(b"\0", 1)[0].decode("latin-1")


def parse(data: bytes) -> tuple[dict[str, Any], int, bytes]:
    """(the tune fields, the load address, the program bytes) of a PSID or RSID file."""
    magic = data[:4]
    if magic not in (b"PSID", b"RSID") or len(data) < HEADER_V1:
        raise SidError("not a PSID or RSID file")
    version, offset, load, init, play, songs, start, speed = struct.unpack(">HHHHHHHI", data[4:22])
    if version not in (1, 2, 3, 4):
        raise SidError(f"{magic.decode()} version {version} is not one of 1 to 4")
    if version == 1 and offset != HEADER_V1 or version > 1 and offset != HEADER_V2:
        raise SidError(f"{magic.decode()} v{version} has data offset ${offset:04X}")
    if len(data) < offset + (2 if load == 0 else 1):
        raise SidError("the file ends before its data")
    flags = struct.unpack(">H", data[0x76:0x78])[0] if version > 1 else 0
    if flags & 1:
        raise SidError("flag bit 0 is set: the data is a Compute! MUS file, not machine code")
    if magic == b"RSID" and flags & 2:
        raise SidError("RSID flag bit 1 (C64 BASIC) is set: the tune is a BASIC program")
    body = data[offset:]
    if load == 0:
        load, body = body[0] | body[1] << 8, body[2:]
    if load + len(body) > 0x10000:
        raise SidError(f"the data at ${load:04X} with {len(body)} bytes runs past $FFFF")
    tune: dict[str, Any] = {
        "kind": magic.decode().lower(),
        "version": version,
        "load": load,
        "init": init or load,
        "play": play,
        "songs": songs,
        "start_song": start,
        "speed": speed,
        "name": _text(data[0x16:0x36]),
        "author": _text(data[0x36:0x56]),
        "released": _text(data[0x56:0x76]),
        "flags": flags,
    }
    if version > 1:
        tune["relocation"] = {"start_page": data[0x78], "pages": data[0x79]}
        tune["sid2"] = data[0x7A]
        tune["sid3"] = data[0x7B] if version > 2 else 0
    return tune, load, bytes(body)


def load_sid(data: bytes, load: int | None = None) -> Image:
    tune, start, body = parse(data)
    img = Image(format="sid", load_address=start, source_sha256=sha256(data), raw=data)
    img.put(start, body)
    img.tune = tune
    return img


def program(data: bytes) -> bytes:
    """The data part as a PRG (load address, then the bytes): what the source assembles to."""
    _, start, body = parse(data)
    return bytes([start & 0xFF, start >> 8]) + body

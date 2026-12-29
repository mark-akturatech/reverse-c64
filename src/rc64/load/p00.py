"""P00 files (PC64's): one program behind a 26-byte header with its C64 file name.

`C64File` and a zero byte, the name in 16 bytes padded with zeros, a zero byte, the record size of
a REL file, then the file as a drive would send it: for a program its load address and bytes. The
type stands only in the extension (`.p00`, `.s00`, `.u00`, `.r00`, `.d00`)."""

from __future__ import annotations

import re
from dataclasses import dataclass

from rc64.load.disk import petscii_text

MAGIC = b"C64File\0"
HEADER = 26
NAMED = re.compile(r"\.p\d\d$", re.I)
OTHER = {"s": "SEQ", "u": "USR", "r": "REL", "d": "DEL"}
_OTHER = re.compile(r"\.([surd])\d\d$", re.I)


class P00Error(ValueError):
    pass


@dataclass(frozen=True)
class P00:
    name: str  # the C64 file name, printable
    prg: bytes


def is_p00(name: str, data: bytes) -> bool:
    """By magic; also a file named `.p00` without it, for `read` to say what is wrong."""
    return data.startswith(MAGIC) or NAMED.search(name) is not None


def read(name: str, data: bytes) -> P00:
    if not data.startswith(MAGIC):
        raise P00Error(f"{name} is named as a P00 file but does not begin with `C64File`")
    if len(data) < HEADER:
        raise P00Error(f"the P00 header is cut short: {len(data)} of {HEADER} bytes")
    other = _OTHER.search(name)
    if data[25] or other:
        kind = "REL" if data[25] else OTHER[other.group(1).lower()] if other else ""
        raise P00Error(f"a {kind} file in a PC64 header is not a program: only P00 is taken")
    if data[24]:
        raise P00Error("the P00 header is damaged: its name is not closed by a zero byte")
    prg = data[HEADER:]
    if len(prg) < 3:
        raise P00Error("the P00 file is cut short: no program after its header")
    return P00(petscii_text(data[8:24].rstrip(b"\0\xa0")), prg)

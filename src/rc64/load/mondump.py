"""VICE monitor memory dumps: the 65,536-byte binary and the text of the monitor's `m` command.

A dump is memory without a CPU: no program counter, no registers, no chip state. Every byte it
holds is loaded; a text dump may have gaps, which stay unloaded. The text layout is one line per
row: an optional `>`, a memory space letter and colon (`C:`), four hex digits of address, then
the bytes as two-digit hex separated by one or two spaces, and after three or more spaces the
characters, which are ignored.
"""

from __future__ import annotations

import re

from rc64.load.image import Image, sha256

SIZE = 0x10000
_LINE = re.compile(r"^>?(?:[A-Za-z]:)?([0-9A-Fa-f]{4})((?: {1,2}[0-9A-Fa-f]{2}(?![0-9A-Za-z]))+)")


class DumpError(ValueError):
    pass


def rows(data: bytes) -> list[tuple[int, bytes]] | None:
    """(address, bytes) per row of a text dump, or None when `data` is not one."""
    if len(data) > 4 * 1024 * 1024:
        return None
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        return None
    out: list[tuple[int, bytes]] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        m = _LINE.match(line)
        if m is None:
            return None
        out.append((int(m.group(1), 16), bytes.fromhex(m.group(2))))
    return out or None


def is_dump(data: bytes) -> bool:
    return len(data) == SIZE or rows(data) is not None


def load_mondump(data: bytes, load: int | None = None) -> Image:
    img = Image(format="mondump", source_sha256=sha256(data), raw=data)
    if len(data) == SIZE:
        img.put(0, data)
        return img
    got = rows(data)
    if got is None:
        raise DumpError("not a monitor dump: neither 65,536 bytes nor the `m` command's text")
    for addr, body in got:
        if addr + len(body) > SIZE:
            raise DumpError(f"the row at ${addr:04X} runs past $FFFF")
        img.put(addr, body)
    return img


def program(data: bytes) -> bytes:
    """What the source assembles to: from the first loaded byte to the last, gaps as zeros."""
    img = load_mondump(data)
    runs = img.regions()
    lo, hi = runs[0][0], runs[-1][1]
    return bytes([lo & 0xFF, lo >> 8]) + bytes(img.read(a) for a in range(lo, hi))

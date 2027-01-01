"""A cartridge that was copied to a file: the cartridge is the program, and the file is not.

Such a file holds the cartridge's ROM, puts it at `$8000` and enters it, often with a copy of the
KERNAL in RAM behind it. Started from that memory the program would take the KERNAL and the copier
for its own. `find` sees the signature in place and that the program behind it takes nothing else
from memory (a few bytes it reads before it writes them are nobody's). `take` makes the cartridge
and runs it from power-on: it must show the screens the file showed. Then it is the workspace's
input.
"""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rc64.analyze.util import hx
from rc64.load.crt import CBM80, MAGIC
from rc64.start import proof, trail
from rc64.start.path import PathError, Route, open_machine
from rc64.start.scout import LOW, Scout

BASE, HALF, END = 0x8000, 0xA000, 0xC000
ROM_AT = (("basic", 0xA000), ("kernal", 0xE000))
PATCHED = 16  # bytes a copier may have changed in its copy of a ROM
STRAY = 16  # bytes of other memory read before the program wrote them: whatever was there
LOOSE = 512  # bytes of the file nothing used: what the copier left behind its own code
SHARED = 0.5  # of the code the file ran in the cartridge's low half, run again
WAIT = 200  # frames from power-on to the cartridge's first instruction


@dataclass
class Cartridge:
    start: trail.Start
    entry: int
    image: bytes  # the `.crt` file
    size: int
    cold: tuple[int, int]  # the cold-start word as found, and as the cartridge needs it


def entered(route: Route) -> tuple[int, int] | None:
    """(address, step) of the first instruction that ran in the cartridge's memory."""
    m = route.m
    if m is None or route.stop is not None or not route.rests or route.fmt != "prg":
        return None
    if bytes(m.ram[BASE + 4 : BASE + 9]) != CBM80:
        return None
    for f, _last, _stamp, a, side in m.intervals():
        if f > route.rests[0]["step"]:
            break
        if BASE <= a < END and side & 1:
            return a, f - 1
    return None


def copied_rom(m: Scout) -> set[int]:
    """The addresses of RAM that hold what the ROM holds there, as a whole."""
    out: set[int] = set()
    for name, at in ROM_AT:
        rom = m.rom.get(name) or b""
        if rom and sum(a != b for a, b in zip(m.ram[at : at + len(rom)], rom,
                                              strict=True)) <= PATCHED:  # fmt: skip
            out.update(range(at, at + len(rom)))
    return out


def size_of(s: trail.Start) -> int | None:
    """The bytes the program is in, `$2000` or `$4000`; None when it needs other memory, or
    changes its own (a cartridge cannot)."""
    m, end = s.at, s.end
    copied = copied_rom(m)
    screen = range(0x0400, 0x0800)
    held = {a for a in range(LOW, 0x10000) if m.ram[a] and (m.stamp[a] or m.loaded[a])}
    used = {a for a in range(LOW, 0x10000) if end.need[a] and m.ram[a]}
    upper = set(range(HALF, END)) - copied
    # (the KERNAL's memory test leaves a byte of its own where the RAM it can see ends)
    top = END if upper & used or len(upper & held) > STRAY else HALF
    other = {a for a in held | used if not BASE <= a < END and a not in copied and a not in screen}
    if len(other & used) > STRAY:
        return None
    if len([a for a in other if not _past(m, a)]) > LOOSE:
        return None
    for a in range(BASE, top):
        if end.stamp[a] > s.step and end.ram[a] != m.ram[a] and max(
                end.seen[a], end.last[a]) > end.stamp[a]:  # fmt: skip
            return None
    return top - BASE


def _past(m: Scout, a: int) -> bool:
    """A byte of the copier: an instruction of it that ran, or what it read (the packed file)."""
    ran = m.first[a] or m.first[a - 1] or m.first[a - 2]
    return bool(ran or m.spent[a] or (not m.stamp[a] and m.seen[a]))


def crt(name: str, body: bytes) -> bytes:
    """A plain cartridge of 8K (`GAME` high) or 16K at `$8000`."""
    title = re.sub(r"[^A-Z0-9 ]", " ", re.split(r"[(\[]", name)[0].upper()).strip()[:31]
    head = MAGIC + struct.pack(">IHHBB", 0x40, 0x100, 0, 0, int(len(body) == HALF - BASE))
    out = head + bytes(6) + title.encode().ljust(32, b"\0")
    for at in range(0, len(body), 0x4000):
        part = body[at : at + 0x4000]
        out += b"CHIP" + struct.pack(">IHHHH", 16 + len(part), 0, 0, BASE + at, len(part)) + part
    return out


def find(route: Route, name: str) -> Cartridge | None:
    """The cartridge in the file, not yet proven."""
    got = entered(route)
    if got is None:
        return None
    pc, step = got
    s = trail.begin(route, pc, step)
    if bytes(s.at.ram[BASE + 4 : BASE + 9]) != CBM80:
        return None  # (something else ran there before)
    size = size_of(s)
    if size is None:
        return None
    body = bytearray(s.at.ram[BASE : BASE + size])
    was = body[0] | body[1] << 8
    body[0:2] = pc.to_bytes(2, "little")  # (a copy may have it changed, so that a reset is one)
    return Cartridge(s, pc, crt(Path(name).stem, bytes(body)), size, (was, pc))


def prove(route: Route, c: Cartridge) -> dict[str, Any]:
    """The cartridge run from power-on, its screens compared with the file's."""
    try:
        m = open_machine(c.image, "crt", None, None)
    except PathError as exc:
        return {"ok": False, "why": str(exc), "rests": []}
    reason, pc, detail = m.go(WAIT, (c.entry, 0))
    if reason != "at":
        return {"ok": False, "rests": [], "why": "the cartridge does not reach its first "
                f"instruction: {reason} at {hx(pc)} {detail}".strip()}  # fmt: skip
    return proof.run(route, c.start, [], machine=m, within=(BASE, HALF))


def take(route: Route, name: str) -> tuple[Cartridge, dict[str, Any]] | None:
    """(the cartridge, its proof) when the file is a copied one."""
    c = find(route, name)
    if c is None:
        return None
    got = prove(route, c)
    return (c, got) if got["ok"] else None

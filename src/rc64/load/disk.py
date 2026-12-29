"""Commodore disk images read in Python: the directory, every file's bytes by its
sector chain, load addresses and the sector error bytes.

Layouts are recognised by file size alone (`LAYOUTS`): D64 with 35 or 40 tracks, D71 (two D64
sides), D81 (80 tracks of 40 sectors), each with or without one error byte per sector after the
data. A D64 or D71 directory starts at track 18 sector 1 (header at 18/0), a D81 directory at
40/3 (header at 40/0). A directory entry's type byte gives the file type (bits 0-3: DEL, SEQ, PRG,
USR, REL), locked (bit 6) and closed (bit 7); a type byte of 0 is an unused or scratched slot.

A file is its sector chain: each sector's first two bytes link to the next track and sector, a
link to track 0 ends the file with the second byte as the index of its last used byte. A chain
that links off the disk (`link_off_disk`), visits a sector twice (`chain_loop`) or ends more than
one block before the directory's count (`short_chain`) leaves that file unreadable with the
reason and the sector; the other files are read.

Reading is not decoding: every file's bytes are kept whatever its type, so a later stage can
rebuild the image byte for byte. Which files are programs is not decided here (see
`analyze/finish/part_loads.py`): the file type does not say code or data.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any

TYPES = ("DEL", "SEQ", "PRG", "USR", "REL")
PAD = 0xA0


class DiskError(ValueError):
    pass


def _d64_zones(t: int) -> int:
    return 21 if t <= 17 else 19 if t <= 24 else 18 if t <= 30 else 17


@dataclass(frozen=True)
class Layout:
    format: str
    tracks: int
    errors: bool

    def sectors(self, track: int) -> int:
        if self.format == "d81":
            return 40
        # a D71's second side (tracks 36-70) repeats the first side's zones
        return _d64_zones(track - 35 if self.format == "d71" and track > 35 else track)

    @property
    def total(self) -> int:
        return sum(self.sectors(t) for t in range(1, self.tracks + 1))

    @property
    def size(self) -> int:
        return self.total * 256 + (self.total if self.errors else 0)

    @property
    def header(self) -> tuple[int, int]:
        return (40, 0) if self.format == "d81" else (18, 0)

    @property
    def directory(self) -> tuple[int, int]:
        return (40, 3) if self.format == "d81" else (18, 1)


LAYOUTS = {
    lay.size: lay
    for fmt, tracks in (("d64", 35), ("d64", 40), ("d71", 70), ("d81", 80))
    for errors in (False, True)
    for lay in [Layout(fmt, tracks, errors)]
}


def layout_of(data: bytes) -> Layout | None:
    return LAYOUTS.get(len(data))


def petscii_text(name: bytes) -> str:
    """A file name as printable text: letters and digits as typed, others as `{$XX}`."""
    out = []
    for b in name:
        if 0x41 <= b <= 0x5A:
            out.append(chr(b + 0x20))  # unshifted PETSCII letters: lower case on screen
        elif 0xC1 <= b <= 0xDA:
            out.append(chr(b - 0x80))
        elif 0x20 <= b <= 0x40 or b in (0x5B, 0x5D):
            out.append(chr(b))
        else:
            out.append(f"{{${b:02X}}}")
    return "".join(out)


def from_text(text: str) -> bytes:
    """A name typed by a user (`--boot part1`) as PETSCII bytes: letters to unshifted PETSCII."""
    return bytes(ord(c) - 0x20 if "a" <= c <= "z" else ord(c) for c in text)


@dataclass
class Entry:
    index: int
    type: str
    closed: bool
    locked: bool
    name: bytes
    track: int
    sector: int
    blocks: int
    data: bytes | None = None
    error: str | None = None  # why the file cannot be read (`chain_loop at 18/1`)
    sectors: list[tuple[int, int]] = field(default_factory=list)
    bad: list[tuple[int, int, int]] = field(default_factory=list)  # error sectors on its chain
    load: int | None = None  # a T64 entry's start (its data holds no load address)
    offset: int | None = None  # a T64 entry's data offset in the file

    @property
    def text(self) -> str:
        return petscii_text(self.name)

    @property
    def load_address(self) -> int | None:
        if self.load is not None:
            return self.load
        if self.type != "PRG" or self.data is None or len(self.data) < 2:
            return None
        return self.data[0] | self.data[1] << 8

    def program(self) -> bytes | None:
        """The file as a PRG: load address and payload (a T64 entry gets its address put back)."""
        if self.data is None:
            return None
        if self.load is not None:
            return bytes([self.load & 0xFF, self.load >> 8]) + self.data
        return self.data

    def to_json(self) -> dict[str, Any]:
        prg = self.program()
        load = self.load_address
        out: dict[str, Any] = {
            "index": self.index,
            "type": self.type,
            "closed": self.closed,
            "locked": self.locked,
            "name": self.text,
            "name_hex": self.name.hex(),
            "blocks": self.blocks,
            "load_address": f"${load:04X}" if load is not None else None,
            "length": len(prg) if prg is not None else None,
            "sha256": hashlib.sha256(prg).hexdigest() if prg is not None else None,
        }
        if self.load is None:  # (a tape entry has no track and sector)
            out["track"], out["sector"] = self.track, self.sector
        if self.error:
            out["error"] = self.error
        if self.bad:
            out["bad_sectors"] = [[t, s, c] for t, s, c in self.bad]
        return out


@dataclass
class Container:
    format: str
    name: bytes
    id: bytes
    entries: list[Entry]
    errors: list[tuple[int, int, int]] = field(default_factory=list)  # (track, sector, code)
    notes: list[str] = field(default_factory=list)
    tracks: int = 0

    def boot(self, name: str | bytes | None = None) -> Entry:
        """The file `LOAD"*",8,1` takes (the first closed, readable PRG), or the one named."""
        if name is not None:
            want = name if isinstance(name, bytes) else from_text(name)
            for e in self.entries:
                if e.name == want or (isinstance(name, str) and e.text == name):
                    if e.type != "PRG" or e.data is None:
                        why = e.error or f"it is a {e.type} file"
                        raise DiskError(f"{e.text!r} cannot boot: {why}")
                    return e
            raise DiskError(f"no file {petscii_text(want)!r} in the directory")
        for e in self.entries:
            if e.type == "PRG" and e.closed and e.data is not None and len(e.data) >= 3:
                return e
        raise DiskError("the image holds no readable PRG to boot")

    def match(self, pattern: bytes) -> Entry | None:
        """The first entry in directory order the CBM pattern names (`*` ends, `?` one char)."""
        for e in self.entries:
            if e.type != "DEL" and wildcard(pattern, e.name):
                return e
        return None

    def to_json(self, boot: Entry | None = None) -> dict[str, Any]:
        out: dict[str, Any] = {
            "format": self.format,
            "name": petscii_text(self.name),
            "id": petscii_text(self.id),
            "files": [e.to_json() for e in self.entries],
            "boot": boot.text if boot is not None else None,
            "boot_index": boot.index if boot is not None else None,
            "sector_errors": [[t, s, c] for t, s, c in self.errors],
        }
        if self.tracks:
            out["tracks"] = self.tracks
        if self.notes:
            out["notes"] = list(self.notes)
        return out


def wildcard(pattern: bytes, name: bytes) -> bool:
    for i, p in enumerate(pattern):
        if p == 0x2A:  # '*'
            return True
        if i >= len(name) or (p != 0x3F and p != name[i]):  # '?'
            return False
    return len(pattern) == len(name)


class _Disk:
    def __init__(self, data: bytes, lay: Layout) -> None:
        self.data, self.lay = data, lay
        self.offset: dict[tuple[int, int], int] = {}
        n = 0
        for t in range(1, lay.tracks + 1):
            for s in range(lay.sectors(t)):
                self.offset[(t, s)] = n
                n += 1
        self.code: dict[tuple[int, int], int] = {}
        if lay.errors:
            base = lay.total * 256
            self.code = {ts: data[base + i] for ts, i in self.offset.items()}

    def sector(self, t: int, s: int) -> bytes | None:
        i = self.offset.get((t, s))
        return None if i is None else self.data[i * 256 : i * 256 + 256]

    def chain(self, e: Entry) -> None:
        if e.track == 0:
            e.data = b""
            return
        out = bytearray()
        seen: set[tuple[int, int]] = set()
        t, s = e.track, e.sector
        while True:
            sec = self.sector(t, s)
            if sec is None:
                e.error = f"link_off_disk at {t}/{s}"
                return
            if (t, s) in seen:
                e.error = f"chain_loop at {t}/{s}"
                return
            seen.add((t, s))
            e.sectors.append((t, s))
            if self.code.get((t, s), 1) not in (0, 1):
                e.bad.append((t, s, self.code[(t, s)]))
            if sec[0] == 0:
                out += sec[2 : max(2, sec[1] + 1)]
                break
            out += sec[2:]
            t, s = sec[0], sec[1]
        if e.blocks and len(e.sectors) < e.blocks - 1:
            e.error = f"short_chain at {t}/{s}: {len(e.sectors)} of {e.blocks} blocks"
            return
        e.data = bytes(out)


def read(data: bytes) -> Container:
    """The directory and files of a D64, D71 or D81 image."""
    lay = layout_of(data)
    if lay is None:
        raise DiskError(f"{len(data)} bytes is no D64, D71 or D81 layout")
    disk = _Disk(data, lay)
    head = disk.sector(*lay.header)
    assert head is not None
    if lay.format == "d81":
        name, ident = head[0x04:0x14], head[0x16:0x18]
    else:
        name, ident = head[0x90:0xA0], head[0xA2:0xA4]
    entries: list[Entry] = []
    seen: set[tuple[int, int]] = set()
    t, s = lay.directory
    notes: list[str] = []
    index = 0
    while t:
        sec = disk.sector(t, s)
        if sec is None or (t, s) in seen:
            notes.append(f"directory chain {'loops' if sec else 'leaves the disk'} at {t}/{s}")
            break
        seen.add((t, s))
        for k in range(8):
            raw = sec[k * 32 : k * 32 + 32]
            kind = raw[2]
            if kind == 0:
                continue
            e = Entry(
                index=index,
                type=TYPES[kind & 7] if kind & 7 < len(TYPES) else f"?{kind & 7}",
                closed=bool(kind & 0x80),
                locked=bool(kind & 0x40),
                name=bytes(raw[5:21]).rstrip(bytes([PAD])),
                track=raw[3],
                sector=raw[4],
                blocks=raw[30] | raw[31] << 8,
            )
            index += 1
            disk.chain(e)
            entries.append(e)
        t, s = sec[0], sec[1]
    errors = sorted((ts[0], ts[1], c) for ts, c in disk.code.items() if c not in (0, 1))
    return Container(
        lay.format, bytes(name).rstrip(bytes([PAD])), bytes(ident), entries, errors, notes,
        lay.tracks,
    )  # fmt: skip


def listing(c: Container, boot: Entry | None = None) -> list[str]:
    """The directory as `rc64 init` and `tools/diskls.py` print it."""
    out = [f'{c.format} "{petscii_text(c.name)}" {petscii_text(c.id)}: {len(c.entries)} files']
    for e in c.entries:
        load = e.load_address
        mark = "boot" if boot is not None and e is boot else ""
        size = len(e.data) if e.data is not None else 0
        lock = ("" if e.closed else "*") + ("<" if e.locked else "")
        out.append(
            f"  {mark:4} {e.type:3}{lock:2} {e.blocks:4} {e.text:18} "
            + (f"${load:04X}" if load is not None else "     ")
            + f" {size:6} bytes"
            + (f"  unreadable: {e.error}" if e.error else "")
            + (f"  sector errors {len(e.bad)}" if e.bad else "")
        )
    for t, s, code in c.errors:
        out.append(f"  sector {t}/{s}: error code {code}")
    out += [f"  note: {n}" for n in c.notes]
    return out


def rebuild(data: bytes, files: dict[int, bytes]) -> bytes:
    """The image with each file (by directory index) written back over its own bytes: a D64,
    D71 or D81 file along its sector chain, a T64 entry at its offset (its data without the
    load address). Every other byte (BAM, directory, links, the other files, error bytes)
    stays as it is. A file of another length, or one that cannot be read, is refused."""
    from rc64.load import tape  # noqa: PLC0415

    out = bytearray(data)
    if tape.is_t64(data):
        c = tape.read(data)
        for i, new in files.items():
            e = c.entries[i]
            body = new[2:]
            if e.data is None or e.offset is None or len(body) != len(e.data):
                raise DiskError(f"{e.text!r}: the built file is not {len(e.data or b'')} bytes")
            out[e.offset : e.offset + len(body)] = body
        return bytes(out)
    lay = layout_of(data)
    if lay is None:
        raise DiskError(f"{len(data)} bytes is no D64, D71 or D81 layout")
    disk = _Disk(data, lay)
    c = read(data)
    for i, new in files.items():
        e = c.entries[i]
        if e.data is None or len(new) != len(e.data):
            raise DiskError(f"{e.text!r}: the built file is not {len(e.data or b'')} bytes")
        at = 0
        for t, sct in e.sectors:
            base = disk.offset[(t, sct)] * 256
            n = 254 if data[base] else max(0, data[base + 1] - 1)
            out[base + 2 : base + 2 + n] = new[at : at + n]
            at += n
    return bytes(out)

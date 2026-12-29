"""A small writer of D64, D71, D81 and T64 images for the tests.

`image([F("loader", prg), F("lvl1", data, "SEQ")])` lays the files out as a 1541 DOS would: the
header and BAM, the directory chain from 18/1 (40/3 on a D81) and each file's sector chain with
the standard interleave, skipping the directory track. Faults on purpose: `fault="loop"` (the
last sector links back to the first), `"off_disk"` (the first link points to track 99) and
`"short"` (the directory claims five blocks more than the chain holds). `errors` appends the
error bytes, every sector 1 except those given.
"""

from __future__ import annotations

from dataclasses import dataclass

from rc64.load.disk import TYPES, Layout


def petscii(name: str) -> bytes:
    return bytes(ord(c) - 0x20 if "a" <= c <= "z" else ord(c) for c in name)


@dataclass
class F:
    name: str
    data: bytes
    type: str = "PRG"
    closed: bool = True
    locked: bool = False
    fault: str | None = None


def image(
    files: list[F],
    fmt: str = "d64",
    tracks: int | None = None,
    errors: dict[tuple[int, int], int] | None = None,
    name: str = "test disk",
    ident: str = "t1",
) -> bytes:
    tracks = tracks or {"d64": 35, "d71": 70, "d81": 80}[fmt]
    lay = Layout(fmt, tracks, errors is not None)
    off: dict[tuple[int, int], int] = {}
    for t in range(1, tracks + 1):
        for s in range(lay.sectors(t)):
            off[(t, s)] = len(off)
    mem = bytearray(256 * len(off))
    used: set[tuple[int, int]] = set()
    dir_track = lay.header[0]

    def put(ts: tuple[int, int], sec: bytes) -> None:
        mem[off[ts] * 256 : off[ts] * 256 + 256] = sec.ljust(256, b"\0")

    def free_after(ts: tuple[int, int] | None) -> tuple[int, int]:
        start_t = 1 if ts is None else ts[0]
        for t in [*range(start_t, tracks + 1), *range(1, start_t)]:
            if t == dir_track:
                continue
            n = lay.sectors(t)
            first = 0 if ts is None or t != ts[0] else (ts[1] + 10) % n
            for k in range(n):
                cand = (t, (first + k) % n)
                if cand not in used:
                    used.add(cand)
                    return cand
        raise ValueError("disk full")

    entries = []
    for f in files:
        chunks = [f.data[i : i + 254] for i in range(0, len(f.data), 254)] or [b""]
        chain: list[tuple[int, int]] = []
        for _ in chunks:
            chain.append(free_after(chain[-1] if chain else None))
        for i, (ts, chunk) in enumerate(zip(chain, chunks, strict=True)):
            if i + 1 < len(chain):
                link = bytes(chain[i + 1])
            elif f.fault == "loop":
                link = bytes(chain[0])
            else:
                link = bytes([0, len(chunk) + 1])
            if i == 0 and f.fault == "off_disk":
                link = bytes([99, 0])
            put(ts, link + chunk)
        blocks = len(chain) + (5 if f.fault == "short" else 0)
        entries.append((f, chain[0], blocks))

    # the directory: eight 32-byte entries a sector
    dir_ts = [lay.directory]
    while len(dir_ts) * 8 < len(entries):
        t, s = dir_ts[-1]
        dir_ts.append((t, (s + 3) % lay.sectors(t)))
    for k, ts in enumerate(dir_ts):
        sec = bytearray(256)
        nxt = dir_ts[k + 1] if k + 1 < len(dir_ts) else (0, 0xFF)
        sec[0:2] = bytes(nxt)
        for j, (f, first, blocks) in enumerate(entries[k * 8 : k * 8 + 8]):
            e = bytearray(32)
            e[2] = TYPES.index(f.type) | (0x80 if f.closed else 0) | (0x40 if f.locked else 0)
            e[3], e[4] = first
            e[5:21] = petscii(f.name).ljust(16, b"\xa0")
            e[30], e[31] = blocks & 0xFF, blocks >> 8
            if j:
                sec[j * 32 + 2 : j * 32 + 32] = e[2:]
            else:
                sec[2:32] = e[2:]
        put(ts, bytes(sec))
        used.add(ts)

    head = bytearray(256)
    if fmt == "d81":
        head[0:3] = bytes([40, 3, 0x44])
        head[0x04:0x14] = petscii(name).ljust(16, b"\xa0")
        head[0x16:0x18] = petscii(ident)[:2].ljust(2, b"0")
        head[0x19:0x1B] = b"3D"
    else:
        head[0:4] = bytes([18, 1, 0x41, 0])
        for t in range(1, min(tracks, 35) + 1):
            n = lay.sectors(t)
            free = [s for s in range(n) if (t, s) not in used and t != 18]
            bits = sum(1 << s for s in free)
            head[4 * t : 4 * t + 4] = bytes([len(free), bits & 0xFF, bits >> 8 & 0xFF, bits >> 16])
        head[0x90:0xA0] = petscii(name).ljust(16, b"\xa0")
        head[0xA0:0xA2] = b"\xa0\xa0"
        head[0xA2:0xA4] = petscii(ident)[:2].ljust(2, b"0")
        head[0xA4] = 0xA0
        head[0xA5:0xA7] = b"2A"
        head[0xA7:0xAB] = b"\xa0" * 4
    put(lay.header, bytes(head))
    out = bytes(mem)
    if errors is not None:
        codes = bytearray([1] * len(off))
        for ts, code in errors.items():
            codes[off[ts]] = code
        out += bytes(codes)
    assert len(out) == lay.size
    return out


def t64(files: list[tuple[str, bytes]], end: dict[int, int] | None = None) -> bytes:
    """A T64 of PRG files given as (name, PRG bytes); `end` overrides an entry's end address."""
    n = len(files)
    head = bytearray(64 + 32 * n)
    head[0:32] = b"C64 tape image file".ljust(32, b"\0")
    head[0x20:0x22] = bytes([0, 1])
    head[0x22:0x24] = bytes([n, 0])
    head[0x24:0x26] = bytes([n, 0])
    head[0x28:0x40] = b"TEST TAPE".ljust(24, b" ")
    body = bytearray()
    for i, (name, prg) in enumerate(files):
        start = prg[0] | prg[1] << 8
        stop = (end or {}).get(i, start + len(prg) - 2)
        e = bytearray(32)
        e[0], e[1] = 1, 0x82
        e[2:4] = start.to_bytes(2, "little")
        e[4:6] = (stop & 0xFFFF).to_bytes(2, "little")
        e[8:12] = (len(head) + len(body)).to_bytes(4, "little")
        e[16:32] = petscii(name).ljust(16, b" ")
        head[64 + 32 * i : 96 + 32 * i] = e
        body += prg[2:]
    return bytes(head + body)

"""A PNG writer for previews, standard library only.

8-bit indexed images with the 16 C64 colours as the palette: signature, `IHDR`, `PLTE`, `IDAT`
(filter 0 on every row, fixed compression level) and `IEND`. No time or text chunk, so the same
pixels always give the same file. `read` is the matching reader (chunk CRCs checked, inflate,
filter 0 only); the tests use it, the build never does.
"""

from __future__ import annotations

import struct
import zlib
from binascii import crc32

SIGNATURE = b"\x89PNG\r\n\x1a\n"
LEVEL = 9
# a commonly used PAL palette ("Pepto"), index = C64 colour number
PALETTE: tuple[tuple[int, int, int], ...] = (
    (0x00, 0x00, 0x00),
    (0xFF, 0xFF, 0xFF),
    (0x68, 0x37, 0x2B),
    (0x70, 0xA4, 0xB2),
    (0x6F, 0x3D, 0x86),
    (0x58, 0x8D, 0x43),
    (0x35, 0x28, 0x79),
    (0xB8, 0xC7, 0x6F),
    (0x6F, 0x4F, 0x25),
    (0x43, 0x39, 0x00),
    (0x9A, 0x67, 0x59),
    (0x44, 0x44, 0x44),
    (0x6C, 0x6C, 0x6C),
    (0x9A, 0xD2, 0x84),
    (0x6C, 0x5E, 0xB5),
    (0x95, 0x95, 0x95),
)

Pixels = list[bytearray]  # rows of palette indexes


def canvas(width: int, height: int, colour: int = 0) -> Pixels:
    return [bytearray([colour]) * width for _ in range(height)]


def scale(pixels: Pixels, n: int) -> Pixels:
    """The same picture with every pixel an `n` by `n` block, so small C64 graphics are
    legible at modern pixel sizes. `n` of 1 or less returns the rows as they are."""
    if n <= 1:
        return pixels
    out: Pixels = []
    for row in pixels:
        big = bytearray(v for v in row for _ in range(n))
        out.extend(bytearray(big) for _ in range(n))
    return out


def _chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", crc32(kind + body))


def encode(pixels: Pixels) -> bytes:
    """The PNG file for rows of palette indexes (0-15), all rows the same width."""
    height = len(pixels)
    width = len(pixels[0]) if pixels else 0
    if not width or any(len(r) != width for r in pixels):
        raise ValueError("a preview needs at least one pixel and rows of one width")
    if any(v > 15 for r in pixels for v in r):
        raise ValueError("a pixel is not one of the 16 colours")
    raw = b"".join(b"\x00" + bytes(r) for r in pixels)
    return b"".join(
        (
            SIGNATURE,
            _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 3, 0, 0, 0)),
            _chunk(b"PLTE", bytes(v for rgb in PALETTE for v in rgb)),
            _chunk(b"IDAT", zlib.compress(raw, LEVEL)),
            _chunk(b"IEND", b""),
        )
    )


def read(data: bytes) -> tuple[int, int, Pixels]:
    """(width, height, rows) of a file `encode` wrote. Raises `ValueError` on a bad signature,
    CRC, colour type or filter."""
    if data[:8] != SIGNATURE:
        raise ValueError("not a PNG")
    at, width, height, idat = 8, 0, 0, b""
    while at < len(data):
        (n,) = struct.unpack(">I", data[at : at + 4])
        kind, body = data[at + 4 : at + 8], data[at + 8 : at + 8 + n]
        (crc,) = struct.unpack(">I", data[at + 8 + n : at + 12 + n])
        if crc != crc32(kind + body):
            raise ValueError(f"bad CRC in {kind!r}")
        if kind == b"IHDR":
            width, height, depth, ctype, *_ = struct.unpack(">IIBBBBB", body)
            if (depth, ctype) != (8, 3):
                raise ValueError("not an 8-bit indexed image")
        elif kind == b"IDAT":
            idat += body
        at += 12 + n
    raw = zlib.decompress(idat)
    rows: Pixels = []
    for y in range(height):
        line = raw[y * (width + 1) : (y + 1) * (width + 1)]
        if line[0] != 0:
            raise ValueError("a row uses a filter")
        rows.append(bytearray(line[1:]))
    return width, height, rows

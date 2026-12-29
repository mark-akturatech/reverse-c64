"""Cartridge inputs: the CRT container (type 0 only) and raw 8K/16K ROM dumps with CBM80.

A CRT file is a 64-byte header (`C64 CARTRIDGE   `, header length, version, hardware type,
EXROM, GAME, name) followed by CHIP packets (`CHIP`, packet length, chip type, bank, load
address, size, then the ROM bytes). Type 0 is a plain cartridge: 8K at $8000 (EXROM 0, GAME 1),
16K at $8000-$BFFF (EXROM 0, GAME 0) or Ultimax (EXROM 1, GAME 0, ROMH at $E000). Every other
type banks its ROM through cartridge registers, which one 64 KB image cannot describe, so it is
refused by name. A raw dump carries no lines: they follow from the size.
"""

from __future__ import annotations

import struct
from typing import Any

from rc64 import kbdata
from rc64.load.image import Image, sha256

MAGIC = b"C64 CARTRIDGE   "
CBM80 = bytes([0xC3, 0xC2, 0xCD, 0x38, 0x30])
WINDOWS = ((0x8000, 0xC000), (0xE000, 0x10000))  # ROML (+ ROMH for 16K), Ultimax ROMH


class CartError(ValueError):
    pass


def is_raw_dump(data: bytes) -> bool:
    return len(data) in (0x2000, 0x4000) and data[4:9] == CBM80


def type_name(t: int) -> str:
    try:
        return str(kbdata.table("crt_types")["types"].get(str(t), f"type {t}"))
    except kbdata.KBMissing:
        return f"type {t}"


def parse_crt(data: bytes) -> tuple[dict[str, Any], list[tuple[int, bytes]]]:
    if not data.startswith(MAGIC) or len(data) < 0x40:
        raise CartError("not a CRT file (no `C64 CARTRIDGE` header)")
    hlen, version, hw, exrom, game = struct.unpack(">IHHBB", data[16:26])
    if hlen < 0x40 or hlen > len(data):
        raise CartError(f"CRT header length {hlen} is not valid")
    name = data[32:64].rstrip(b"\0").decode("latin-1")
    if hw != 0:
        raise CartError(
            f"CRT hardware type {hw} ({type_name(hw)}) is a banked cartridge: "
            "only type 0 (plain 8K, 16K or Ultimax) is supported yet"
        )
    chips: list[dict[str, Any]] = []
    payloads: list[tuple[int, bytes]] = []
    off = hlen
    while off < len(data):
        if data[off : off + 4] != b"CHIP" or off + 16 > len(data):
            raise CartError(f"no CHIP packet at file offset {off}")
        plen, ctype, bank, addr, size = struct.unpack(">IHHHH", data[off + 4 : off + 16])
        body = data[off + 16 : off + 16 + size]
        if len(body) != size or plen < 16 + size:
            raise CartError(f"CHIP at file offset {off} is truncated ({len(body)} of {size} bytes)")
        if not any(lo <= addr and addr + size <= hi for lo, hi in WINDOWS):
            raise CartError(f"CHIP at ${addr:04X} with {size} bytes leaves the cartridge windows")
        if bank != 0:
            raise CartError(f"CHIP bank {bank}: banked type 0 files are not supported")
        chips.append(
            {"addr": addr, "size": size, "offset": off + 16, "bank": bank, "chip_type": ctype}
        )
        payloads.append((addr, body))
        off += plen
    if not chips:
        raise CartError("the CRT file has no CHIP packets")
    cart = {
        "container": "crt",
        "type": hw,
        "type_name": type_name(hw),
        "name": name,
        "version": version,
        "exrom": exrom,
        "game": game,
        "lines_from": "header",
        "chips": chips,
    }
    return cart, payloads


def load_crt(data: bytes, load: int | None = None) -> Image:
    cart, payloads = parse_crt(data)
    img = Image(format="crt", source_sha256=sha256(data), raw=data)
    img.cart = cart
    for addr, body in payloads:
        img.put(addr, body)
    img.load_address = min(a for a, _ in payloads)
    return img


def load_cartrom(data: bytes, load: int | None = None) -> Image:
    if not is_raw_dump(data):
        raise CartError("not a raw cartridge dump (8K or 16K with CBM80 at offset 4)")
    base = 0x8000 if load is None else load
    img = Image(format="cartrom", load_address=base, source_sha256=sha256(data), raw=data)
    img.cart = {
        "container": "raw",
        "type": 0,
        "type_name": type_name(0),
        "name": "",
        "exrom": 0,
        "game": 1 if len(data) == 0x2000 else 0,
        "lines_from": "size",
        "chips": [{"addr": base, "size": len(data), "offset": 0, "bank": 0, "chip_type": 0}],
    }
    img.put(base, data)
    return img


def rebuild(cart: dict[str, Any], raw: bytes, memory: bytes) -> bytes:
    """The cartridge file with every chip's bytes taken from `memory` (64 KB)."""
    out = bytearray(raw)
    for c in cart["chips"]:
        a, n, off = c["addr"], c["size"], c["offset"]
        out[off : off + n] = memory[a : a + n]
    return bytes(out)

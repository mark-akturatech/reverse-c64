"""A snapshot in the layout `vsf.build` wrote before vice-capture (the six short modules the
owner-check run of 2026-12-11 found VICE 3.10 refusing, `tmp/owner/probe/diag/hf_orig.vsf`):
MAINCPU 19 bytes, CIA 24, SID 52, VIC-II 1,785. For tests of `vsf.complete`."""

from __future__ import annotations

from rc64.load import vsf

RAM = bytes((i * 7 + (i >> 8)) & 0xFF for i in range(0x10000))
CPU = {"a": 0x11, "x": 0x22, "y": 0x33, "sp": 0xE0, "pc": 0x080D, "p": 0x24}
VIC = bytes(range(0x40, 0x80))
CIA1 = bytes(range(0x60, 0x78))
CIA2 = bytes(range(0x90, 0xA8))
SID = bytes(range(0xC0, 0xE0))
COLOUR = bytes(i % 16 for i in range(1024))


def old_snapshot(origin: bytes | None = b'{"tool": "rc64 unpack"}') -> bytes:
    head = vsf.MAGIC + bytes([2, 0]) + b"C64SC".ljust(16, b"\0") + vsf.VERSION_MAGIC + bytes(8)
    pc = CPU["pc"]
    regs = bytes([CPU["a"], CPU["x"], CPU["y"], CPU["sp"], pc & 0xFF, pc >> 8, CPU["p"]])
    out = (
        head
        + vsf.module("MAINCPU", 1, 4, bytes(8) + regs + bytes(4))
        + vsf.module("C64MEM", 0, 1, bytes([0x35, 0x2F, 0, 0]) + RAM + bytes(15))
        + vsf.module("CIA1", 2, 5, CIA1)
        + vsf.module("CIA2", 2, 5, CIA2)
        + vsf.module("SID", 1, 5, bytes(4) + SID + bytes(16))
        + vsf.module("VIC-II", 1, 3, b"\x01" + VIC + bytes(761 - 65) + COLOUR)
    )
    return out + (vsf.module(vsf.ORIGIN, 1, 0, origin) if origin is not None else b"")

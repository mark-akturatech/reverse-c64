"""The raw renderer: any PRG as KickAssembler source of `.byte` lines at its load address.

It knows nothing about code or data. Its job is to prove the verify gate end to end for any
binary before a disassembler exists.
"""

from __future__ import annotations

BYTES_PER_LINE = 16


class RawRenderError(ValueError):
    """The PRG cannot be rendered (too short to hold a load address and a byte)."""


def load_address(prg: bytes) -> int:
    if len(prg) < 2:
        raise RawRenderError("PRG is shorter than its two-byte load address")
    return prg[0] | prg[1] << 8


def render(prg: bytes, name: str = "program") -> str:
    """KickAssembler source that assembles back to `prg` byte for byte.

    A PRG holding only a load address cannot round-trip: KickAssembler writes load address
    $0000 for a source that emits no bytes, so it is refused.
    """
    load = load_address(prg)
    body = prg[2:]
    if not body:
        raise RawRenderError("PRG has a load address but no bytes")
    lines = [
        f"// {name}: raw rendering, {len(body)} bytes at ${load:04X}",
        f"*=${load:04X}",
    ]
    for i in range(0, len(body), BYTES_PER_LINE):
        chunk = body[i : i + BYTES_PER_LINE]
        lines.append("    .byte " + ",".join(f"${b:02X}" for b in chunk))
    return "\n".join(lines) + "\n"

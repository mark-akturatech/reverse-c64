"""Port a C64 VICE snapshot to the layout of another VICE version.

VICE refuses a snapshot written by an older release, and the CPU, CIA and VIC-II modules change
layout between releases, so the version number cannot simply be edited. This takes a snapshot
saved by the target VICE (the template: any snapshot of a C64 at the READY prompt) and
transplants the old snapshot's program state into it: RAM and the `$00/$01` port, the CPU
registers, the VIC-II registers and colour RAM, the SID registers, and the CIA registers with
their timers, latches and interrupt masks. Everything else (drive, raster position, timer phase)
stays as the template has it, so the result is not cycle exact.

Usage: uv run python tools/vsfport.py <old.vsf> <template.vsf> <out.vsf>
"""

from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path

import rc64.load.vsf as vsf

# CIA module bytes shared by every pinned layout: ORA, ORB, DDRA, DDRB, timer A and B counters,
# TOD, SDR, IER, CRA, CRB, timer A and B latches, IFR
CIA_COMMON = 21


def _cpu_offset(mods: dict[str, tuple[int, int, bytes]]) -> int:
    major, minor, _ = mods["MAINCPU"]
    return vsf.PINNED["MAINCPU"][(major, minor)]["clock"]


def _layout(name: str, mods: dict[str, tuple[int, int, bytes]]) -> dict[str, int]:
    major, minor, _ = mods[name]
    try:
        return vsf.PINNED[name][(major, minor)]
    except KeyError:
        raise vsf.SnapshotError(f"{name} {major}.{minor} is not a known layout") from None


def port(old: bytes, template: bytes) -> bytes:
    _, src = vsf._modules(old)
    vsf.parse(old)  # refuses unknown layouts with a clear message
    vsf.parse(template)
    _, dst = vsf._modules(template)
    bodies = {name: bytearray(body) for name, (_ma, _mi, body) in dst.items()}

    if len(src["C64MEM"][2]) != len(dst["C64MEM"][2]):
        raise vsf.SnapshotError("C64MEM modules differ in size")
    bodies["C64MEM"][:] = src["C64MEM"][2]
    so, do = _cpu_offset(src), _cpu_offset(dst)
    bodies["MAINCPU"][do : do + 7] = src["MAINCPU"][2][so : so + 7]
    for name in ("CIA1", "CIA2"):
        if name in src and name in dst:
            bodies[name][:CIA_COMMON] = src[name][2][:CIA_COMMON]
    if "SID" in src and "SID" in dst:
        sl, dl = _layout("SID", src), _layout("SID", dst)
        bodies["SID"][dl["regs"] : dl["regs"] + 32] = src["SID"][2][sl["regs"] : sl["regs"] + 32]
    if "VIC-II" in src and "VIC-II" in dst:
        sl, dl = _layout("VIC-II", src), _layout("VIC-II", dst)
        s = src["VIC-II"][2]
        bodies["VIC-II"][dl["regs"] : dl["regs"] + 64] = s[sl["regs"] : sl["regs"] + 64]
        bodies["VIC-II"][dl["colour"] : dl["colour"] + 1024] = s[sl["colour"] : sl["colour"] + 1024]

    # rebuild the file: the template's header, then its modules in order with the new bodies
    off = len(vsf.MAGIC) + 2 + 16
    if template[off : off + len(vsf.VERSION_MAGIC)] == vsf.VERSION_MAGIC:
        off += len(vsf.VERSION_MAGIC) + 8
    out = bytearray(template[:off])
    for name, (major, minor, _body) in dst.items():
        body = bytes(bodies[name])
        out += name.encode().ljust(16, b"\0") + bytes([major, minor])
        out += struct.pack("<I", 22 + len(body)) + body
    return bytes(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("old", type=Path)
    ap.add_argument("template", type=Path)
    ap.add_argument("out", type=Path)
    args = ap.parse_args(argv)
    try:
        data = port(args.old.read_bytes(), args.template.read_bytes())
    except vsf.SnapshotError as e:
        print(f"vsfport: {e}", file=sys.stderr)
        return 1
    args.out.write_bytes(data)
    s = vsf.parse(data)
    print(f"{args.out}: PC ${s.cpu['pc']:04X} SP ${s.cpu['sp']:02X}, {len(data)} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

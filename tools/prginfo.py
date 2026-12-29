"""Summarise a PRG: load range, size, SHA-256 and, for a BASIC program, its lines and SYS target.

Usage: uv run python tools/prginfo.py <file.prg> [--json]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

BASIC_START = 0x0801
SYS_TOKEN = 0x9E
_SYS_ARG = re.compile(rb"\s*\(?\s*(\d+)")


@dataclass
class BasicLine:
    number: int
    address: int
    sys_target: int | None


@dataclass
class PrgInfo:
    path: str
    load: int
    end: int  # last address written, inclusive
    size: int  # file size, load address included
    sha256: str
    basic: list[BasicLine] = field(default_factory=list)

    @property
    def sys_target(self) -> int | None:
        return next((ln.sys_target for ln in self.basic if ln.sys_target is not None), None)


def basic_lines(load: int, body: bytes, start: int = BASIC_START) -> list[BasicLine]:
    """Walk the BASIC line links from `start`; stop at the end marker or a broken link."""
    lines: list[BasicLine] = []
    addr = start
    while True:
        off = addr - load
        if off < 0 or off + 4 > len(body):
            break
        link = body[off] | body[off + 1] << 8
        if link == 0:
            break
        number = body[off + 2] | body[off + 3] << 8
        end = body.find(b"\x00", off + 4)
        if end < 0 or link <= addr:
            break
        text = body[off + 4 : end]
        target = None
        if SYS_TOKEN in text:
            m = _SYS_ARG.match(text, text.index(SYS_TOKEN) + 1)
            target = int(m.group(1)) if m else None
        lines.append(BasicLine(number, addr, target))
        addr = link
    return lines


def info(path: Path) -> PrgInfo:
    data = path.read_bytes()
    if len(data) < 2:
        raise ValueError(f"{path}: shorter than a load address")
    load = data[0] | data[1] << 8
    body = data[2:]
    result = PrgInfo(
        str(path), load, load + len(body) - 1, len(data), hashlib.sha256(data).hexdigest()
    )
    # BASIC programs start at $0801; some load at $0800 with the leading zero byte included.
    if load <= BASIC_START <= result.end:
        result.basic = basic_lines(load, body)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("prg")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        r = info(Path(args.prg))
    except (OSError, ValueError) as exc:
        print(f"prginfo: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps({**asdict(r), "sys_target": r.sys_target}, indent=2))
        return 0
    print(f"file    {r.path}")
    print(f"load    ${r.load:04X}-${r.end:04X}  ({r.size - 2} bytes, {r.size} with header)")
    print(f"sha256  {r.sha256}")
    for ln in r.basic:
        sys_part = f"  SYS {ln.sys_target} (${ln.sys_target:04X})" if ln.sys_target else ""
        print(f"basic   line {ln.number} at ${ln.address:04X}{sys_part}")
    if r.sys_target is not None:
        print(f"entry   ${r.sys_target:04X}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

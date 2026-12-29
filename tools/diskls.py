"""List a disk or tape image (D64, D71, D81, T64), or extract one file from it.

Usage: uv run python tools/diskls.py IMAGE [NAME -o FILE]

Without NAME: the directory (type, blocks, name, load address, bytes), the file `LOAD"*",8,1`
boots marked, unreadable files with their reason, sector errors. With NAME: that file's bytes
(a PRG with its load address; a T64 entry with its start put back) written to FILE. NAME is
matched as typed (`part2`) or with CBM wildcards (`pa*`).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from rc64.load import disk, formats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("image", type=Path)
    ap.add_argument("name", nargs="?")
    ap.add_argument("-o", "--out", type=Path)
    a = ap.parse_args(argv)
    try:
        c = formats.container(a.image.read_bytes())
    except (disk.DiskError, formats.FormatError) as exc:
        print(f"diskls: {exc}", file=sys.stderr)
        return 2
    if a.name is None:
        try:
            boot: disk.Entry | None = c.boot()
        except disk.DiskError:
            boot = None
        print("\n".join(disk.listing(c, boot)))
        return 0
    e = c.match(disk.from_text(a.name)) or next((x for x in c.entries if x.text == a.name), None)
    if e is None:
        print(f"diskls: no file {a.name!r}", file=sys.stderr)
        return 2
    data = e.program()
    if data is None:
        print(f"diskls: {e.text!r} is unreadable: {e.error}", file=sys.stderr)
        return 2
    out = a.out or Path(e.text + (".prg" if e.type == "PRG" else f".{e.type.lower()}"))
    out.write_bytes(data)
    print(f"{e.text}: {len(data)} bytes to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

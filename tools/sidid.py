"""Name known music players, packers and library routines in a file by byte signature.

    uv run python tools/sidid.py <file> [--cfg sidid.cfg] [--table table.json] [--load ADDR]

Runs the matcher `rc64 analyze` uses (`rc64.sigmatch`) on a PRG (two-byte load address), a
PSID/RSID file's data, or a raw binary with `--load`. Signatures come from the rc64 knowledge
base, plus a SIDId configuration file (`--cfg`, or RC64_SIDID_CFG) and a table of your own in
the KB table's format (`--table`). One line per match: name, family, span, source. Needs no
workspace.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from rc64.analyze.code import signatures  # noqa: E402


def load(path: Path, at: int | None) -> tuple[int, bytes]:
    """(load address, bytes) of a PRG, a SID file's data or a raw binary."""
    raw = path.read_bytes()
    if at is not None:
        return at, raw
    if raw[:4] in (b"PSID", b"RSID"):
        off = int.from_bytes(raw[6:8], "big")
        addr = int.from_bytes(raw[8:10], "big")
        data = raw[off:]
        if addr == 0:  # the data starts with its own load address
            addr, data = data[0] | data[1] << 8, data[2:]
        return addr, data
    return raw[0] | raw[1] << 8, raw[2:]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("file", type=Path)
    ap.add_argument("--cfg", type=Path, help="a SIDId configuration file (sidid.cfg)")
    ap.add_argument("--table", type=Path, help="a signature table in the KB table's format")
    ap.add_argument("--load", help="load address of a raw binary (hex)")
    a = ap.parse_args(argv)
    try:
        addr, data = load(a.file, int(a.load.lstrip("$"), 16) if a.load else None)
    except (OSError, IndexError, ValueError) as exc:
        print(f"sidid: {a.file}: {exc}", file=sys.stderr)
        return 2
    table = signatures.kb_signatures()
    warns: list[str] = []
    if a.table:
        more, w = signatures.user_table(a.table)
        table, warns = table + more, warns + w
    cfg = a.cfg or (Path(os.environ[signatures.ENV]) if os.environ.get(signatures.ENV) else None)
    if cfg:
        more, w = signatures.user_signatures(cfg)
        table, warns = table + more, warns + w
    for text in warns:
        print(f"warning: {text}", file=sys.stderr)
    for h in signatures.match_all(table, data, None):
        e = h["sig"]
        src = "user" if e["source"] == "user" else "kb"
        entries = "".join(
            f" {k}=${addr + h['start'] + off:04X}" for k, off in sorted(e["entries"].items())
        )
        print(
            f"{e['name']}  {e['family']}  ${addr + h['start']:04X}-${addr + h['end']:04X}  "
            f"{src}{entries}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

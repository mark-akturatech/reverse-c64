"""The `packer_probe` pass: is the loaded program packed?

A packed program is a BASIC `SYS` stub, a short decruncher and a compressed payload. Analysing
those bytes describes the decruncher, not the program, so the probe says so before any other
stage runs:

- `derived`: a packer signature (KB table, family `packer`, or the user's table) matches at the
  `SYS` address. `rc64 analyze` stops on it (`--packed` goes on);
- `inferred`: no signature, but the bytes after a short code run are a payload of at least
  `MIN_PAYLOAD` bytes whose byte entropy is at least `MIN_ENTROPY` bits (compressed data is near
  8; code and tables are well under 7). A program with a large compressed asset looks the same,
  so this only reports, with an open question naming `rc64 unpack`.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from rc64 import sigmatch
from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.code.basic import sys_targets
from rc64.analyze.code.signatures import TABLE_ENV, TABLE_SETTING, kb_signatures, user_table
from rc64.analyze.util import hx, image
from rc64.store.records import Record

MIN_PAYLOAD = 1024  # bytes
MIN_ENTROPY = 7.2  # bits per byte
MAX_DECRUNCHER = 512  # bytes of code between the SYS address and the payload
STEP = 16  # payload starts tried, this far apart
MAX_LINES = 64  # BASIC lines followed looking for the SYS
REM_TOKEN = 0x8F


def entropy(data: bytes) -> float:
    """Shannon entropy of the byte values, in bits per byte."""
    n = len(data)
    if not n:
        return 0.0
    return -sum(c / n * math.log2(c / n) for c in Counter(data).values())


def sys_entry(prg: bytes) -> int | None:
    """The first `SYS` address of the BASIC program a PRG at `$0801` holds (following the
    line links, a `REM` ending its line), else None."""
    if len(prg) < 8 or prg[0] | prg[1] << 8 != 0x0801:
        return None
    body = prg[2:]
    at, seen = 0, set[int]()
    while at + 4 <= len(body) and at not in seen and len(seen) < MAX_LINES:
        seen.add(at)
        link = body[at] | body[at + 1] << 8
        end = body.find(b"\0", at + 4)
        line = body[at + 4 : end if end > 0 else len(body)]
        hits = sys_targets(_before_rem(line))
        if hits:
            return hits[0][0]
        if link < 0x0801 or end < 0:
            return None
        at = link - 0x0801
    return None


def is_basic(prg: bytes) -> bool:
    """A chain of BASIC lines at `$0801` ending with a zero link in the file."""
    if len(prg) < 6 or prg[0] | prg[1] << 8 != 0x0801:
        return False
    body, at, seen = prg[2:], 0, set[int]()
    while at + 2 <= len(body) and at not in seen and len(seen) < 4096:
        link = body[at] | body[at + 1] << 8
        if link == 0:
            return bool(seen)
        seen.add(at)
        if not 0x0801 + at < link <= 0x0801 + len(body):
            return False
        at = link - 0x0801
    return False


def _before_rem(line: bytes) -> bytes:
    """The line up to a `REM` outside quotes (the rest is a comment BASIC never runs)."""
    quote = False
    for i, b in enumerate(line):
        if b == 0x22:
            quote = not quote
        elif b == REM_TOKEN and not quote:
            return line[:i]
    return line


def packer_signatures(ctx_table: str | None) -> tuple[list[dict[str, Any]], list[str]]:
    """The KB's packer signatures and the user table's (`RC64_SIGNATURES` or the
    `signatures.table` setting), and the warnings for what of the user table cannot be read."""
    import os  # noqa: PLC0415

    table = [e for e in kb_signatures() if e.get("family") == "packer"]
    warnings: list[str] = []
    p = os.environ.get(TABLE_ENV) or ctx_table
    if p:
        own, warnings = user_table(Path(p).expanduser())
        table += [e for e in own if e.get("family") == "packer"]
    return table, warnings


def signature_at(table: list[dict[str, Any]], data: bytes, at: int) -> dict[str, Any] | None:
    """The first packer signature whose match starts exactly at `at`."""
    for e in table:
        segs = e.get("segments") or sigmatch.parse_pattern(e["pattern"])
        hit = sigmatch.find(segs, data, None, at)
        if hit is not None and hit[0] == at:
            return e
    return None


def payload(img_data: bytes | bytearray, entry: int, end: int) -> tuple[int, float] | None:
    """(start, entropy) of the first payload the shape rule takes: from a point at most
    `MAX_DECRUNCHER` bytes past the entry to the end of the load."""
    for s in range(entry, min(entry + MAX_DECRUNCHER, end) + 1, STEP):
        if end - s < MIN_PAYLOAD:
            return None
        h = entropy(bytes(img_data[s:end]))
        if h >= MIN_ENTROPY:
            return s, h
    return None


class PackerProbe(Pass):
    name = "packer_probe"
    stage = "load"
    needs = frozenset({"image"})
    produces = frozenset({"packed_input"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        img = image(view)
        if img.format != "prg" or img.load_address is None:
            return
        entry = sys_entry(img.raw)
        end = img.load_address + len(img.raw) - 2
        if entry is None or not img.load_address <= entry < end:
            return
        data = bytes(img.data)
        table, warnings = packer_signatures(ctx.setting(TABLE_SETTING, None))
        for w in warnings:  # (the signatures pass says so too, but only if the analysis runs)
            yield self.unknown(
                "signature_table",
                "signatures",
                w,
                "fix the table or unset the setting; packers were matched on the rest",
                "observed",
            )
        sig = signature_at(table, data, entry)
        if sig is not None:
            rec: dict[str, Any] = {
                "basis": "signature",
                "packer": sig["name"],
                "signature": sig["id"],
                "entry": hx(entry),
                "payload": [hx(entry), hx(end)],
                "exit_stage": sig.get("exit_stage"),
            }
            yield self.rec("packed_input", "packed_input:main", "derived", rec)
            return
        got = payload(data, entry, end)
        if got is None:
            return
        start, h = got
        rec = {
            "basis": "shape",
            "packer": None,
            "entry": hx(entry),
            "payload": [hx(start), hx(end)],
            "entropy": round(h, 3),
        }
        r = self.rec("packed_input", "packed_input:main", "inferred", rec)
        yield r
        yield self.unknown(
            "packed",
            hx(entry),
            f"the {end - start} bytes from {hx(start)} have {h:.2f} bits of entropy per byte, "
            "the shape of a compressed payload behind a decruncher",
            f"run `rc64 unpack {Path(ctx.input_name).name} -o <name>.vsf` and analyse the "
            "snapshot; if the program only holds a compressed asset, ignore this",
            "inferred",
            [r.id],
            {"entropy": round(h, 3), "payload": [hx(start), hx(end)]},
        )

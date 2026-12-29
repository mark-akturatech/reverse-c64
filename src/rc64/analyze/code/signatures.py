"""The `signatures` pass: name known music players, packers and library routines from byte
signatures, before any model sees the program.

Signatures come from the KB table (`kb/tables/signatures.json`, written by this project) and,
when the user sets one, from a SIDId configuration file (`RC64_SIDID_CFG` or the
`signatures.sidid_cfg` setting), which is read in place and never copied. Each match is a
`signature_match` (`derived`: the bytes are observed to match) with the declared entry
addresses. `entries` walks those as inferred code and `labels` names them.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from rc64 import kbdata, sigmatch
from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.util import hx, image, parse_hex, program_mask
from rc64.store.records import Record

ENV = "RC64_SIDID_CFG"
SETTING = "signatures.sidid_cfg"
TABLE_ENV = "RC64_SIGNATURES"  # a table of your own, in the KB table's format (with entries)
TABLE_SETTING = "signatures.table"


def kb_signatures() -> list[dict[str, Any]]:
    try:
        return list(kbdata.table("signatures")["signatures"])
    except kbdata.KBMissing:
        return []


def user_file(ctx_setting: str | None) -> Path | None:
    p = os.environ.get(ENV) or ctx_setting
    return Path(p).expanduser() if p else None


def user_table(path: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """A user's own table in the KB table's format (`source: user`), and warnings."""
    import json  # noqa: PLC0415

    try:
        entries = json.loads(path.read_text())["signatures"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return [], [f"signature table {path} cannot be read ({exc})"]
    out, warns = [], []
    for n, e in enumerate(entries):
        try:
            segs = sigmatch.parse_pattern(e["pattern"])
            out.append(
                {
                    "id": str(e.get("id") or f"user.{e['name']}"),
                    "family": e.get("family", "player"),
                    "name": e["name"],
                    "segments": segs,
                    "entries": {k: int(v) for k, v in (e.get("entries") or {}).items()},
                    "source": "user",
                }
            )
        except (sigmatch.SigError, KeyError, TypeError, ValueError) as exc:
            warns.append(f"signature table {path}: entry {n}: {exc}")
    return out, warns


def user_signatures(path: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """The signatures of a SIDId configuration file as table entries (`source: user`), and the
    warnings for what could not be read."""
    try:
        text = path.read_text(errors="replace")
    except OSError as exc:
        return [], [f"signature file {path} cannot be read ({exc.strerror or exc})"]
    sigs, warns = sigmatch.parse_cfg(text)
    out = []
    count: dict[str, int] = {}
    for s in sigs:
        n = count[s.name] = count.get(s.name, 0) + 1
        out.append(
            {
                "id": f"user.{s.name}" + (f".{n}" if n > 1 else ""),
                "family": "player",
                "name": s.name,
                "segments": s.segments,
                "entries": {},
                "source": "user",
            }
        )
    return out, [f"signature file {path}: {w}" for w in warns]


def match_all(
    table: list[dict[str, Any]], data: bytes, mask: bytes | bytearray | None
) -> list[dict[str, Any]]:
    """Every match of every signature: `{sig, start, end}` in address order."""
    hits: list[dict[str, Any]] = []
    seen: list[tuple[str, int, int]] = []  # one match per name and place (alternatives agree)
    for e in table:
        segs = e.get("segments") or sigmatch.parse_pattern(e["pattern"])
        for s, end in sigmatch.find_all(segs, data, mask):
            if any(n == e["name"] and a < end and s < b for n, a, b in seen):
                continue
            seen.append((e["name"], s, end))
            hits.append({"sig": e, "start": s, "end": end})
    hits.sort(key=lambda h: (h["start"], h["sig"]["id"]))
    return hits


class Signatures(Pass):
    name = "signatures"
    needs = frozenset({"image"})
    uses = frozenset({"routine", "ins"})
    produces = frozenset({"signature_match"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        img = image(view)
        mask = program_mask(view)
        table = kb_signatures()
        warns: list[str] = []
        own = os.environ.get(TABLE_ENV) or ctx.setting(TABLE_SETTING, None)
        if own:
            more, w = user_table(Path(own).expanduser())
            table, warns = table + more, warns + w
        path = user_file(ctx.setting(SETTING, None))
        if path is not None:
            more, w = user_signatures(path)
            table, warns = table + more, warns + w
        for n, text in enumerate(warns[:20]):
            yield self.unknown(
                "user_file",
                f"signatures:{n}",
                text,
                "fix the file or unset the setting; the analysis ran on the other signatures",
            )
        if not table:
            return
        # the tables are read on every run; the matching is redone only when the bytes it
        # reads or the tables change
        digest = hashlib.sha1(bytes(mask)).hexdigest()
        key = (digest, tuple((e["id"], str(e.get("pattern") or e.get("segments"))) for e in table))
        cached = view.artifact("signature_hits")
        if cached is not None and cached[0] == key:
            hits = cached[1]
        else:
            hits = match_all(table, bytes(img.data), mask)
            view.artifacts["signature_hits"] = (key, hits)
        routines = []
        for r in view.of("routine"):
            for lo, hi in r.data.get("ranges", []):
                routines.append((parse_hex(lo), parse_hex(hi), r.id))
        ids = [f"signature_match:{h['sig']['id']}@{hx(h['start'])}" for h in hits]
        for n, h in enumerate(hits):
            e, s, end = h["sig"], h["start"], h["end"]
            inside = sorted(rid for lo, hi, rid in routines if lo < end and s < hi)
            entries = {
                name: hx(s + off)
                for name, off in sorted(e.get("entries", {}).items())
                if 0 <= s + off <= 0xFFFF
            }
            overlaps = sorted(
                ids[m]
                for m, o in enumerate(hits)
                if m != n and o["start"] < end and s < o["end"] and o["sig"]["name"] != e["name"]
            )
            data: dict[str, Any] = {
                "signature": e["id"],
                "family": e["family"],
                "name": e["name"],
                "start": hx(s),
                "end": hx(end),
                "source": "user" if e["source"] == "user" else "kb",
                "entries": entries,
            }
            if inside:
                data["routine"] = inside[0]
                data["routines"] = inside
            if overlaps:
                data["overlaps"] = overlaps
            yield self.rec("signature_match", ids[n], "derived", data)

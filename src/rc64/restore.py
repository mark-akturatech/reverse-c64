"""Texts and tables that somebody changed before the program was packed, put back.

A copy of a program may hold other words than its publisher wrote. No analysis can see that; another
copy of the same program can. The file says what is there now, what belongs there and who has it:

    {"schema": 1, "items": [{"what": "...", "find": "hex", "put": "hex", "source": "..."}]}

`apply` replaces every place that holds `find` in the workspace's program, before anything reads it,
and notes each in the project's provenance (`restored`). The file that came in stays as it was
under `input/original/`. An item that is found nowhere is refused: it is about another copy.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from rc64.analyze.util import hx
from rc64.facts import Facts
from rc64.store.workspace import Workspace

NAME = "restore.json"  # in the workspace's `.rc64/`
LEAST = 4  # bytes that are enough to know a place by


class RestoreError(RuntimeError):
    pass


def read(path: Path) -> list[dict[str, Any]]:
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
        items = [{**x, "find": bytes.fromhex(x["find"]), "put": bytes.fromhex(x["put"]),
                  "what": str(x["what"]), "source": str(x["source"])}
                 for x in body["items"]]  # fmt: skip
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RestoreError(f"{path}: {type(exc).__name__}: {exc}") from None
    for x in items:
        if len(x["find"]) != len(x["put"]) or len(x["find"]) < LEAST or x["find"] == x["put"]:
            raise RestoreError(f"{x['what']}: `find` and `put` are as long as each other, at "
                               f"least {LEAST} bytes, and not the same")  # fmt: skip
    return items


def places(ram: bytes, find: bytes) -> list[int]:
    out, at = [], ram.find(find)
    while at >= 0:
        out.append(at)
        at = ram.find(find, at + len(find))
    return out


def apply(ws: Workspace) -> list[dict[str, Any]]:
    """The rows written to the provenance; none without a file, or when it was done before."""
    from rc64.clean import proof  # noqa: PLC0415
    from rc64.start import write  # noqa: PLC0415

    path = ws.dir / NAME
    proj = ws.project()
    prov = dict(proj.get("provenance") or {"route": "as_is", "tool": "rc64 restore"})
    if not path.is_file() or prov.get("restored"):
        return []
    if proj.get("container") or ws.program_format not in ("prg", "vsf", "crt"):
        raise RestoreError(f"a {proj['format']} input has no one program to put them into")
    data, fmt = ws.program_path.read_bytes(), ws.program_format
    ram = proof.memory(data, fmt)
    new: dict[int, int] = {}
    rows = []
    for x in read(path):
        at = places(ram, x["find"])
        if not at:
            raise RestoreError(f"{x['what']}: what should be replaced is not in the program")
        for a in at:
            new |= {a + i: b for i, b in enumerate(x["put"])}
        rows.append({"what": x["what"], "source": x["source"], "at": [hx(a) for a in at],
                     "bytes": len(x["put"])})  # fmt: skip
    if write.named(ws) and (at_code := sorted(_code(ws) & set(new))):
        raise RestoreError(f"the workspace holds names already, and {hx(at_code[0])} is code: "
                           "they were given for what is there")  # fmt: skip
    if "original" not in prov:
        from rc64 import boot_route  # noqa: PLC0415

        prov["original"] = boot_route.keep_original(ws, ws.program_path.name, data)
    out = proof.patched(data, fmt, new)
    ws.program_path.write_bytes(out)
    proj |= {"sha256": hashlib.sha256(out).hexdigest(), "size": len(out),
             "provenance": {**prov, "restored": rows}}  # fmt: skip
    ws.write_json(ws.project_path, proj, "project")
    return rows


def _code(ws: Workspace) -> set[int]:
    """The bytes of the instructions found so far. A text may change under names that were given
    already (the questions about it move with its bytes and are asked again), code may not."""
    return {a + i for a, x in Facts.load(ws).ins().items() for i in range(int(x["len"]))}


def said(prov: dict[str, Any]) -> str:
    """The sentence of a release's README ("" when nothing was put back)."""
    rows = prov.get("restored") or []
    if not rows:
        return ""
    by: dict[str, list[str]] = {}
    for r in rows:
        by.setdefault(r["source"], []).append(r["what"])
    told = "; ".join(f"{_list(what)} (from {src})" for src, what in by.items())
    return ("In the file it was taken from, some texts were not the publisher's. The originals "
            f"were put back: {told}.")  # fmt: skip


def _list(words: list[str]) -> str:
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"

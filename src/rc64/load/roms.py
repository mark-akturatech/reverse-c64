"""Find the C64 ROM images in the installed VICE (or $RC64_ROM_DIR) and identify them by hash.

ROM bytes are read at analysis time and never copied into the repository or a workspace.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path

from rc64 import kbdata

KINDS = ("kernal", "basic", "chargen")
BASE = {"kernal": 0xE000, "basic": 0xA000, "chargen": 0xD000}
SIZE = {"kernal": 0x2000, "basic": 0x2000, "chargen": 0x1000}


@dataclass
class RomSet:
    images: dict[str, bytes] = field(default_factory=dict)
    parts: dict[str, str] = field(default_factory=dict)  # kind -> part number or "unidentified"
    paths: dict[str, str] = field(default_factory=dict)
    searched: list[str] = field(default_factory=list)

    @property
    def found(self) -> bool:
        return bool(self.images)


def search_dirs() -> list[Path]:
    out = []
    env = os.environ.get("RC64_ROM_DIR")
    if env:
        out.append(Path(env))
    for p in kbdata.table("rom_images")["search"]:
        if not p.startswith("$"):
            out.append(Path(p))
    return out


def locate() -> RomSet:
    """The first directory that holds images wins; within it the default parts are preferred."""
    table = kbdata.table("rom_images")
    by_hash = {i["sha256"]: i for i in table["images"]}
    default = table["default"]
    rs = RomSet()
    for d in search_dirs():
        rs.searched.append(str(d))
        if not d.is_dir():
            continue
        for kind in KINDS:
            if kind in rs.images:
                continue
            cands = sorted(d.glob(f"{kind}*"))
            pick = next((c for c in cands if default[kind] in c.name), cands[0] if cands else None)
            if pick is None:
                continue
            data = pick.read_bytes()
            if len(data) != SIZE[kind]:
                continue
            info = by_hash.get(hashlib.sha256(data).hexdigest())
            rs.images[kind] = data
            rs.parts[kind] = info["part"] if info else "unidentified"
            rs.paths[kind] = str(pick)
        if rs.images:
            break
    return rs

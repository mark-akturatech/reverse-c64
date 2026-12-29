"""Prove the loops and macros of a readable tree before it is written:
the tree is assembled in a temporary directory and every byte the orig tree accounts for is
compared with the image. A block that differs, fails or warns stays unrolled."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from rc64 import toolchain
from rc64.analyze.util import parse_hex
from rc64.render import manifest


def prove(out: Any, blobs: manifest.Blobs, image: Any) -> None:
    """Leave in `out` the trees with every block that passes."""
    rep, said = out.repeats, out.languages
    if rep is None or not (rep.blocks or said) or _same(out, blobs, image):
        return
    if said:
        rep.apply([])
        if not _same(out, blobs, image):
            said.undo([rep.base])
            rep.apply()
            if _same(out, blobs, image):
                return
    good = []
    for b in rep.blocks if len(rep.blocks) > 1 else []:
        rep.apply([b])
        if _same(out, blobs, image):
            good.append(b)
    rep.apply(good)
    if good and not _same(out, blobs, image):
        rep.apply([])


def _same(out: Any, blobs: manifest.Blobs, image: Any) -> bool:
    with tempfile.TemporaryDirectory(prefix="rc64-repeats-") as tmp:
        root = Path(tmp) / "src"
        for path, lines in out.files.items():
            p = root / path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        for path, (data, kind, _extra) in blobs.items():
            if kind == "source":
                p = root / path
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(data)
        try:
            b = toolchain.assemble(root / "main.asm", Path(tmp) / "out",
                                   toolchain.WORKSPACE_IGNORED)  # fmt: skip
        except toolchain.ToolchainError:
            return False
        if not b.ok or b.prg is None or b.warnings:
            return False
        got = b.prg.read_bytes()
    base, body = got[0] | got[1] << 8, got[2:]
    for m in out.orig_linemap:
        for a in range(parse_hex(m["start"]), parse_hex(m["end"])):
            if not 0 <= a - base < len(body) or body[a - base] != image.read(a):
                return False
    return True

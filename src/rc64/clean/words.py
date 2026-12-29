"""What the clean source may not say: a name of something that was removed,
anywhere, and a word about the crack but where the start of the program is told."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rc64.clean.scrub import CRACK, TOLD, WORD
from rc64.style import wording

APART = ("exact", "build", "release", ".rc64", "pruned")  # directories that are not the source
# pages of the workspace that hold others' words, a record of the work or what the passes read
RECORDS = (
    "TERMINOLOGY.md",
    "docs/research.md",
    "docs/REVIEW.md",
    "docs/VERIFICATION.md",
    "docs/OPEN-QUESTIONS.md",
)


def found(root: Path, state: dict[str, Any]) -> list[tuple[str, int, str]]:
    """(file, line, what is wrong) in the source and the pages under `root`."""
    if not state:
        return []
    names = frozenset(state.get("names") or [])
    left = bool(state.get("stuck"))  # (what could not go keeps its one line)
    out = []
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if p.suffix not in (".asm", ".md") or rel.parts[0] in APART or str(rel) in RECORDS:
            continue
        code = p.suffix == ".asm"
        for n, ln in enumerate(p.read_text(encoding="utf-8").split("\n"), 1):
            out += [(str(rel), n, f"{w} was removed") for w in WORD.findall(ln) if w in names]
            if not state.get("crack") or str(rel) in TOLD or code and left:
                continue
            at = wording.comment_at(ln) if code else 0
            m = CRACK.search(ln[at:] if at >= 0 else "")
            if m:
                out.append((str(rel), n, f"{m.group(0)!r}: the crack is not part of the program"))
    return out

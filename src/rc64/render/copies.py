"""The names of a loop's copies in the pages (final-rewrite, on repeated-code).

The source writes repeated code once, so `write_slot_7_sprite` is no name in it: the page says what
the source has, `place_sprite_in_slot[7].write_slot_sprite`. The line map of the last build knows
both. A list of every copy is written as its first and last."""

from __future__ import annotations

import json
import re
from pathlib import Path

WORD = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")
ENTRY = re.compile(
    r"(?P<q>`?)(?P<loop>[A-Za-z_]\w*)\[(\d+)\](?P=q)(?:, (?P=q)(?P=loop)\[\d+\](?P=q))+"
)


def names(root: Path) -> dict[str, str]:
    """A copy's flat name -> how the source says it (empty before a build)."""
    p = root / "build" / "linemap.json"
    if not p.is_file():
        return {}
    return {r["name"]: str(r["label"]).removesuffix(".start")
            for r in json.loads(p.read_text(encoding="utf-8"))
            if r.get("name") and "[" in str(r.get("label"))}  # fmt: skip


def page(text: str, said: dict[str, str]) -> str:
    if not said:
        return text
    text = WORD.sub(lambda m: said.get(m[0], m[0]), text)

    def ends(m: re.Match[str]) -> str:
        nums = [int(n) for n in re.findall(r"\[(\d+)\]", m[0])]
        if len(nums) < 3 or nums != list(range(nums[0], nums[0] + len(nums))):
            return m[0]
        q, loop = m["q"], m["loop"]
        return f"{q}{loop}[{nums[0]}]{q} to {q}{loop}[{nums[-1]}]{q}"

    return ENTRY.sub(ends, text)


def write(root: Path, paths: list[Path]) -> None:
    said = names(root)
    for p in dict.fromkeys(paths) if said else ():
        if p.suffix == ".md" and p.is_file():
            old = p.read_text(encoding="utf-8")
            if (new := page(old, said)) != old:
                p.write_text(new, encoding="utf-8")

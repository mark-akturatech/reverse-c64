"""The comment linter and the layout check (PLAN 2.8a). Failures are refusals with the rule's
name; nothing is rewritten. The rules live in `rc64.style.comments` (house-style), shared with
`rc64 style` and the quality score. The density cap is not enforced here (N5 measures it)."""

from __future__ import annotations

from typing import Any

from rc64.semantics.naming import IDENT, KEYWORDS, MNEMONICS, Refused
from rc64.style import comments


def _raise(found: list[tuple[str, str]]) -> None:
    for code, detail in found:
        raise Refused(code, detail)


def header(text: str, routine: bool = False) -> None:
    """A header or section header; `routine`: a routine header, checked against the template
    (a description first, then `Requires:`, `Preserves:`, `Mutates:`, `Notes:` with `- `
    items)."""
    if "//" in text:
        raise Refused("header_slashes", "a header holds no `//` (the renderer adds them)")
    _raise(comments.raw_addresses(text, header=True))
    if routine:
        _raise(comments.header(text.splitlines(), with_address=False))


def comment(
    text: str, ins: dict[str, Any] | None, labels: dict[int, str], tool: bool = False
) -> None:
    """A line comment on the instruction `ins` (None for a comment on a data row). `tool`: a
    comment written by the renderer from facts, held to the raw-address rule only."""
    names: set[str] = set()
    if ins is not None:
        at = int(str(ins["addr"]).lstrip("$"), 16)
        names = {labels[a].lower() for a in (ins.get("op"), at) if a in labels}
    _raise(comments.inline(text, ins["mn"] if ins is not None else None, names, tool))


def layout(entries: list[dict[str, Any]], extent: int) -> None:
    total = sum(int(e["bytes"]) * int(e.get("repeat", 1)) for e in entries)
    if total != extent:
        raise Refused("layout_sum", f"the layout covers {total} bytes, the object has {extent}")
    seen: set[str] = set()
    for e in entries:
        name = e.get("label")
        if name is None:
            continue
        low = name.lower()
        if not IDENT.match(name) or low in MNEMONICS or low in KEYWORDS:
            raise Refused("layout_label", f"{name!r} is not a usable sub-label")
        if low in seen:
            raise Refused("layout_label", f"sub-label {name!r} is used twice")
        seen.add(low)

"""The "Computed tables" part of `docs/ASSETS.md`: every table the
`table_formulas` pass fitted, with the formula the source writes it as, and every near fit with
the entries that differ."""

from __future__ import annotations

import re
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.render import fills

COLUMN = {"lo": "low bytes", "hi": "high bytes", "lohi": "low bytes, then high bytes",
          "hilo": "high bytes, then low bytes", "words": "words"}  # fmt: skip


def formula(facts: Facts, oid: str) -> str | None:
    """The formula of one object, for its own section."""
    got = fills.placed(facts).get(oid)
    if got is None or not re.search(r"\bi\b", str(got[0]["expr"])):
        return None  # (one value over and over: nothing was computed)
    d, col = got
    part = COLUMN.get(col)
    return f"`{d['expr']}`" + (f" ({part})" if part else "")


def lines(facts: Facts, names: dict[int, str]) -> list[str]:
    objects = {o.id: o.data for o in facts.of("object")}

    def where(oid: str) -> tuple[int, str]:
        s, e = parse_hex(objects[oid]["start"]), parse_hex(objects[oid]["end"])
        return s, f"`{names.get(s) or oid}` | `{hx(s)}-{hx(e - 1)}`"

    rows: list[tuple[int, str]] = []
    for oid, (d, _col) in fills.placed(facts).items():
        if (said := formula(facts, oid)) is None:
            continue
        s, at = where(oid)
        rows.append((s, f"| {at} | {said} | {_cell(d.get('comment'))} |"))
    for r in facts.of("table_near"):
        s, at = where(r.data["object"])
        missed = ", ".join(str(m) for m in r.data["missed"])
        rows.append((s, f"| {at} | none: entries {missed} differ | {_cell(r.data['comment'])} |"))
    if not rows:
        return []
    return [
        "## Computed tables",
        "",
        "Tables whose bytes a formula gives back exactly; the source writes them as that formula.",
        "",
        "| table | addresses | formula | what it is |",
        "|---|---|---|---|",
        *(row for _s, row in sorted(rows)),
        "",
    ]


def _cell(text: Any) -> str:
    return str(text or "").replace("|", "\\|")

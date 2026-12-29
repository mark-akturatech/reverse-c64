"""The text a library entry holds: a routine's purpose, header and
claims with the names the program has today, as the renderer shows them (`semantics/shown.py`),
and never a tool's name.

What still names a cell or routine nobody named (`dat_variable_bcd0`, `sub_8e36`) says nothing in
another program, so the claim, the purpose or the whole header item that holds it is left out and
counted. A header section left with no item goes too.
"""

from __future__ import annotations

import re
from typing import Any

from rc64.facts import Facts
from rc64.semantics.shown import WORD, names_of

SECTION = re.compile(r"^[A-Z][A-Za-z]*:\s*$")
TOOL_TIERS = ("auto", "derived")


def tool_names(facts: Facts, text: str) -> list[str]:
    """The words of `text` that only a tool named: a label of a tool's tier, or a word shaped as
    one (its prefix and address) that no answer gave."""
    n = names_of(facts)
    if "library_tool_labels" not in facts.memo:
        facts.memo["library_tool_labels"] = {
            str(r.data["name"]) for r in facts.of("label") if r.data.get("tier") in TOOL_TIERS
        }
    auto = facts.memo["library_tool_labels"]
    out = []
    for w in dict.fromkeys(WORD.findall(text)):
        if w in n.given:
            continue
        if w in auto or w in n.tools or n._encoded(w) is not None:
            out.append(w)
    return out


def is_tool_label(facts: Facts, label: str) -> bool:
    """A record's own label that is a tool's name taken over (so nobody named the routine)."""
    n = names_of(facts)
    return label in n.tools or n._encoded(label) is not None


def _answered(facts: Facts) -> dict[str, str]:
    """Tool name -> the name an answer gave since the last analysis: the label records still
    hold the tool's (after an analysis `Names` maps them itself)."""
    out: dict[str, str] = {}
    for lab in facts.of("label"):
        if lab.data.get("tier") not in TOOL_TIERS:
            continue
        for kind in ("r", "d", "v"):
            rec = facts.semantics.get(f"{kind}:{lab.data['addr']}")
            if isinstance(rec, dict) and rec.get("label"):
                out[str(lab.data["name"])] = str(rec["label"])
                break
    return out


def _items(header: str) -> list[list[str]]:
    """The header's items: a section line, or an item with the lines that continue it."""
    out: list[list[str]] = []
    for ln in header.splitlines():
        if out and ln[:1].isspace() and not SECTION.match(out[-1][0]):
            out[-1].append(ln)
        else:
            out.append([ln])
    return out


def _header(facts: Facts, header: str) -> tuple[str, int]:
    items = _items(header)
    keep = [x for x in items if not tool_names(facts, "\n".join(x))]
    out = [
        x
        for i, x in enumerate(keep)
        if not SECTION.match(x[0]) or (i + 1 < len(keep) and not SECTION.match(keep[i + 1][0]))
    ]
    return "\n".join(ln for x in out for ln in x), len(items) - len(keep)


def entry_text(facts: Facts, rec: dict[str, Any]) -> dict[str, Any]:
    """`purpose`, `header`, `claims` and `left_out` (how many of each held a tool's name)."""
    names, since = names_of(facts), _answered(facts)

    def show(s: str) -> str:
        return WORD.sub(lambda m: since.get(m.group(0), m.group(0)), names.text(s))

    purpose = show(str(rec.get("purpose") or ""))
    no_purpose = bool(tool_names(facts, purpose))
    header, lines = _header(facts, show(str(rec.get("header") or "")))
    said = [show(str(c["claim"])) for c in (rec.get("ai") or {}).get("claims") or []
            if c.get("claim")]  # fmt: skip
    claims = [c for c in said if not tool_names(facts, c)]
    return {
        "purpose": None if no_purpose else purpose or None,
        "header": header or None,
        "claims": claims,
        "left_out": {"purpose": int(no_purpose), "header": lines,
                     "claims": len(said) - len(claims)},
    }  # fmt: skip

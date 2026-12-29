"""Routine headers against the computed ABI.

A semantics header is the text the renderer will put above a routine, without `//` and
without the address line: the description, then `Requires:`, `Preserves:`, `Mutates:`,
`Notes:` (`Sets:` reads as `Mutates:`).
The ABI is the facts': `routine.inputs` (registers read before written in the routine's own
blocks), `summary.regs` (each register's exit value against its entry: `preserves`, `sets`,
`transforms`, `copies`; a register missing from it is unknown), and the routine's exits.
"""

from __future__ import annotations

import re
from typing import Any

from rc64.style import comments

REG = re.compile(r"\b([AXY])\b")
EXITS = re.compile(
    r"\b(never returns|does not return|doesn't return|no return|not return|caller's caller|"
    r"drops? (the|its) return|pulls? (the|its) return|stack drop|inline (arguments|args|data|"
    r"parameters)|jumps? out|exits? (via|through|by))\b",
    re.IGNORECASE,
)
Finding = tuple[str, str]


def regs_named(items: list[str]) -> set[str]:
    """Registers an item list names: `A`, `X` or `Y` as a word before the item's first colon
    (`- X: column offset`, `- A, X and Y: pushed ...`, `- X is purposely untouched`)."""
    out: set[str] = set()
    for it in items:
        lead = it.split(":", 1)[0] if ":" in it else " ".join(it.split()[:3])
        out |= set(REG.findall(lead))
    return out


def pushed_first(first_use: dict[str, str]) -> set[str]:
    """Registers whose first read only saves them (`PHA`, `TXA`/`TYA` straight into `PHA`)."""
    return {r for r, how in first_use.items() if how == "push"}


def check(
    text: str,
    routine: dict[str, Any] | None,
    summary: dict[str, Any] | None,
    first_use: dict[str, str] | None = None,
) -> list[Finding]:
    """Findings for one routine's semantics header (or purpose, when it has no header)."""
    lines = text.splitlines()
    out = list(comments.header(lines, with_address=False))
    if routine is None:
        return out
    secs = comments.sections(lines)
    inputs = {r.upper() for r in routine.get("inputs", []) if r in ("a", "x", "y")}
    inputs -= pushed_first(first_use or {})
    named = regs_named(secs.get("Requires", []))
    for r in sorted(inputs - named):
        out.append(("requires_missing", f"{r} is read before it is written; name it in Requires"))
    regs = (summary or {}).get("regs", {}) if summary and not summary.get("havoc") else None
    if regs is not None:
        for r in sorted(regs_named(secs.get("Preserves", []))):
            if regs.get(r) != "preserves":
                how = regs.get(r, "is changed (unknown exit value)")
                out.append(
                    ("preserves_contradicted", f"{r} under Preserves, but the routine {how}")
                )
        for r in sorted(regs_named(secs.get("Mutates", []))):
            if regs.get(r) == "preserves":
                out.append(
                    ("mutates_contradicted", f"{r} under Mutates, but the routine preserves it")
                )
    exits = []
    if routine.get("no_return"):
        exits.append("does not return")
    if routine.get("inline_args"):
        exits.append("takes inline arguments")
    if {x.get("kind") for x in routine.get("exits") or []} == {"above"}:
        exits.append("returns to its caller's caller")
    if exits and not EXITS.search(text):
        out.append(("exit_unstated", f"the routine {' and '.join(exits)}; say so in the header"))
    return out


def first_uses(ins_in_order: list[dict[str, Any]]) -> dict[str, str]:
    """For the entry block's instructions in order: how each of A, X, Y is first read
    (`push` when only saved on the stack, else `read`)."""
    out: dict[str, str] = {}
    for i, d in enumerate(ins_in_order):
        mn = d["mn"]
        nxt = ins_in_order[i + 1]["mn"] if i + 1 < len(ins_in_order) else ""
        if mn == "pha":
            out.setdefault("A", "push")
        elif mn in ("txa", "tya") and nxt == "pha":
            out.setdefault(mn[1].upper(), "push")
            out.setdefault("A", "write")
        else:
            for r in _reads(mn, d.get("mode", "")):
                out.setdefault(r, "read")
            for r in _writes(mn):
                out.setdefault(r, "write")
    return out


def _reads(mn: str, mode: str) -> set[str]:
    out = set()
    if mode in ("abx", "zpx", "izx"):
        out.add("X")
    if mode in ("aby", "zpy", "izy"):
        out.add("Y")
    if mn in ("sta", "adc", "sbc", "and", "ora", "eor", "cmp", "tax", "tay", "pha", "bit"):
        out.add("A")
    if mn in ("asl", "lsr", "rol", "ror") and mode in ("acc", "imp"):
        out.add("A")
    if mn in ("stx", "cpx", "txa", "txs", "inx", "dex"):
        out.add("X")
    if mn in ("sty", "cpy", "tya", "iny", "dey"):
        out.add("Y")
    return out


def _writes(mn: str) -> set[str]:
    return {
        "lda": {"A"}, "pla": {"A"}, "txa": {"A"}, "tya": {"A"},
        "ldx": {"X"}, "tax": {"X"}, "tsx": {"X"},
        "ldy": {"Y"}, "tay": {"Y"},
    }.get(mn, set())  # fmt: skip

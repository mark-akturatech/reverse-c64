"""What the program's numbers are called, as the source writes it (`_program.values`).

A group is one list of names that belong together (the kinds of river object, the screen's split
lines) with the instructions and the table bytes that use them. The same number means other things
elsewhere, so a name is written only where the group lists the place, and only when the text gives
the byte that is there. Texts asked about (`flat`) never show them: no earlier question moves.
"""

from __future__ import annotations

import re
from typing import Any

from rc64 import kbdata, kickexpr
from rc64.analyze.util import parse_hex
from rc64.facts import Facts

WORD = re.compile(r"[A-Za-z_][\w.]*")
ADDRESS = re.compile(r"\$[0-9A-Fa-f]{4}\b")
WIDTH = 92  # of a `.byte` row of names


def groups(facts: Facts) -> list[dict[str, Any]]:
    rec = (facts.semantics.get("_program") or {}).get("values") or {}
    return list(rec.get("groups") or [])


def value(text: str, names: dict[str, int]) -> int | None:
    """What an operand's text gives, None when it is no whole number of these names."""
    try:
        got, _margin = kickexpr.evaluate(text, 0, dict(names), {})
    except (kickexpr.ExprError, ZeroDivisionError):
        return None
    return int(got) if got == int(got) else None


def _rom(text: str, facts: Facts) -> tuple[str, dict[str, int]]:
    """An address of the system's ROM by the routine's name: `<$EB48` is `<SHFLOG`."""
    got: dict[str, int] = {}

    def name(m: re.Match[str]) -> str:
        a = parse_hex(m[0])
        entry = kbdata.rom_entry(a)
        if entry is None or entry[0] != a or facts.image.loaded(a):
            return m[0]
        got[entry[1]] = a
        return entry[1]

    return ADDRESS.sub(name, text), got


def _also(out: Any, facts: Facts, labels: dict[str, int], written: dict[int, str]) -> None:
    """Places that hold an address of the program or one of its constants: by that name."""
    code = facts.ins()
    for u in ((facts.semantics.get("_program") or {}).get("values") or {}).get("also") or []:
        at = parse_hex(u["at"])
        if at not in code or code[at]["mode"] != "imm" or at in out.at:
            continue
        text = WORD.sub(
            lambda m: written.get(labels[m[0]], m[0]) if m[0] in labels else m[0], u["as"]
        )
        text, rom = _rom(text, facts)
        names = {**labels, **rom, **out.values, **{n: a for a, n in written.items()}}
        if value(text, names) != int(code[at]["op"]):
            continue
        used = {n: names[n] for n in WORD.findall(text) if n in names}
        if all(n in out.values or n in labels or n in rom or v in written for n, v in used.items()):
            out.values.update({n: v for n, v in used.items() if n not in out.values})
            out.at[at] = text
            out.refs[at] = {(labels | rom)[n] for n in used if n in labels or n in rom}


def _define(out: Any, what: str, defs: list[tuple[str, str, int]]) -> None:
    """A block of definitions, without the names that have one (the facts may give a table's count
    the name an answer gave it before): the assembler takes each once."""
    fresh = [d for d in defs if d[0] not in out.values]
    if fresh:
        out.values.update({n: v for n, _said, v in fresh})
        out.blocks.append((what, fresh))


def apply(out: Any, facts: Facts, taken: set[str], labels: dict[str, int],
          written: dict[int, str]) -> None:  # fmt: skip
    """Put the groups into `out` (`render.constants.Constants`): a place that has a name from the
    facts keeps it, a name another thing has by now is left out with its uses."""
    code = facts.ins()
    from rc64.values import places, tunes  # noqa: PLC0415
    from rc64.values import written as lines  # noqa: PLC0415

    told = lines.said((facts.semantics.get("_program") or {}).get("values") or {})
    told |= places.words(facts)
    for g in groups(facts):
        names = {n["name"]: int(n["value"]) for n in g["names"] if n["name"] not in taken}
        names = {n: v for n, v in names.items() if out.values.get(n, v) == v}
        used = bool(told & set(names))
        for u in g["uses"]:
            at = parse_hex(u["at"])
            if at not in code or code[at]["mode"] != "imm" or at in out.at:
                continue
            if value(u["as"], names) == int(code[at]["op"]):
                out.at[at], used = u["as"], True
        by = {v: n for n, v in reversed(names.items())}
        for b in g["bytes"]:
            for a in range(parse_hex(b["from"]), parse_hex(b["to"]) + 1):
                name = by.get(facts.image.read(a)) if facts.image.loaded(a) else None
                if name and a not in out.data:
                    out.data[a], used = name, True
                    out.listed.add(a)
        if used:
            said = "${:02X}" if g.get("base") == "hex" else "{}"
            _define(out, g["what"], [(n, said.format(v), v) for n, v in names.items()])
    for what, fields in [*places.constants(facts), *tunes.constants(facts)]:
        fields = {n: v for n, v in fields.items() if n not in taken and out.values.get(n, v) == v}
        _define(out, what, [(n, str(v), v) for n, v in fields.items()])
    _also(out, facts, labels, written)


def rows(listed: set[int], data: dict[int, str], s: int, e: int) -> list[int]:
    """Where the rows of [s, e) begin so that names keep to the width."""
    out, wide = [s], 0
    for a in range(s, e):
        n = len(data[a]) + 2 if a in data else 4
        if a > s and (wide + n > WIDTH) and any(x in listed for x in range(s, e)):
            out.append(a)
            wide = 0
        wide += n
    return out

"""Web names: a cell's `.label` aliases, one per lifetime web.

A variable record (`v:` or `d:`) may carry `web`, a list of `{"web", "sites", "routines",
"label"}` naming the uses of the cell that never share a value. Every instruction of a web's
`sites` (the instruction-level web; an older record without sites: every instruction in the
blocks of its routines whose operand is the cell) is rendered with that web's name; an
instruction claimed by two webs keeps the cell's own label. Each name is defined in
`src/variables.asm` as a `.label` of the cell's address (zero page or outside the program) or of
the cell's label (inside it, so the alias moves with the cell). KickAssembler 5.25 takes two
labels on one address and an alias of a later label; the operand's addressing mode is the cell
label's, so bytes never change. A name that collides with another label is not used.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.state.banking import layer
from rc64.analyze.state.windows import maybe_values, port_values
from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts

OPERAND_MODES = {"zp", "zpx", "zpy", "abs", "abx", "aby", "ind", "izx", "izy"}


@dataclass
class Aliases:
    at: dict[int, dict[int, str]] = field(default_factory=dict)  # ins -> cell -> name
    defs: dict[str, int] = field(default_factory=dict)  # name -> cell
    skipped: list[str] = field(default_factory=list)  # names not used, with why

    def name(self, ins: int, cell: int) -> str | None:
        return self.at.get(ins, {}).get(cell)


def whole(facts: Facts, cell: int, w: dict[str, Any]) -> bool:
    """The web has every instruction that names the cell: its name is a second one for the same
    thing, and the cell's own label is the one written."""
    at = {a for a, d in facts.ins().items()
          if d.get("op") == cell and d.get("mode") in OPERAND_MODES}  # fmt: skip
    return bool(w.get("sites")) and at <= {parse_hex(a) for a in w["sites"]}


def read(facts: Facts, labels: dict[int, str]) -> Aliases:
    out = Aliases()
    webs = []
    for key, rec in sorted(facts.semantics.items()):
        if key[:2] not in ("v:", "d:") or not isinstance(rec, dict):
            continue
        ws = rec.get("web")
        if not isinstance(ws, list) or not ws:
            continue
        try:
            webs.append((parse_hex(key[2:]), ws))
        except ValueError:
            continue
    _machine(facts, out)
    if not webs:
        return out
    routines = {r.id: r.data for r in facts.of("routine")}
    blocks = {b.data["start"]: b.data["ins"] for b in facts.of("block")}
    ins = facts.ins()
    taken = {n.lower() for n in labels.values()}
    for cell, ws in webs:
        if cell not in labels:
            out.skipped.append(f"{hx(cell)}: no label to alias")
            continue
        claims: dict[int, list[str]] = {}
        for w in ws:
            name = str(w.get("label") or "")
            if not name or name == labels[cell] or whole(facts, cell, w):
                continue
            if name.lower() in taken:
                out.skipped.append(f"{name}: the name is taken")
                continue
            sites = {parse_hex(a) for a in w.get("sites", [])}
            sites = {a for a in sites if (ins.get(a) or {}).get("mode") in OPERAND_MODES}
            for rid in [] if w.get("sites") else w.get("routines", []):
                r = routines.get(rid) or {}
                for b in r.get("blocks", []):
                    for a in blocks.get(b, []):
                        d = ins.get(parse_hex(a)) or {}
                        if d.get("mode") in OPERAND_MODES and d.get("op") == cell:
                            sites.add(parse_hex(a))
            if not sites:
                out.skipped.append(f"{name}: no instruction of its web names {hx(cell)}")
                continue
            taken.add(name.lower())
            out.defs[name] = cell
            for a in sites:
                claims.setdefault(a, []).append(name)
        for a, names in claims.items():
            if len(names) == 1:
                out.at.setdefault(a, {})[cell] = names[0]
    return out


CHARACTER_ROM, ZERO_PAGE = "CHARGEN", "ZERO_PAGE"
INDEXED = ("abs", "abx", "aby", "zpx", "zpy", "izx")


def _machine(facts: Facts, out: Aliases) -> None:
    """Uses of an address that has a chip's name, where that name would say the wrong thing:
    - reads of the character ROM, which lies at the addresses of the chips;
    - the zero page addressed by an index alone (`adc $00,x`), where the CPU port lies first."""

    def use(d: dict[str, Any], start: int, name: str) -> None:
        at = parse_hex(d["base"])
        out.defs[name] = start
        said = name + (f"+{at - start}" if at > start else "")
        out.at.setdefault(parse_hex(d["site"]), {})[at] = said

    for x in facts.of("xref"):
        d = x.data
        if not d.get("base") or d["mode"] not in INDEXED:
            continue
        at = parse_hex(d["base"])
        if at < 2 and d["mode"] != "abs":
            use(d, 0, ZERO_PAGE)
        if d.get("io") != "no" or d["kind"] != "read" or not 0xD000 <= at < 0xE000:
            continue
        port = str(d.get("port") or "?")  # (no chip: of the bankings a printed value leaves open)
        seen = {layer(p, at) for p in port_values(port) or maybe_values(port)} - {"io"}
        if seen == {"charrom"}:
            use(d, 0xD000, CHARACTER_ROM)


def said(r: Any, ins: int, text: str) -> str:
    """The comment of an instruction whose operand has another name here than its address has."""
    for cell, name in r.aliases.at.get(ins, {}).items() if text else ():
        if name.startswith((CHARACTER_ROM, ZERO_PAGE)) and cell in r.labels:
            text = re.sub(rf"\b{re.escape(r.labels[cell])}\b", name, text)
    return text


def definitions(
    al: Aliases, labels: dict[int, str], internal: set[int], qualify: Any = None
) -> list[str]:
    """The `.label` lines of every used alias (src/variables.asm); `qualify` writes the label of
    a cell inside the program as a global file names it (`<module>.<cell>`)."""
    used = {n.split("+")[0] for per in al.at.values() for n in per.values()}
    out = []
    for name, cell in sorted(al.defs.items(), key=lambda kv: (kv[1], kv[0])):
        if name not in used:
            continue
        inside = cell in internal and cell > 0xFF
        if inside:
            value = qualify(cell) if qualify is not None else labels[cell]
        else:
            value = hx(cell) if cell > 0xFF else f"${cell:02X}"
        out.append(f".label {name} = {value}")
    return out


def header_lines(headers: dict[int, str], a: int) -> list[str]:
    """A variable's header above its `.label`, wrapped at the line width."""
    from rc64.render import prose  # noqa: PLC0415

    text = headers.get(a)
    return prose.wrap(text) if text else []


def describe(al: Any) -> list[str]:
    return [f"// (web name not used: {s})" for s in al.skipped]

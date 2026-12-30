"""Colors by name: `lda #WHITE` where the value goes to a color register, the color RAM or a cell
whose value is only ever copied to one, and `.byte BLACK, WHITE` in the tables such values are read
from. The names are KickAssembler's own; nothing has to be defined.

In the color RAM a value from 8 up means "multicolor" and the color less 8 when the characters are
multicolor: it stays a number in a program that has such a screen.

A load is written so only when every store of the value up to the register's next change, on every
path, is of a color: the same zero that clears a counter too is a number.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from rc64.analyze.util import parse_hex
from rc64.cpu.decode import branch_target
from rc64.facts import Facts
from rc64.render import bases

NAMES = ("BLACK", "WHITE", "RED", "CYAN", "PURPLE", "GREEN", "BLUE", "YELLOW", "ORANGE", "BROWN",
         "LIGHT_RED", "DARK_GRAY", "GRAY", "LIGHT_GREEN", "LIGHT_BLUE", "LIGHT_GRAY")  # fmt: skip
REGISTERS = range(0xD020, 0xD02F)
RAM = range(0xD800, 0xDC00)
MULTI = 8
STORES = {"sta": "a", "stx": "x", "sty": "y"}
LOADS = {"lda": "a", "ldx": "x", "ldy": "y"}
# what changes a register, or reads it for something else than a store
CHANGES = {
    "a": {"adc", "sbc", "and", "ora", "eor", "asl", "lsr", "rol", "ror", "txa", "tya", "pla", "lda",
          "tax", "tay", "pha", "cmp"},
    "x": {"inx", "dex", "ldx", "tax", "tsx", "txa", "txs", "cpx"},
    "y": {"iny", "dey", "ldy", "tay", "tya", "cpy"},
}  # fmt: skip
OVER = {"lda", "ldx", "ldy", "txa", "tya", "pla", "tax", "tay", "tsx"}  # (a new value: the end)
ENDS = {"jmp", "rts", "rti", "jsr", "brk"}
TABLED = ("abx", "aby")


def apply(out: Any, facts: Facts) -> None:
    """Put the names into `out` (`constants.Constants`)."""
    code = facts.ins()
    multi = any(v.data.get("mcm") and not v.data.get("bitmap_mode")
                for v in facts.of("vic_layout_fact"))  # fmt: skip
    places = _places(facts, code)
    if multi:
        out.unsure = {a for a in places if int(code[a]["op"]) in RAM}
    order = sorted(code)
    after = dict(zip(order, order[1:], strict=False))
    tables: dict[int, bool] = {}
    held = {**bases.before(facts), **bases.operands(facts)}
    for a in order:
        ins = code[a]
        reg = LOADS.get(ins["mn"])
        if reg is None:
            continue
        good = _only_colours(code, after, a, reg, places)
        if ins["mode"] == "imm":
            v = int(ins["op"])
            if good and v < len(NAMES) and not (multi and v >= MULTI and _to_ram(code, good)):
                out.at[a] = NAMES[v]
                out.coloured |= set(good)
        elif ins["mode"] in TABLED and ins.get("op") is not None:
            t = held[a][0] if a in held else int(ins["op"])
            tables[t] = tables.get(t, True) and bool(good) and not (multi and _to_ram(code, good))
    for s, e in _tables(facts, {t for t, good in tables.items() if good}):
        vals = [facts.image.read(b) for b in range(s, e)]
        if all(v < len(NAMES) for v in vals):
            out.data |= {b: NAMES[v] for b, v in zip(range(s, e), vals, strict=True)}
            out.listed |= set(range(s, e))
    used = {*out.at.values(), *out.data.values()}
    out.values |= {n: i for i, n in enumerate(NAMES) if n in used}


def _places(facts: Facts, code: dict[int, Any]) -> set[int]:
    """The stores of a color."""
    cells: set[int] = set()
    for p in facts.of("cell_profile"):
        to = [parse_hex(x) for x in p.data.get("copied_to") or {}]
        if to and all(x in REGISTERS or x in RAM for x in to) and not p.data.get("compares") \
                and not p.data.get("steps") and not p.data.get("tests"):  # fmt: skip
            cells.add(parse_hex(p.data["cell"]))
    hidden = {parse_hex(x.data["site"]) for x in facts.of("xref") if x.data.get("io") == "no"}
    out: set[int] = set()
    for a, i in code.items():
        if i["mn"] not in STORES or i["mode"] not in ("zp", "abs", "abx", "aby"):
            continue
        cell = int(i["op"])
        if cell in cells or (cell in REGISTERS or cell in RAM) and a not in hidden:
            out.add(a)
    return out


def _only_colours(
    code: dict[int, Any], after: dict[int, int], a: int, reg: str, places: set[int]
) -> list[int]:
    """The stores of what `a` loads on every path from it, when each is of a color."""
    found: list[int] = []
    seen: set[int] = set()
    todo = _next(code, after, a)
    while todo:
        at = todo.pop()
        if at in seen or at not in code:
            continue
        seen.add(at)
        mn = code[at]["mn"]
        if STORES.get(mn) == reg:
            if at not in places:
                return []
            found.append(at)
        elif mn in CHANGES[reg]:
            if mn not in OVER or _reads(mn, reg):
                return []
            continue
        todo += _next(code, after, at)
    return sorted(found)


def _next(code: dict[int, Any], after: dict[int, int], a: int) -> list[int]:
    """Where the program goes on, a call and a return left out: what they do with the register
    is not asked."""
    ins = code[a]
    if ins["mn"] in ENDS:
        return [int(ins["op"])] if ins["mn"] == "jmp" and ins["mode"] == "abs" else []
    to = [branch_target(a, int(ins["op"]))] if ins["mode"] == "rel" else []
    b = after.get(a)
    return [*to, b] if b == a + int(ins["len"]) else to


def _to_ram(code: dict[int, Any], stores: list[int]) -> bool:
    return any(int(code[a]["op"]) in RAM for a in stores)


def _reads(mn: str, reg: str) -> bool:
    return (mn[0] == "t" and mn[1] == reg) or mn == f"ph{reg}"


def _tables(facts: Facts, starts: set[int]) -> Iterator[tuple[int, int]]:
    for o in facts.of("object"):
        s = parse_hex(o.data["start"])
        if s in starts and o.data["class"] != "code":
            yield s, parse_hex(o.data["end"]) or 0x10000

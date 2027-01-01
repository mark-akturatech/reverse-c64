"""Indexed operands whose base is not where their table starts, named from the table
(run-hardening 5a.3): `lda $097D,y` with Y counting from 1 reads the table at `$097E`, so it is
`data__flags-1,y`; `sta $3F,x` fills a table at `$3E` from its second entry, so it is
`data__x_pos+1,x`. An index whose values start at $80 (a note with its top bit set) puts the base
$80 below the table, in whatever code happens to be there: `data__notes - $80,y`. The base itself
is nobody's: no name of its own is made up for it."""

from __future__ import annotations

import bisect
from collections import Counter

from rc64.analyze.util import parse_hex
from rc64.cpu.decode import Instruction, decode
from rc64.facts import Facts
from rc64.semantics import tables

HIGH_BIT = 0x80
NEAR = 8  # so far before its table a base in code may lie
INDEXED = ("abx", "aby", "zpx", "zpy")
# The instructions that give X or Y another value (a call may give both one).
SETS_INDEX = {"ldx": "x", "tax": "x", "tsx": "x", "inx": "x", "dex": "x", "ldy": "y", "tay": "y",
              "iny": "y", "dey": "y", "lax": "x", "las": "x", "sbx": "x", "axs": "x",
              "jsr": "xy"}  # fmt: skip
Named = tuple[int, str, int]  # the table's address, its name, the operand less that address


def operands(facts: Facts) -> dict[int, Named]:
    """Instruction -> the table its operand is written from."""
    got = facts.memo.get("base_operands")
    if got is None:
        got = facts.memo["base_operands"] = _operands(facts)
    out: dict[int, Named] = got
    return out


def routines_of(facts: Facts) -> dict[int, set[str]]:
    """Instruction -> the routines it is part of."""
    blocks = {b.data["start"]: b.data["ins"] for b in facts.of("block")}
    out: dict[int, set[str]] = {}
    for r in facts.of("routine"):
        for b in r.data["blocks"]:
            for a in blocks.get(b, []):
                out.setdefault(parse_hex(a), set()).add(r.id)
    return out


def _operands(facts: Facts) -> dict[int, Named]:
    names = facts.labels()
    auto = {parse_hex(r.data["addr"]) for r in facts.of("label") if r.data.get("tier") == "auto"}
    kind = {parse_hex(o.data["start"]): o.data["class"] for o in facts.of("object")}
    cells = {parse_hex(p.data["cell"]) for p in facts.of("cell_profile")}
    by: dict[int, list[int]] = {}
    used: Counter[int] = Counter()
    users = routines_of(facts)
    by_index: dict[int, set[tuple[str, str]]] = {}  # base -> (routine, index register)
    other: set[int] = set()  # bases an operand also names with no index
    for x in facts.of("xref"):
        d = x.data
        if d["mode"] in ("imm", "rel") or not d.get("base") or d.get("io") == "yes":
            continue
        base = parse_hex(d["base"])
        if d["mode"] in INDEXED:
            by.setdefault(base, []).append(parse_hex(d["site"]))
            used[base] += 1
            by_index.setdefault(base, set()).update(
                (r, str(d.get("index"))) for r in users.get(parse_hex(d["site"]), ()))  # fmt: skip
        else:
            other.add(base)
    held = tables.inside(facts)
    tabled = {parse_hex(o.data["start"]) for o in facts.of("object") if o.data.get("joined")}
    ends = {parse_hex(o.data["end"]) - 1 for o in facts.of("object") if o.data.get("joined")}
    ends &= held.keys()
    out: dict[int, Named] = {}
    for base, sites in by.items():
        # (bytes nobody explains stay no table's start when an answer names them)
        # (the last byte of a joined table, read with the index of the table behind it)
        behind = base in ends and base + 1 in tabled
        loose = base in auto or kind.get(base) == "unknown" or behind
        if not loose or base in other or base in cells:
            continue
        table = base + 1 if behind else None
        if table is None and kind.get(base) == "unknown" and kind.get(base + 1) == "data":
            # (both with one index in one routine: the two bytes of an entry, not a base too low)
            if not by_index[base] & by_index.get(base + 1, set()):
                table = base + 1
        elif base < 0x100 and base not in kind:
            # (zero page has no objects: the neighbour that has a name, or that more of the code
            # indexes, is the table)
            near = [a for a in (base - 1, base + 1)
                    if used[a] > used[base] or (used[a] and a not in auto)]  # fmt: skip
            table = max(near, key=lambda a: used[a]) if near else None
        if table is not None and table in names:
            out.update({s: (table, names[table], base - table) for s in sites})
    return out


def high_bit(facts: Facts) -> dict[int, Named]:
    """The operands `$80` below a table some other operand indexes, where the base itself lies
    inside code: for `render()` only (a question to a model keeps the operand it had)."""
    names = facts.labels()
    code = sorted((parse_hex(o.data["start"]), parse_hex(o.data["end"]))
                  for o in facts.of("object") if o.data["class"] == "code")  # fmt: skip
    data = {parse_hex(o.data["start"]) for o in facts.of("object") if o.data["class"] == "data"}
    sites: dict[int, list[int]] = {}
    other: set[int] = set()
    for x in facts.of("xref"):
        if x.data["mode"] in INDEXED:
            sites.setdefault(parse_hex(x.data["base"]), []).append(parse_hex(x.data["site"]))
        elif x.data["mode"] not in ("imm", "rel") and x.data.get("base"):
            other.add(parse_hex(x.data["base"]))
    out: dict[int, Named] = {}
    for base, at in sites.items():
        table = base + HIGH_BIT
        if table not in sites or table not in names or table not in data or base in other:
            continue
        i = bisect.bisect_right(code, (base, 0x10000)) - 1
        if i >= 0 and code[i][0] < base < code[i][1]:
            out.update({s: (table, names[table], -HIGH_BIT) for s in at})
    tables = {b + HIGH_BIT for b in sites} & sites.keys() & names.keys() & data
    return {**_partners(facts, out, tables), **out} if out else out


def before(facts: Facts) -> dict[int, Named]:
    """The loads whose base lies in code a few bytes before a table: their index starts at 1 (or
    at the first entry in use), so the operand is `table-1,x`. Nothing else may name the base as
    data, and what the load reaches first is the table's. For `render()` only, as `high_bit`."""
    names = facts.labels()
    code = sorted((parse_hex(o.data["start"]), parse_hex(o.data["end"]))
                  for o in facts.of("object") if o.data["class"] == "code")  # fmt: skip
    data = sorted(parse_hex(o.data["start"]) for o in facts.of("object")
                  if o.data["class"] != "code")  # fmt: skip
    # (a named cell may have no object: memory the program fills, in a version cut to size)
    spans = [(parse_hex(o.data["start"]), parse_hex(o.data["end"]) or 0x10000)
             for o in facts.of("object")]  # fmt: skip
    held = {a for s, e in spans for a in range(s, e)}
    auto = {parse_hex(r.data["addr"]) for r in facts.of("label") if r.data.get("tier") == "auto"}
    starts = sorted({*data, *(names.keys() - held - auto)})
    out: dict[int, Named] = {}
    plain: set[int] = set()
    for x in facts.of("xref"):
        d = x.data
        if not d.get("base") or d["mn"] in ("jsr", "jmp") or d["mode"] in ("imm", "rel"):
            continue
        if d["kind"] == "write" or d["mode"] not in INDEXED:
            plain.add(parse_hex(d["base"]))
    for x in facts.of("xref"):
        d = x.data
        if d["mode"] not in ("abx", "aby") or not d.get("base"):
            continue
        base = parse_hex(d["base"])
        first = min((parse_hex(lo) for lo, _hi in d.get("ranges") or []), default=base)
        k = bisect.bisect_right(starts, first) - 1
        if d.get("bounded") and first > base and k >= 0 and base < starts[k] <= base + NEAR \
                and starts[k] in names:  # fmt: skip
            # (the index is known never to reach the thing the base lies in)
            out[parse_hex(d["site"])] = (starts[k], names[starts[k]], base - starts[k])
            continue
        if d["kind"] != "read":
            continue
        i = bisect.bisect_right(code, (base, 0x10000)) - 1
        j = bisect.bisect_right(data, base)
        if i < 0 or not code[i][0] <= base < code[i][1] or j == len(data) or base in plain:
            continue
        table = data[j]
        if table - base <= NEAR and table in names:
            out[parse_hex(d["site"])] = (table, names[table], base - table)
    return out


def _partners(facts: Facts, found: dict[int, Named], tables: set[int]) -> dict[int, Named]:
    """The operands beside one in `found` that the same index value reaches: one top bit is taken
    off for all of them, also where a partner's base happens to lie in data (the high bytes of a
    note table, read right after the low ones)."""
    out: dict[int, Named] = {}
    for b in facts.of("block"):
        at = [parse_hex(a) for a in b.data["ins"]]
        if not any(a in found for a in at):
            continue
        run: list[Instruction] = []  # since the index register was last written
        for ins in [*(i for a in at if (i := decode(facts.image.read, a))), None]:
            sets = ins and SETS_INDEX.get(ins.mnemonic.lower())
            if ins is not None and ins.mode in INDEXED and ins.mnemonic.lower() not in SETS_INDEX:
                run.append(ins)
            for reg in ("x", "y") if ins is None else (sets or ""):
                same = [i for i in run if i.mode.endswith(reg)]
                if any(i.addr in found for i in same):
                    for i in same:
                        table = (i.operand or 0) + HIGH_BIT
                        if table in tables:
                            out[i.addr] = (table, facts.labels()[table], -HIGH_BIT)
                run = [i for i in run if i not in same]
    return out


def said(facts: Facts) -> dict[str, str]:
    """The made-up name of such a base -> how the source writes it now (for stored prose)."""
    names = facts.labels()
    return {names[at + off]: f"{name}{off:+d}" for at, name, off in operands(facts).values()
            if at + off in names}  # fmt: skip

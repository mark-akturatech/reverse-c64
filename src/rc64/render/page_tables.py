"""Tables whose entries are addresses in short: the high byte of a pointer, or the bits that tell
the VIC where a character set lies. They are written from the name of the place
(`>(river_graphics+$0800)`, `charset_bits(river_graphics)`), so a reader sees where each entry leads
and the entries follow when the place moves.

What a table is follows from the code that reads it: an entry stored as the high half of a pointer
is a page, an entry stored in `$D018` holds the bits of a character set. Each entry must be the
start of something named or lie behind it, and the text is checked against the byte.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from rc64.analyze.util import parse_hex
from rc64.cpu.decode import decode
from rc64.kickexpr import Function
from rc64.render import bases
from rc64.semantics import areas

VMCSB = 0xD018
BANK, SET = 0x4000, 0x800
PAGE, CHARSET = "page", "charset"
CARTRIDGE, MARK = 0x8000, bytes((0xC3, 0xC2, 0xCD, 0x38, 0x30))
POINTERS = re.compile(r"(?:^|_)(?:ptr|addr|address)s?_(?:.*_)?list$")
MASKS = ("ora", "and")  # what may stand between the load and `$D018`
CALL = "charset_bits"
FUNCTION = Function(CALL, ("address",), "(address & $3fff) / $400")
WIDTH = 96  # of a statement


@dataclass(frozen=True)
class Table:
    start: int
    end: int
    form: str
    base: int  # the named place the entries are counted from
    to: tuple[int, ...]  # where each entry leads


def read(r: Any) -> dict[int, Table]:
    """The start of a table -> what its entries lead to."""
    out: dict[int, Table] = {}
    banks = {parse_hex(b.data["bank"]) for b in r.f.of("vic_layout_fact") if b.data.get("bank")}
    known = _places(r)
    for at, form in _read_as(r.f).items():
        o = r.obj_at(at)
        if o is None or o.data["class"] == "code" or parse_hex(o.data["start"]) != at:
            continue
        end = parse_hex(o.data["end"]) or 0x10000
        vals = [r.img.read(a) for a in range(at, end)]
        if len(vals) < 2 or len(set(vals)) < 2:
            continue
        if form == PAGE:
            tries = [[v << 8 for v in vals]]
        elif any(v & 0xF1 for v in vals):
            continue
        else:
            tries = [[b + v // 2 * SET for v in vals] for b in sorted(banks)]
        got = [t for t in tries if min(t) in known]
        if len(got) == 1:
            out[at] = Table(at, end, form, min(got[0]), tuple(got[0]))
    return out


def unnamed(r: Any) -> list[int]:
    """The tables that hold high bytes of addresses the source cannot name: for the scanner."""
    from rc64.render import addresses  # noqa: PLC0415 (it writes its rows with this module)

    known, numbers = read(r), _as_numbers(r.f)
    out = []
    for at, form in _read_as(r.f).items():
        o = r.obj_at(at)
        if at in known or at in numbers:
            continue
        if form == PAGE and o is not None and o.data["class"] == "data" \
                and not addresses.within(r.f, at, at + 1) and at not in r.halves:  # fmt: skip
            out.append(at)
    return sorted(out)


def _words(r: Any, s: int, e: int) -> Iterator[tuple[int, int, str]]:
    """A cartridge's header, and a table named as one of addresses whose every pair of bytes is the
    address of something the program holds and names."""
    head = s == CARTRIDGE and bytes(r.img.read(a) for a in range(s + 4, s + 9)) == MARK
    end = s + 4 if head else e
    name = str(r.named.get(s) or "")
    if not head and (not POINTERS.search(name) or (e - s) % 2 or e - s < 4):
        return
    texts = []
    for a in range(s, end, 2):
        to = r.img.read(a) | r.img.read(a + 1) << 8
        text, known = r.ref(to)
        if not known and (at := areas.place(r.f, to)) is not None and at[0] in r.labels:
            text, known = f"{r.labels[at[0]]}+{at[1]}", True
            r.used_external.add(at[0])
        if not known or r.tiers.get(to) in ("auto", "derived"):
            return
        texts.append(text)
    for i, text in enumerate(texts):
        yield s + 2 * i, s + 2 * i + 2, f".word {text}"
    if end < e:
        yield end, e, ".byte " + ",".join(f"${r.img.read(a):02X}" for a in range(end, e))


def _places(r: Any) -> set[int]:
    """The starts of what has a name that is no tool's: data of the program, areas outside it."""
    own = {a.start for a in areas.read(r.f)} | {
        parse_hex(o.data["start"]) for o in r.objects if o.data["class"] == "data"
    }
    return {a for a in own if a in r.labels and r.tiers.get(a) not in ("auto", "derived")}


def _read_as(facts: Any) -> dict[int, str]:
    """The table an indexed load reads -> what the code does with the entry."""
    highs = {parse_hex(p.data["hi"]) for p in facts.of("pointer")}
    held = {**bases.before(facts), **bases.operands(facts)}
    out: dict[int, set[str]] = {}
    for x in facts.of("xref"):
        d = x.data
        if d["mode"] not in ("abx", "aby") or d["mn"] not in ("lda", "ora") or not d.get("base"):
            continue
        site = parse_hex(d["site"])
        at = held[site][0] if site in held else parse_hex(d["base"])
        out.setdefault(at, set()).add(_goes(facts, site, highs) or "")
    return {a: next(iter(k)) for a, k in out.items() if len(k) == 1 and "" not in k}


def _as_numbers(facts: Any) -> set[int]:
    """The tables whose entries a routine puts in a pointer's cell only to keep them there: it
    reads the cell back as a number and points nowhere with it."""
    uses = {parse_hex(p.data["hi"]): {parse_hex(a) for a in p.data.get("uses") or []}
            for p in facts.of("pointer")}  # fmt: skip
    of: dict[str, set[int]] = {}
    at = bases.routines_of(facts)
    for a, rs in at.items():
        for rid in rs:
            of.setdefault(rid, set()).add(a)
    back: dict[int, set[int]] = {}
    loads = []
    for x in facts.of("xref"):
        d = x.data
        if not d.get("base"):
            continue
        site, base = parse_hex(d["site"]), parse_hex(d["base"])
        if d["mode"] in ("abx", "aby") and d["mn"] == "lda":
            loads.append((site, base))
        elif d["mode"] in ("zp", "abs") and d["kind"] == "read" and base in uses:
            back.setdefault(base, set()).add(site)
    kept: dict[int, set[bool]] = {}
    for site, base in loads:
        ins = decode(facts.image.read, site)
        ins = decode(facts.image.read, ins.addr + ins.length)
        cell = ins.operand if ins.mnemonic == "sta" and ins.operand in uses else None
        if cell is not None:
            here, read_back = [of[rid] for rid in at.get(site, ())], back.get(cell, set())
            only = all(read_back & code and not uses[cell] & code for code in here)
            kept.setdefault(base, set()).add(bool(here) and only)
    return {base for base, k in kept.items() if k == {True}}


def _goes(facts: Any, site: int, highs: set[int]) -> str | None:
    ins = decode(facts.image.read, site)
    whole = ins.mnemonic == "lda"
    while True:
        ins = decode(facts.image.read, ins.addr + ins.length)
        if ins.mnemonic == "sta":
            if ins.operand == VMCSB:
                return CHARSET
            return PAGE if whole and ins.mode in ("zp", "abs") and ins.operand in highs else None
        if ins.mnemonic not in MASKS:
            return None
        whole = False


def rows(r: Any, s: int, e: int) -> Iterator[tuple[int, int, str]]:
    """(start, end, statement) over a table of `read`, nothing for any other bytes."""
    if "page_tables" not in vars(r):
        r.page_tables = read(r)
    t: Table | None = r.page_tables.get(s)
    if t is None or t.end != e:
        yield from _words(r, s, e)
        return
    name, _known = r.ref(t.base)
    items = []
    for to in t.to:
        off = to - t.base
        text = f"{name}+${off:04X}" if off else name
        if t.form == CHARSET:
            items.append(f"{CALL}({text})")
        else:
            items.append(f">({text})" if off else f">{text}")
    if t.form == CHARSET:
        r.functions[CALL] = FUNCTION
    row, at = "", s
    for i, item in enumerate(items):
        if row and len(row) + len(item) + 2 > WIDTH:
            yield at, s + i, f".byte {row}"
            row, at = "", s + i
        row += f", {item}" if row else item
    yield at, e, f".byte {row}"

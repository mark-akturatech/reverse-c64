"""The naming validator (PLAN 2.8a): it rejects with a reason and never rewrites.

Rules: the identifier pattern; no collision with a 6502 mnemonic, register or KickAssembler
keyword; no address suffix other than the object's own address; unique ignoring case over every
human label and KB symbol; and a prefix or suffix the facts support.

A cell with a `cell_profile` takes its prefixes from the profile's shapes:
`cnt__` counter, `flag__` flag (or a tested cell with exactly two stored constants), `ptr__`
pointer (or a `pointer` partner), `idx__` index, `state__` enum (or a state-machine cell),
`param__` param. A cell with no profile keeps the xref rules: `cnt__` needs increment or
decrement writes, `ptr__` an indirect pair, `flag__` a test. `_fn` needs a jump through the cell.
"""

from __future__ import annotations

import re
from typing import Any

from rc64.analyze.util import parse_hex
from rc64.cpu import opcodes
from rc64.facts import Facts
from rc64.store.workspace import semantics_records

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
# an address suffix: four hex digits with at least one decimal digit (`_c0de` is an address,
# `_face` and `_dead` are words: the old sanitiser deleted real words made of the letters a-f)
ADDR_SUFFIX = re.compile(r"_([0-9a-fA-F]{4})$")
KEYWORDS = {
    "a", "x", "y",
    "byte", "word", "dword", "text", "fill", "fillword", "align", "pc", "label", "var", "const",
    "eval", "print", "printnow", "if", "else", "for", "while", "return", "function", "macro",
    "pseudocommand", "import", "importonce", "define", "undef", "enum", "struct", "namespace",
    "filenamespace", "segment", "segmentdef", "file", "disk", "plugin", "assert", "asserterror",
    "error", "errorif", "pseudopc", "zp", "encoding", "cpu", "break", "watch", "memblock",
    "modify", "lohifill", "true", "false", "null", "this",
}  # fmt: skip
MNEMONICS = {opcodes.info(i).mnemonic.lower() for i in range(256)}


class Refused(ValueError):
    """A write the validators refuse; `code` is the reason code."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


def target_addr(facts: Facts, key: str) -> int | None:
    """The address a semantics key names (an object's start, a routine's entry, a cell)."""
    by = facts.by_id()
    r = by.get(key)
    if r is not None and r.type == "object":
        return parse_hex(r.data["start"])
    if r is not None and r.type == "routine":
        return parse_hex(r.data["entry"])
    if key.startswith(("v:", "l:")):
        return parse_hex(key[2:])
    return None


def _xrefs(facts: Facts, cell: int) -> list[dict[str, Any]]:
    out = []
    for x in facts.of("xref"):
        if x.data["mode"] in ("imm", "rel"):
            continue
        if any(parse_hex(lo) <= cell < parse_hex(hi) for lo, hi in x.data["ranges"]):
            out.append(x.data)
    return out


def _counts(facts: Facts, cell: int) -> bool:
    """An INC/DEC of the cell, or a store that follows INX/DEX/INY/DEY or ADC/SBC #1."""
    ins = facts.ins()
    order = sorted(ins)
    pos = {a: i for i, a in enumerate(order)}
    for x in _xrefs(facts, cell):
        if x["mn"] in ("inc", "dec"):
            return True
        if x["kind"] == "read":
            continue
        i = pos.get(parse_hex(x["site"]))
        if i is None:
            continue
        for a in order[max(0, i - 3) : i]:
            d = ins[a]
            if d["mn"] in ("inx", "dex", "iny", "dey"):
                return True
            if d["mn"] in ("adc", "sbc") and d["mode"] == "imm" and d.get("op") == 1:
                return True
    return False


def _tested(facts: Facts, cell: int) -> bool:
    """A BIT or compare on the cell, or a load of it that the next instruction tests."""
    ins = facts.ins()
    order = sorted(ins)
    pos = {a: i for i, a in enumerate(order)}
    for x in _xrefs(facts, cell):
        if x["mn"] in ("bit", "cmp", "cpx", "cpy"):
            return True
        i = pos.get(parse_hex(x["site"]))
        if x["mn"] in ("lda", "ldx", "ldy", "inc", "dec") and i is not None and i + 1 < len(order):
            nxt = ins[order[i + 1]]
            if nxt["mode"] == "rel" or nxt["mn"] in ("cmp", "cpx", "cpy", "and"):
                return True
    return False


def _pointer(facts: Facts, cell: int) -> bool:
    return any(
        parse_hex(p.data["lo"]) == cell and {"indirect_y", "indirect_x"} & set(p.data["kinds"])
        for p in facts.of("pointer")
    )


def _jumped(facts: Facts, cell: int) -> bool:
    return any(
        x.data["mn"] == "jmp" and x.data["mode"] == "ind" and parse_hex(x.data["base"]) == cell
        for x in facts.of("xref")
    )


PREFIX_RULES = (
    ("cnt__", "prefix", _counts),
    ("ptr__", "prefix", _pointer),
    ("flag__", "prefix", _tested),
    ("_fn", "suffix", _jumped),
)


def _machine_cells(facts: Facts) -> set[int]:
    out = set()
    for m in facts.of("state_machine"):
        d = m.data
        for v in (d.get("cell"), (d.get("index") or {}).get("variable"), d.get("variable")):
            if isinstance(v, str):
                out.add(parse_hex(v))
    return out


def _flag_two(d: dict[str, Any], facts: Facts, cell: int) -> bool:
    return bool(d.get("tests")) and len(d.get("stores", {})) == 2


def _ptr_partner(d: dict[str, Any], facts: Facts, cell: int) -> bool:
    return (d.get("partner") or {}).get("basis") == "pointer"


def _machine(d: dict[str, Any], facts: Facts, cell: int) -> bool:
    return cell in _machine_cells(facts)


# prefix -> (the shape it needs, the other evidence that also backs it and its name)
PROFILE_RULES: dict[str, tuple[str, Any, str]] = {
    "cnt__": ("counter", None, ""),
    "flag__": ("flag", _flag_two, "no test with two stored constants"),
    "ptr__": ("pointer", _ptr_partner, "no pointer partner"),
    "idx__": ("index", None, ""),
    "state__": ("enum", _machine, "is not a state-machine cell"),
    "param__": ("param", None, ""),
}


def patched_operand(facts: Facts, addr: int) -> bool:
    """`addr` is the first operand byte of an instruction the program patches there."""
    for p in facts.of("patched_ins"):
        if p.data.get("role") != "opcode" and parse_hex(p.data["ins"]) + 1 == addr:
            return True
    return False


def inside_instruction(facts: Facts, addr: int) -> int | None:
    """The start of the rendered instruction whose operand holds `addr` (not its first byte's
    instruction start), or None. The source cannot put a variable label there: such a cell is
    named by the instruction's `smc__` argument label (`l:` on the first operand byte; the second
    is `name+1`)."""
    ins = facts.ins()
    code = [(parse_hex(o.data["start"]), parse_hex(o.data["end"]))
            for o in facts.of("object") if o.data["class"] == "code"]  # fmt: skip
    for start in (addr - 1, addr - 2):
        d = ins.get(start)
        if d is not None and start + int(d["len"]) > addr and any(s <= start < e for s, e in code):
            return start
    return None


# a profile shape -> the prefix that names it more closely than `data__`
SHAPE_PREFIX = {
    "counter": "cnt__", "flag": "flag__", "pointer": "ptr__", "index": "idx__",
    "enum": "state__", "param": "param__",
}  # fmt: skip


def prefix_refusal(name: str, addr: int, facts: Facts) -> str | None:
    """Why the facts at `addr` do not back the prefix or suffix of `name`, or None. The two
    halves of a 16-bit pair (`cell_profile.partner`) are one value with one prefix: a role
    prefix stands when either half's evidence backs it. `data__` (only where nothing closer fits)
    is refused when both halves have one closer prefix, or either is a pointer's: a high byte that
    is only ever 0 or 1 looks like a flag and is the ninth bit of a number."""
    why = _refusal(name, addr, facts)
    prof = next((p for p in facts.of("cell_profile") if parse_hex(p.data["cell"]) == addr), None)
    other = ((prof.data if prof is not None else {}).get("partner") or {}).get("cell")
    if other is None:
        return why
    theirs = _refusal(name, parse_hex(other), facts)
    if name.lower().startswith("data__"):
        pointer = next((w for w in (why, theirs) if w is not None and "ptr__" in w), None)
        return pointer or (why if theirs is not None else None)
    return why if why is not None and theirs is not None else None


def _refusal(name: str, addr: int, facts: Facts) -> str | None:
    low = name.lower()
    if low.startswith("smc__") and not patched_operand(facts, addr):
        return f"smc__: ${addr:04X} is not the operand of an instruction the program patches"
    prof = next((p for p in facts.of("cell_profile") if parse_hex(p.data["cell"]) == addr), None)
    for affix, where, backed in PREFIX_RULES:
        has = low.startswith(affix) if where == "prefix" else low.endswith(affix)
        if has and (prof is None or affix not in PROFILE_RULES) and not backed(facts, addr):
            return f"{affix}: the facts at ${addr:04X} do not back it"
    if prof is None:
        return None
    d = prof.data
    shapes = [x for x in d.get("shapes", {}) if x in SHAPE_PREFIX]
    # (how a value is stepped says nothing about what it is: a position counted up is a position)
    how = {"counter", "enum"} >= set(shapes)
    if low.startswith("data__") and len(d.get("shapes", {})) == 1 and len(shapes) == 1 and not how:
        return (
            f"data__: the profile of ${addr:04X} has exactly the {shapes[0]} shape; "
            f"name it {SHAPE_PREFIX[shapes[0]]}"
        )
    for affix, (shape, other, what) in PROFILE_RULES.items():
        if not low.startswith(affix) or shape in d.get("shapes", {}):
            continue
        if other is not None and other(d, facts, addr):
            continue
        return f"{affix}: the profile of ${addr:04X} has no {shape} shape" + (
            f" and {what}" if what else ""
        )
    return None


def _system_name(facts: Facts, addr: int) -> str | None:
    from rc64.semantics.system_cells import system_cells  # noqa: PLC0415

    return system_cells(facts).get(addr)


def check(name: str, key: str, facts: Facts, semantics: dict[str, Any]) -> None:
    """Raise `Refused` when `name` may not be the label of `key`."""
    if not IDENT.match(name):
        raise Refused("bad_identifier", f"{name!r} is not [A-Za-z_][A-Za-z0-9_]*")
    low = name.lower()
    if low in MNEMONICS:
        raise Refused("mnemonic_collision", f"{name!r} is a 6502 mnemonic")
    if low in KEYWORDS:
        raise Refused("keyword_collision", f"{name!r} is a register or assembler keyword")
    addr = target_addr(facts, key)
    kb_name = key.startswith("v:") and addr is not None and _system_name(facts, addr) == name
    if key.startswith("v:") and addr is not None:
        at = inside_instruction(facts, addr)
        if at is not None:
            msg = (f"${addr:04X} is an operand byte of the instruction at ${at:04X}: name it "
                   f"with rc64 set label l:${at + 1:04X} smc__...")  # fmt: skip
            raise Refused("inside_instruction", msg)
    m = ADDR_SUFFIX.search(name)
    if m and any(c.isdigit() for c in m.group(1)) and int(m.group(1), 16) != addr:
        raise Refused("address_suffix", f"{name!r} ends in an address that is not its own ({key})")
    for other, rec in semantics_records(semantics).items():
        if other != key and isinstance(rec, dict) and str(rec.get("label", "")).lower() == low:
            if addr is not None and other[2:] == f"${addr:04X}" and key[:2] != "v:":
                continue  # (what the place was called before it became this)
            raise Refused("duplicate_name", f"{name!r} is already the label of {other}")
    for lab in facts.of("label"):
        taken = lab.data["tier"] == "kb" and lab.data["name"].lower() == low
        if taken and (addr is None or parse_hex(lab.data["addr"]) != addr):
            raise Refused("duplicate_name", f"{name!r} is the KB symbol at {lab.data['addr']}")
    if kb_name:
        return  # (the KB's own name of a system cell the program uses as such: no house prefix)
    if addr is not None:
        why = prefix_refusal(name, addr, facts)
        if why is not None:
            raise Refused("prefix_unsupported", f"{why} ({key})")
    from rc64.style import names, report  # noqa: PLC0415

    for rule, detail in names.findings(name, report.name_kind(facts, key, semantics)):
        raise Refused(rule, f"{detail} ({key})")

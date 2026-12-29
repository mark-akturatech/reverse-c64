"""Comment kinds and their templates.

A header is read as lines without `//`: in source an address line (`6422`, the original
address), then the description, then the sections `Requires:`, `Preserves:`, `Mutates:`,
`Notes:` in that order, each a heading on its own line holding `- ` items
and their indented continuations. `Sets:` (archon-c64, and answers recorded before the rename)
reads as `Mutates:`. A semantics `header` holds the same text without the address line (the
renderer writes it from the key). What a routine needs, keeps or changes goes only under its
heading, never in the description or `Notes:` (`abi_in_notes`).

The inline rules (raw addresses, mechanical verbs, trivial instructions, restatement) are the
comment linter's (`semantics.lint`); `inline` applies them to text with a mnemonic and labels.
"""

from __future__ import annotations

import re

SECTIONS = ("Requires", "Preserves", "Mutates", "Notes")
SECTION = re.compile(r"^\s*(Requires|Preserves|Mutates|Sets|Notes|Review)\s*:\s*(.*)$")
ALIASES = {"Sets": "Mutates"}  # archon-c64's name for the section
# where each heading may stand; `Sets:` keeps archon-c64's place (after Requires, before
# Preserves), so hand-written source in the old order still reads as in order
# `Review:` (the AI's open review items, rendered last; never written by an answer)
ORDER = {"Requires": 0, "Sets": 1, "Preserves": 2, "Mutates": 3, "Notes": 4, "Review": 5}
# a register's fate said in prose ("A, X and Y are changed", "X is preserved", "no register
# holds a result"): it belongs under Requires, Preserves or Mutates
_REG = r"(?:\b[AXY]\b|\b[Rr]egisters?\b)"
ABI_PROSE = re.compile(
    rf"{_REG}(?:\s*(?:,|\band\b|\bor\b)\s*{_REG})*\s+(?:is\s+|are\s+|stays?\s+|remains?\s+|"
    r"gets?\s+|left\s+)?(?:not\s+)?(?:changed|preserved|kept|unchanged|untouched|clobbered|"
    r"destroyed|trashed|intact|modified|saved and restored)\b|\bno register holds\b"
)
ADDRESS_LINE = re.compile(r"^[0-9A-Fa-f]{4}(\s*[,/-]\s*[0-9A-Fa-f]{4})*$")
ITEM = re.compile(r"^\s*- ")
CONTINUED = re.compile(r"^\s{2,}\S")
RAW_ADDR = re.compile(r"\$([0-9A-Fa-f]{4})\b")
TRIVIAL = {
    "rts", "rti", "sei", "cli", "clc", "sec", "cld", "sed", "clv", "inx", "iny", "dex", "dey",
    "tax", "tay", "txa", "tya", "txs", "tsx", "pha", "pla", "php", "plp", "nop",
}  # fmt: skip
MECHANICAL = {
    "load", "store", "save", "restore", "set", "copy", "write", "advance", "reload",
    "decrement", "pulse",
}  # fmt: skip
HYPOTHESIS = "???"
FALL_THROUGH = re.compile(r"^fall(s)? through\b", re.IGNORECASE)
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# hand-source exception kept from PLAN 2.8a: a raster line may be named in a file header
RASTER = re.compile(r"\b(raster|line|lines)\b[^.;]*$", re.IGNORECASE)
# a comment about the memory configuration may give its windows as addresses (archon-c64:
# `+$0000-$07FF char memory`, `RAM visible at $A000-$BFFF`, `Bank 1 ($4000-$5FFF)`)
MEMORY = re.compile(
    r"\b(banks?|vic|rom|ram|kernal|basic|visible|memory offset|char(acter)? memory|"
    r"screen memory)\b",
    re.IGNORECASE,
)
BANK_BASES = {0x0000, 0x4000, 0x8000, 0xC000}
# what a comment on a trivial instruction may not be: its own action in other words
RESTATES: dict[str, set[str]] = {
    "sei": {"disable", "disables", "interrupts", "interrupt", "irq", "irqs", "mask", "off"},
    "cli": {"enable", "enables", "interrupts", "interrupt", "irq", "irqs", "unmask", "on"},
    "clc": {"clear", "clears", "carry", "flag", "for", "addition", "add", "adc"},
    "sec": {"set", "sets", "carry", "flag", "for", "subtraction", "subtract", "sbc"},
    "cld": {"clear", "decimal", "mode", "binary", "flag"},
    "sed": {"set", "decimal", "mode", "bcd", "flag"},
    "clv": {"clear", "overflow", "flag"},
    "rts": {"return", "returns", "back", "caller", "exit", "done", "end", "subroutine", "from"},
    "rti": {"return", "returns", "from", "interrupt", "irq", "exit", "end", "handler"},
    "nop": {"no", "operation", "nothing", "delay", "wait"},
}
for _r in ("x", "y"):
    RESTATES["in" + _r] = {"increment", "increments", "inc", "add", "one", "next", "step", _r}
    RESTATES["de" + _r] = {"decrement", "decrements", "dec", "subtract", "one", "previous", _r}
for _a, _b in (("a", "x"), ("a", "y"), ("x", "a"), ("y", "a"), ("s", "x"), ("x", "s")):
    RESTATES[f"t{_a}{_b}"] = {"transfer", "copy", "copies", "move", "into", _a, _b, "stack",
                              "pointer", "accumulator", "register"}  # fmt: skip
RESTATES["pha"] = {"push", "pushes", "save", "saves", "a", "accumulator", "stack", "onto", "on"}
RESTATES["php"] = {"push", "pushes", "save", "saves", "status", "flags", "processor", "stack"}
RESTATES["pla"] = {"pull", "pulls", "pop", "restore", "restores", "a", "accumulator", "stack"}
RESTATES["plp"] = {"pull", "pulls", "pop", "restore", "restores", "status", "flags", "stack"}
FILLER = {"the", "a", "an", "to", "of", "from", "by", "and", "register", "it", "value", "now"}
# a mechanical opening is fine when the comment goes on to say why or what the value means
WHY = re.compile(
    r"[(=:]|\s-\s|\b(so|because|until|while|since|when|if|as|for|to|before|after|"
    r"unless|then|otherwise|ie|eg|based)\b|\?",
    re.IGNORECASE,
)

Finding = tuple[str, str]


def raw_address_matches(text: str, header: bool = False) -> list[re.Match[str]]:
    """The `$XXXX` in prose that are not a chip register (`$D000-$DFFF`), an offset, a raster
    line in a file header, or a window of the memory configuration."""
    out = []
    memory = MEMORY.search(text) is not None
    for m in RAW_ADDR.finditer(text):
        a = int(m.group(1), 16)
        if 0xD000 <= a <= 0xDFFF:
            continue
        if text[: m.start()].endswith("+"):
            continue  # an offset (`+$03E8`), not an address
        if header and RASTER.search(text[: m.start()]):
            continue
        ranged = text[: m.start()].endswith("-") or text[m.end() :].startswith("-")
        rom = 0xA000 <= a <= 0xBFFF or a >= 0xE000
        if memory and (ranged or a in BANK_BASES or rom):
            continue  # a window of the memory configuration
        out.append(m)
    return out


def raw_addresses(text: str, header: bool = False) -> list[Finding]:
    """`$XXXX` in prose that is not a chip register (`$D000-$DFFF`), nor a raster line in a
    file header."""
    return [("raw_address", f"${m.group(1).upper()} in prose (name the thing instead)")
            for m in raw_address_matches(text, header)]  # fmt: skip


def inline(text: str, mnemonic: str | None, names: set[str], tool: bool = False) -> list[Finding]:
    """The comment linter's rules for a line comment. `names`: the labels the line uses
    (lower case). `tool`: a comment the renderer writes from facts (only raw addresses
    apply)."""
    out = raw_addresses(text)
    if tool:
        return out
    words = [w.lower() for w in _WORD.findall(text)]
    if not words:
        return out + [("empty_comment", "a comment needs words")]
    if marker(text) is not None:
        return out  # `// ???` and `// fall through` are markers, not prose
    first = words[0]
    stem = first[:-1] if first.endswith("s") and first[:-1] in MECHANICAL else first
    if stem in MECHANICAL and not WHY.search(text):
        out.append(("mechanical_verb", f"begins with {first!r}: say why, not what"))
    if mnemonic is None:
        return out
    if mnemonic in TRIVIAL:
        if set(words) <= RESTATES.get(mnemonic, set()) | FILLER | {mnemonic}:
            out.append(("trivial_instruction", f"restates {mnemonic.upper()}: say why or omit"))
    elif first == mnemonic or (len(words) <= 2 and set(words) <= names | {mnemonic}):
        out.append(("restates_instruction", "restates the mnemonic, the operand or the label"))
    return out


def marker(text: str) -> str | None:
    """`hypothesis` for `???` comments, `fall_through` for `fall through`, else None."""
    t = text.strip()
    if t.startswith(HYPOTHESIS):
        return "hypothesis"
    if FALL_THROUGH.match(t):
        return "fall_through"
    return None


def header(lines: list[str], with_address: bool, routine: bool = True) -> list[Finding]:
    """The template of a routine (or, `routine=False`, a data) header. `lines`: the header's
    text lines without `//`, in order."""
    out: list[Finding] = []
    body = [ln for ln in lines if ln.strip()]
    if with_address:
        if not body or not ADDRESS_LINE.match(body[0].strip()):
            return [("header_address", "a header starts with the original address (`// 6422`)")]
        body = body[1:]
    if not body or SECTION.match(body[0]):
        out.append(("no_purpose", "a header says what the code is for before any section"))
    if not routine:
        return out
    order = [ORDER[m.group(1)] for ln in body if (m := SECTION.match(ln))]
    if order != sorted(order) or len(order) != len(set(order)):
        out.append(("section_order", "sections run Requires, Preserves, Mutates, Notes, once each"))
    out += abi_in_prose(body)
    inside = False
    for ln in body:
        m = SECTION.match(ln)
        if m:
            inside = True
            if m.group(2).strip():
                out.append(("section_item", f"{m.group(1)}: holds `- ` items on their own lines"))
            continue
        if inside and not (ITEM.match(ln) or CONTINUED.match(ln)):
            out.append(("section_item", f"not a `- ` item or its continuation: {ln.strip()!r}"))
            break
    return out


def sections(lines: list[str]) -> dict[str, list[str]]:
    """Section name -> its item lines (continuations joined to their item)."""
    out: dict[str, list[str]] = {}
    cur: list[str] | None = None
    for ln in lines:
        m = SECTION.match(ln)
        if m:
            cur = out.setdefault(_canon(m.group(1)), [])
            continue
        if cur is None:
            continue
        if ITEM.match(ln):
            cur.append(ln.strip()[2:])
        elif CONTINUED.match(ln) and cur:
            cur[-1] += " " + ln.strip()
    return out


def purpose(lines: list[str]) -> str:
    """The text before the first section (the address line excluded)."""
    out = []
    for ln in lines:
        if SECTION.match(ln):
            break
        if not ADDRESS_LINE.match(ln.strip()):
            out.append(ln.strip())
    return " ".join(x for x in out if x)


def _canon(name: str) -> str:
    return ALIASES.get(name, name)


def abi_in_prose(body: list[str]) -> list[Finding]:
    """A register's fate stated in the description or a `Notes:` item (`abi_in_notes`)."""
    out: list[Finding] = []
    where = "description"
    for ln in body:
        m = SECTION.match(ln)
        if m:
            where = _canon(m.group(1))
            continue
        if where in ("description", "Notes") and (a := ABI_PROSE.search(ln)):
            out.append((
                "abi_in_notes",
                f"{a.group(0)!r} in the {where if where == 'description' else 'Notes'}: say what"
                " the routine needs, keeps or changes under Requires, Preserves or Mutates",
            ))  # fmt: skip
    return out


def normalise_header(text: str) -> str:
    """`Sets:` renamed `Mutates:` and the sections put in the house order (description,
    Requires, Preserves, Mutates, Notes); items and their wording untouched. For headers
    written before the rename (the stored answers replay through it)."""
    lines = text.splitlines()
    head: list[str] = []
    parts: dict[str, list[str]] = {}
    cur: list[str] | None = None
    for ln in lines:
        m = SECTION.match(ln)
        if m:
            name = _canon(m.group(1))
            cur = parts.setdefault(name, [])
            if m.group(2).strip():
                cur.append(f"- {m.group(2).strip()}")
            continue
        (head if cur is None else cur).append(ln)
    out = list(head)
    for name in SECTIONS:
        if name in parts:
            out += [f"{name}:", *parts[name]]
    return "\n".join(out)

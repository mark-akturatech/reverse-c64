"""Notes as comments: the allow-listed `note` classes appended to a code line's comment after
its annotation, addresses written as the labels the source defines.
The comment never makes the source use a name it would not define otherwise.
"""

from __future__ import annotations

import bisect
import itertools
import re
from collections.abc import Iterable
from typing import Any

from rc64.analyze.data import io_view
from rc64.analyze.util import hx, parse_hex
from rc64.render import aliases
from rc64.render.constant_names import tool_name
from rc64.render.prose import INDENT
from rc64.semantics import layers
from rc64.store.records import Record
from rc64.style.comments import raw_address_matches

# the note classes written as comments, in this order; `bound` stays out: a 40 against a
# screen index is the weakest of the inferences (it shows in `rc64 show` only)
NOTE_CLASSES = ("loop", "copy", "fill", "colour", "chip", "char", "kernal", "selects")
ADDRESS = re.compile(r"\$([0-9A-F]{4})\b")
COLOUR = range(0xD800, 0xDC00)  # the color RAM


def add_notes(r: Any, notes: Iterable[Record]) -> None:
    """Append each allow-listed note to `r.comments` at its site (`r` is the renderer)."""
    order = {c: i for i, c in enumerate(NOTE_CLASSES)}
    for n in sorted(
        (n for n in notes if n.data["class"] in order and not OPEN.search(str(n.data["text"]))),
        key=lambda n: (parse_hex(n.data["site"]), order[n.data["class"]]),
    ):
        site = parse_hex(n.data["site"])
        text = _named(r, n.data["text"], site)
        old = r.comments.get(site)
        r.comments[site] = f"{old}; {text}" if old else text


def _named(r: Any, text: str, site: int) -> str:
    if text.startswith("copies ") and aliases.CHARACTER_ROM in r.aliases.defs:
        text = re.sub(r"from \$D[0-9A-F]{3}\b", f"from {aliases.CHARACTER_ROM}", text)
    return ADDRESS.sub(lambda m: comment_ref(r, int(m.group(1), 16), site), text)


WRITE = re.compile(r"(\w+)(?: = (\S+)| in (\{[^}]*\}))?: (.*)")
LATCH = re.compile(r"to latch \(T([AB])(LO|HI) (\$[0-9A-F]{2})\)")
OPEN = re.compile(r", bound unknown$")  # (an index the analysis could not bound)
UNKNOWN = re.compile(r"[\w-]+( unknown)?")  # (a bare field name, no value after it)
BYTE = re.compile(r"[\w ]+ (\$[0-9A-F]{2})")


def _prose(value: str | None, values: str | None, what: str, guesses: bool = False) -> str:
    """What a decoded register write does, for a line whose operand names the register (a set
    of values is said only with `guesses`: the AI packets' view)."""
    m = LATCH.fullmatch(what)
    if m:
        half = "low" if m.group(2) == "LO" else "high"
        return f"timer {m.group(1)} latch {half} byte set to {m.group(3)}"
    m = BYTE.fullmatch(what)
    if m and m.group(1) == value:
        return f"set to {value}"  # (the sheet knows the byte as one number)
    if values:
        # (a list of guesses says nothing the operand does not)
        return f"one of {values[1:-1]}: {what}" if guesses else ""
    if value and value[0] == "%":  # (some bits known: which, and that the others are not)
        known = what if not what.endswith(" unknown") else _known(what)
        return f"{known}{NOT_KNOWN}" if known else f"bits {value}"
    return what


def _known(what: str) -> str:
    """The fields decoded, without the list of the unknown ones at the end."""
    return ", ".join(itertools.takewhile(lambda x: not UNKNOWN.fullmatch(x), what.split(", ")))


def _loaded_before(r: Any, site: int, text: str) -> bool:
    """`set to $00` in the run of stores under the `lda #$00` that gave the value: the code says
    it."""
    reg, at = r.ins[site]["mn"][2], site
    while at not in r.named:  # (a branch target may come with another value)
        prev = next((at - n for n in (2, 3) if _length(r, at - n) == n), None)
        if prev is None:
            return False
        ins = r.ins[prev]
        if ins["mode"] == "imm" and ins["mn"] == f"ld{reg}":
            return text == f"set to ${int(ins['op']):02X}"
        if ins["mn"] not in ("sta", "stx", "sty"):
            return False
        at = prev
    return False


def _length(r: Any, a: int) -> int | None:
    ins = r.ins.get(a)
    return None if ins is None else 3 if ins["mode"].startswith(("ab", "ind")) else 2


def write_notes(texts: list[str], named: str, guesses: bool = False) -> list[str]:
    """The decoded writes of one store as prose (run-hardening 5a.3): the operand names the first
    register, so its name is said again only where several registers get different things."""
    got = [(t, m) for t in texts if (m := WRITE.fullmatch(t))]
    if len(got) != len(texts) or not got:
        return texts
    prose = [_prose(m.group(2), m.group(3), m.group(4), guesses) for _t, m in got]
    got = [g for p, g in zip(prose, got, strict=True) if p]
    prose = [p for p in prose if p]
    if not prose:
        return []
    if len(set(prose)) == 1 and (len(got) > 1 or got[0][1].group(1) == named):
        return prose[:1]
    return [p if m.group(1) == named else f"{m.group(1)} {p}"
            for p, (_t, m) in zip(prose, got, strict=True)]  # fmt: skip


def annotation_texts(r: Any, facts: Any) -> dict[int, str]:
    """Site -> the annotation text, its addresses written as labels (`comment_ref`) except in
    the decoded chip-register writes it leads with."""
    decoded: dict[str, set[str]] = {}
    for w in facts.of("reg_write"):
        decoded.setdefault(w.data["site"], set()).add(str(w.data["text"]))
    answered = layers.answered(facts.semantics)
    out = {}
    for x in facts.of("annotation"):
        site = parse_hex(x.data["site"])
        keep = decoded.get(x.data["site"], set())
        parts = str(x.data["text"]).split("; ")
        named = r.ref(int(r.ins[site].get("op") or 0), site)[0] if site in r.ins else ""
        said = write_notes([p for p in parts if p in keep], named.split("+")[0], r.packet)
        said = [p for p in said if not _loaded_before(r, site, p)]
        if answered:  # (a program with no question left says what the write sets, no more)
            said = [p.replace(NOT_KNOWN, "") for p in said]
        parts = [*said, *dict.fromkeys(p for p in parts if p not in keep)]
        keep = set(said)
        out[site] = "; ".join(p if p in keep else _named(r, p, site) for p in parts)
    return out


def name_text(r: Any, text: str, system: bool = False) -> str:
    """Prose with each address the house style flags written as the label at it, or as
    `label+N` inside a labelled object; the addresses no label names are kept and
    listed in `r.raw_left`. `system`: a cell of the machine's own below the screen by its name
    too (`CINV`)."""

    def sub(m: re.Match[str]) -> str:
        a = int(m.group(1), 16)
        got = comment_ref(r, a)
        known = str(r.labels.get(a, "")) if system and a < 0x400 else ""
        if known and got.startswith("$") and not tool_name(known):
            got = known
        if got.startswith("$"):
            r.raw_left.append(got)
        return got

    found = raw_address_matches(text)
    for m in reversed(found):
        text = text[: m.start()] + sub(m) + text[m.end() :]
    return text


NOT_KNOWN = " (the other bits are not known)"


def name_prose(r: Any) -> None:
    """`name_text` over every header, block description and inline comment of `r.prose`."""
    for d in (r.prose.headers, r.prose.blocks, r.prose.inline, r.prose.tried):
        for a, t in d.items():
            d[a] = name_text(r, t)


def argument_label(r: Any, txt: str | None, pos: int, length: int, known: set[int]) -> str | None:
    """`lda smc__count: #$00`: a source label on an instruction's first operand byte is written
    as a KickAssembler argument label (the label is the operand's address)."""
    a = pos + 1
    if txt is None or length < 2 or a in known or a not in r.named:
        return txt
    mn, _, operand = txt.partition(" ")
    return f"{mn} {r.named[a]}: {operand}" if operand else txt


def comment_ref(r: Any, a: int, site: int | None = None) -> str:
    """An address in the comment of the instruction at `site`: the internal label at it, or before
    it in its object, else the address. In the I/O area: the register's name, unless the bytes
    beneath have a name and the instruction reaches no chip."""
    if io_view.in_io(a) and a in r.labels and (a not in r.named or site in r.chips):
        return str(r.labels[a])
    if a in r.named:
        return str(r.named[a])
    o = r.obj_at(a)
    if o is not None:
        lo = parse_hex(o.data["start"])
        i = bisect.bisect_right(r.label_addrs, a) - 1
        while i >= 0 and r.label_addrs[i] >= lo:
            base = r.label_addrs[i]
            if base in r.internal and not _operand_label(r, base):
                return f"{r.named[base]}+{a - base}"
            i -= 1
    return hx(a)


def _operand_label(r: Any, a: int) -> bool:
    """An argument label (on an operand byte, not an instruction start): never a base."""
    return a not in r.ins and a - 1 in r.ins


HUES = re.compile(r"(?:light |dark )?(?:black|white|red|cyan|purple|green|blue|yellow|orange|brown"
                  r"|gr[ae]y)")  # fmt: skip


LOW_HUES = ("black", "white", "red", "cyan", "purple", "green", "blue", "yellow")


def trimmed(r: Any) -> Any:
    """The constants, once the notes that would say the color again beside its name are gone."""
    for a in r.constants.coloured | r.constants.unsure:
        if a in r.comments:
            left = [p for p in r.comments[a].split("; ") if not HUES.fullmatch(p.strip())
                    or a not in r.constants.coloured and p.strip() in LOW_HUES]  # fmt: skip
            r.comments[a] = "; ".join(left)
            if not left:
                del r.comments[a]
    if not r.flat:
        for a, note in list(r.comments.items()):
            if m := FILLED.search(note):
                r.comments[a] = note[: m.start()] + _filled(r, a, m)
    return r.constants


def _filled(r: Any, at: int, m: re.Match[str]) -> str:
    """What a loop fills memory with, by the name its load has."""
    reg = str(r.ins[at]["mn"])[2:] if at in r.ins else ""
    for a in sorted((x for x in r.ins if at - NEAR <= x < at), reverse=True):
        i = r.ins[a]
        if i["mn"] == f"ld{reg}":
            named = r.constants.at.get(a) if i["mode"] == "imm" else None
            return (
                f"with {named}"
                if named and named[0] not in "<>" and int(i["op"]) == int(m[1], 16)
                else m[0]
            )
    return m[0]


FILLED = re.compile(r"with \$([0-9A-F]{2})$")
NEAR = 24  # bytes back from the store to the load of what it stores
PATCHED = re.compile(r"(opcode|operand) patched by (.*)")
MOVE = re.compile(r"(?:copies|fills) \d+ bytes ")
PLACE = re.compile(r"([A-Za-z_]\w*)\+\d+$")


def worded(r: Any, note: str) -> str:
    """A note as the source says it (packets keep the note as the facts give it): who patches an
    operand once, by label and not by byte (its two halves are one thing to the reader), and a
    zero-page table the code names by that name."""
    if not note:
        return note
    by: dict[str, list[str]] = {}
    out: list[str] = []
    for part in note.split("; "):
        if m := PATCHED.fullmatch(part):
            what = m.group(1)
            if what not in by:
                out.append(what)
            by.setdefault(what, []).extend(PLACE.sub(r"\1", w) for w in m.group(2).split(", "))
        elif MOVE.match(part):
            out.append(ADDRESS.sub(lambda m: _place(r, int(m.group(1), 16)), part))
        else:
            out.append(part)
    return "; ".join(f"{p} patched by {', '.join(dict.fromkeys(by[p]))}" if p in by else p
                     for p in out)  # fmt: skip


def _place(r: Any, a: int) -> str:
    """What the source calls the address: a cell's name where an operand names it too (the source
    defines no name for a comment), a place in an area with its distance."""
    if a > 0xFF:
        if a in COLOUR and (reg := io_view.register_name(a)) is not None:
            return io_view.operand_text(r.labels.get(reg[0], reg[1]), reg[2])
        area = r.places.get(a, (None, 0))[0]
        return str(r.ref(a)[0]) if a in r.labels or area in r.labels else hx(a)
    if r.zero_page_names is None:
        moved = {at + off: f"{name}{off:+d}" for at, name, off in r.bases.values()}
        used = {int(i["op"]) for at, i in r.ins.items()
                if i.get("op") is not None and int(i["op"]) < 0x100
                and i["mode"] not in ("imm", "rel") and at not in r.bases}  # fmt: skip
        r.zero_page_names = {**moved, **{x: str(r.labels[x]) for x in used if x in r.labels}}
    return str(r.zero_page_names.get(a, hx(a)))


def entered(facts: Any, s: int, e: int) -> bool:
    """Whether code outside `s`..`e` branches, jumps or runs into it."""
    into: list[tuple[int, int]] | None = facts.memo.get("edge_ends")
    if into is None:
        ends = [x.data for x in facts.of("edge") if x.data.get("dst")]
        into = [(parse_hex(d["src"]), parse_hex(d["dst"])) for d in ends]
        facts.memo["edge_ends"] = into
    return any(s <= d < e and not s <= a < e for a, d in into)


def unreached(r: Any, o: Any) -> str | None:
    """The line above code no proven entry reaches: once, where its routine starts, and not where
    an answer says what the code does and how it is entered."""
    if not (o.data.get("inferred_code") or o.authority == "inferred"):
        return None
    s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"])
    if s in r.prose.headers or (r.f.semantics.get(o.id) or {}).get("label"):
        return None
    if entered(r.f, s, e):
        return None  # other code runs into it, reached or not
    for rt in r.f.of("routine"):
        if o.data["start"] in rt.data["blocks"]:
            told = (r.f.semantics.get(rt.id) or {}).get("label")
            if told or o.data["start"] != rt.data["entry"]:
                return None
    return f"{INDENT}// Nothing in the program is seen to run this code."

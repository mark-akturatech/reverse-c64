"""Render selected entries into the enrichment block: fixed sections, fixed caps per entry.

Every body line is KB text: a record or topic field, a row of the opcode or banking table. The
builder adds only headings (`[entry depth] symbol - name`), field labels and `more:` lines. A
card is at most 200 characters; a full entry at most 1,200, cut at whole items in a fixed order
(card, access, the bit table for the direction used, matching gotchas and timing notes, chip
differences) with what was left out
counted in its `more:` line. There is no budget across entries, so one entry's text never
depends on another's.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import depth as depth_mod
from .normalise import Rec, Use

CARD_MAX = 200
FULL_MAX = 1200
MORE_MAX = 130  # room kept for a full entry's `more:` line
SECTIONS = (
    ("rom", "ROM entry points"),
    ("vectors", "Vectors"),
    ("registers", "Registers"),
    ("other", "Other addresses"),
    ("banking", "Banking configurations"),
    ("opcodes", "Opcodes"),
    ("topics", "Topics"),
)
ORDER = {s: i for i, (s, _) in enumerate(SECTIONS)}


@dataclass
class Entry:
    id: str
    kind: str  # addr | banking | opcode | topic
    section: str
    record: Rec
    space: str = ""
    uses: list[Use] = field(default_factory=list)
    why: list[str] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)  # KB lines found by the trigger (opcodes)


def clip(text: object, n: int) -> str:
    s = " ".join(str(text or "").split())
    if len(s) <= n:
        return s
    cut = s[: n - 4]
    return cut[: cut.rfind(" ")].rstrip(" ,;:") + " ..." if " " in cut else cut + " ..."


def _addr_ref(e: Entry) -> str:
    key = str(e.record["key"])
    return key if e.space == "c64" else f"{e.space}:{key}"


def heading(e: Entry, depth: str) -> str:
    rec = e.record
    title = " - ".join(str(x) for x in (rec.get("symbol"), rec.get("name")) if x)
    notes = []
    offs = sorted({u.offset for u in e.uses if u.access in ("call", "jump") and u.offset})
    if offs:
        notes.append("entered at " + ", ".join(f"+${o:02X}" for o in offs))
    ports = sorted({p for u in e.uses for p in u.ports})
    if ports:
        notes.append("mapped when $01 bits = " + ", ".join(f"%{p:03b}" for p in ports))
    if rec.get("authority") == "inferred":
        notes.append("inferred")
    return f"[{e.id} {depth}] {title}".rstrip() + (f" ({'; '.join(notes)})" if notes else "")


def _labels(d: dict[str, Any]) -> str:
    return ", ".join(f"{k} = {v}" for k, v in sorted(d.items()))


def bit_table(rec: Rec, direction: str) -> list[str]:
    out = []
    for b in rec.get(f"bits_{direction}") or []:
        word = "bits" if "-" in str(b["bits"]) else "bit"
        line = f"{direction} {word} {b['bits']}"
        if direction == "write":
            line += f" {b.get('name', '')}".rstrip()
            if b.get("labels"):
                line += ": " + _labels(b["labels"])
            elif b.get("kind"):
                line += f" ({b['kind']})"
            if b.get("note"):
                line += f"; {b['note']}"
        else:
            line += f": {b.get('source', '')}"
        out.append(line)
    return out


def address(e: Entry, depth: str, both_tables: bool = False) -> str:
    rec = e.record
    card = clip(rec.get("card") or rec.get("summary") or rec.get("name"), CARD_MAX)
    ref = _addr_ref(e)
    if depth == "card":
        return "\n".join([heading(e, depth), card, f"more: rc64 kb addr {ref}"])
    tags: set[str] = set()
    for u in e.uses:
        tags |= u.tags()
    reads = both_tables or "read" in tags
    writes = both_tables or "write" in tags or not ({"read", "call"} & tags)
    called = "call" in tags
    items: list[tuple[str, str]] = []
    access = rec.get("access") or {}
    for d, on in (("read", reads or called), ("write", writes or called)):
        if on and isinstance(access, dict) and access.get(d):
            items.append(("access", f"{d}: {' '.join(str(access[d]).split())}"))
    for d, on in (("write", writes), ("read", reads)):
        table = bit_table(rec, d) if on else []
        if table:
            items.append((f"{d} bit table", "\n".join(table)))
    left = {"gotchas": 0, "timing": 0}
    timed = any(u.timing for u in e.uses)
    kinds = [("gotchas", "gotcha"), ("timing", "timing")]
    for name, label in reversed(kinds) if timed else kinds:  # a timing trigger: timing first
        hit = []
        for n in depth_mod.notes(rec, name):
            if depth_mod.matches(n, e.uses) or (name == "timing" and timed and not n.get("when")):
                hit.append(n)
            else:
                left[name] += 1
        # the most specific first (a note about this value or bit before one about any write)
        hit.sort(key=lambda n: -len(depth_mod.use_tags(n)))
        items += [(name, f"{label}: {' '.join(n['text'].split())}") for n in hit]
    for c in rec.get("chip_diff") or []:
        if isinstance(c, str):
            items.append(("chip", f"chip: {' '.join(c.split())}"))
    head = heading(e, depth)
    lines = [head, card]
    used = len(head) + len(card) + 2
    cut: dict[str, int] = {}
    room = FULL_MAX - MORE_MAX
    for kind, text in items:
        if kind in cut or used + len(text) + 1 > room:
            cut[kind] = cut.get(kind, 0) + 1  # whole items, and never a later one of a kind
            continue
        lines.append(text)
        used += len(text) + 1
    notes = []
    if cut:
        notes.append("cut: " + ", ".join(f"{k} {n}" for k, n in cut.items()))
    if any(left.values()):
        notes.append("not for this use: " + ", ".join(f"{k} {n}" for k, n in left.items() if n))
    return "\n".join(
        [
            *lines,
            "; ".join(["more: " + "; ".join(notes), f"rc64 kb addr {ref} --full"])
            if notes
            else f"more: rc64 kb addr {ref} --full",
        ]
    )


def topic(e: Entry, part: str) -> str:
    t = e.record
    head = f"[{e.id} {part}] {t.get('title', '')}".rstrip()
    more = f"more: rc64 kb topic {t['id']}"
    if part == "summary":
        return "\n".join([head, clip(t.get("summary"), FULL_MAX - len(head) - len(more) - 2), more])
    lines = [head]
    used = len(head) + len(more) + 2
    items = [" ".join(str(x).split()) for x in t.get("how_it_works") or [] if isinstance(x, str)]
    cut = 0
    for it in items or [clip(t.get("summary"), 800)]:
        if cut or used + len(it) + 1 > FULL_MAX - 30:
            cut += 1
            continue
        lines.append(it)
        used += len(it) + 1
    return "\n".join([*lines, more + (f" ({cut} more items)" if cut else "")])


def opcode(e: Entry) -> str:
    r = e.record
    facts = [
        "undocumented",
        "stable" if r.get("stable") else "unstable",
        f"{r['length']} bytes",
        f"{r['cycles']} cycles",
    ]
    if r.get("flags"):
        facts.append(f"flags {r['flags']}")
    lines = [f"[{e.id}] {r['mnemonic']} {r['mode']}", ", ".join(facts)]
    used = sum(len(x) + 1 for x in lines)
    for x in e.extra:
        if used + len(x) + 1 > FULL_MAX - 40:
            break
        lines.append(x)
        used += len(x) + 1
    return "\n".join([*lines, "more: rc64 kb topic illegal-opcodes"])


def banking(e: Entry) -> str:
    areas = e.record["areas"]
    return "\n".join(
        [
            f"[{e.id}] $01 bits {e.record['port']}",
            ", ".join(f"{a} {areas[a]}" for a in sorted(areas)),
            "more: rc64 kb addr 0001",
        ]
    )


def assemble(texts: list[tuple[Entry, str]]) -> str:
    """The block: sections in fixed order, entries by id, omitted entries leaving no text."""
    out: list[str] = []
    for sec, title in SECTIONS:
        body = [t for e, t in sorted(texts, key=lambda x: x[0].id) if e.section == sec and t]
        if body:
            out.append(f"## {title}\n\n" + "\n\n".join(body))
    return "\n\n".join(out) + ("\n" if out else "")

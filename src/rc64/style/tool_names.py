"""Tool names a reader would meet in the written source and pages.

`scan` reads the readable source (`main.asm`, `src/`, `unprocessed/`), the text files under
`docs/` and `TERMINOLOGY.md` and reports each word that is a tool's prefix and an address
(`sub_`, `lbl_`, `dat_`, `zp_` and the others the facts use) and no name an answer gave, and
each name an answer gave that has an address of the program in it (`data__map_5aef_list`):

- `accounted`: the final rewrite kept it, with its open question (an `unsettled_name` entry);
- `not_asked`: the program was only partly asked about, and no pass has answered this subject;
- `failure`: anything else.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.semantics import tables
from rc64.semantics.shown import WORD, names_of

CLASSES = ("accounted", "not_asked", "failure")
TEXT = (".md", ".json", ".dot", ".txt")


@dataclass(frozen=True)
class Hit:
    file: str
    line: int
    name: str
    cls: str
    subject: str

    def row(self) -> dict[str, Any]:
        return {"file": self.file, "line": self.line, "name": self.name, "class": self.cls,
                "subject": self.subject}  # fmt: skip


def key_at(facts: Facts, a: int) -> str:
    """The semantics key that names address `a`: the record its label has, a routine's entry, an
    object's start, a place in code, else the cell."""
    held = facts.memo.get("key_at")
    if held is None:
        by = facts.by_id()
        held = facts.memo["key_at"] = (
            {parse_hex(r.data["entry"]): r.id for r in facts.of("routine")},
            {parse_hex(o.data["start"]): o.id for o in facts.of("object")},
            {parse_hex(p.data["ins"]) + 1 for p in facts.of("patched_ins")
             if p.data.get("role") != "opcode"},
            set(by),
        )  # fmt: skip
    routines, objects, patched, _ids = held
    if a in routines:
        return str(routines[a])
    if a in objects:
        return str(objects[a])
    return f"l:{hx(a)}" if a in facts.ins() or a in patched else f"v:{hx(a)}"


def asked(sem: dict[str, Any], key: str) -> bool:
    """A pass has answered the subject (its record carries an answer's mark or name)."""
    rec = sem.get(key)
    return isinstance(rec, dict) and any(rec.get(k) for k in ("ai", "label", "review", "asset"))


def owners(facts: Facts) -> dict[int, set[str]]:
    """Instruction address -> the routines that run it."""
    held: dict[int, set[str]] | None = facts.memo.get("ins_owners")
    if held is None:
        held = facts.memo["ins_owners"] = {}
        blocks = {b.data["start"]: b.data["ins"] for b in facts.of("block")}
        for r in facts.of("routine"):
            for b in [*r.data["blocks"], *(r.data.get("shared") or [])]:
                for a in blocks.get(b, []):
                    held.setdefault(parse_hex(a), set()).add(r.id)
    return held


def partial(facts: Facts) -> bool:
    """Only part of the program was asked about: some routine has no answer at all."""
    return any(not asked(facts.semantics, r.id) for r in facts.of("routine"))


def subject_asked(facts: Facts, a: int) -> bool:
    """Whether a pass was asked about what `a` belongs to: its record, or the routine it is a
    place in."""
    sem = facts.semantics
    if asked(sem, key_at(facts, a)):
        return True
    own = owners(facts).get(a) or owners(facts).get(a - 1) or set()
    if key_at(facts, a)[0] == "l":
        return any(asked(sem, r) for r in own)
    return False


def kept(sem: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Subject -> the `unsettled_name` entry of a tool name the final rewrite kept."""
    done = tables.contexts(sem).values()
    return {str(k["subject"]): k for c in done for k in c.get("keep") or []}


HEX4 = re.compile(r"[0-9a-f]{4}")
DIGIT = re.compile(r"[0-9]")


def in_name(facts: Facts, name: str, at: int | None = None) -> str | None:
    """The address of the program a name has in it, as written: that of the place it names (`at`),
    or four hex digits, letters and figures, where a label stands (a year or a score is neither)."""
    parts = [p for p in name.lower().split("_") if HEX4.fullmatch(p) and DIGIT.search(p)]
    if not parts:
        return None
    here = facts.memo.get("label_addresses")
    if here is None:
        here = facts.memo["label_addresses"] = {parse_hex(r.data["addr"])
                                                for r in facts.of("label")}  # fmt: skip
    for p in parts:
        a = int(p, 16)
        if a == at or (a in here and not p.isdigit()):
            return p
    return None


def addressed(facts: Facts) -> dict[str, str]:
    """Given name -> its subject, for every name with an address in it."""
    out = {}
    for k, rec in facts.semantics.items():
        if k[1:2] != ":" or not isinstance(rec, dict):
            continue
        for n in [rec.get("label"), *(w.get("label") for w in rec.get("web") or [])]:
            if n and in_name(facts, str(n), parse_hex(k[2:7])):
                out[str(n)] = k
    return out


def files(root: Path) -> list[Path]:
    out = [root / "main.asm", *sorted((root / "src").rglob("*.asm")),
           *sorted((root / "unprocessed").glob("*.asm")), root / "TERMINOLOGY.md"]  # fmt: skip
    docs = root / "docs"
    out += sorted(p for p in docs.rglob("*") if p.suffix in TEXT) if docs.is_dir() else []
    return [p for p in out if p.is_file()]


def scan(root: Path, facts: Facts) -> list[Hit]:
    n = names_of(facts)
    given = n.given | {str(r.data["name"]) for r in facts.of("label")
                       if r.data.get("tier") in ("human", "kb")}  # fmt: skip
    keep, part = kept(facts.semantics), partial(facts)
    cls: dict[str, tuple[str, str]] = {n: ("failure", k) for n, k in addressed(facts).items()}
    given -= set(cls)
    out = []
    for p in files(root):
        rel = str(p.relative_to(root))
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            for m in WORD.finditer(line):
                w = m.group(0)
                if w in given:
                    continue
                if w not in cls:
                    a = n._encoded(w)
                    if a is None or (len(w.rsplit("_", 1)[-1]) == 2 and not w.startswith("zp_")):
                        cls[w] = ("", "")
                    else:
                        k = key_at(facts, a)
                        cls[w] = (
                            "accounted"
                            if k in keep
                            else "not_asked"
                            if part and not subject_asked(facts, a)
                            else "failure",
                            k,
                        )
                if cls[w][0]:
                    out.append(Hit(rel, i, w, *cls[w]))
    return out


def summary(hits: list[Hit]) -> dict[str, Any]:
    """Uses and distinct names per class, in the source and in the pages."""
    out: dict[str, Any] = {}
    for where, mine in (("source", [h for h in hits if not h.file.startswith("docs/")]),
                        ("docs", [h for h in hits if h.file.startswith("docs/")])):  # fmt: skip
        uses = Counter(h.cls for h in mine)
        out[where] = {c: {"uses": uses[c], "names": len({h.name for h in mine if h.cls == c})}
                      for c in CLASSES}  # fmt: skip
    return out


def lines(hits: list[Hit], every: bool = False) -> list[str]:
    s = summary(hits)
    out = [f"{w}: " + ", ".join(f"{c} {v['uses']} use(s) of {v['names']} name(s)"
                                for c, v in s[w].items()) for w in s]  # fmt: skip
    for c in CLASSES if every else ("failure",):
        by: dict[tuple[str, str], list[Hit]] = {}
        for h in hits:
            if h.cls == c:
                by.setdefault((h.name, h.subject), []).append(h)
        for (name, key), hs in sorted(by.items()):
            per = Counter(h.file for h in hs)
            out.append(f"  {c:9} {name} ({key}): " + ", ".join(f"{f} {k}" for f, k in per.items()))
    return out

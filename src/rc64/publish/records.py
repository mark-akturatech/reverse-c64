"""What a release is filled from: the settled records of a workspace, read once.

`Book` holds the program's title, names, modules, docs, research and pokes as they are shown today,
with the words for where each came from. Nothing here writes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rc64.analyze.util import parse_hex
from rc64.facts import Facts
from rc64.semantics.shown import names_of, view
from rc64.store.workspace import Workspace

DRAFTS = ("r:", "d:", "v:", "l:", "c:", "u:")
KB_NAME = re.compile(r" \(the KB's name[^)]*\)")
SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z`'\"])")


# words a shortened name does not end on
LOOSE = {
    "a", "an", "the", "of", "at", "by", "with", "to", "in", "on", "and", "or", "as", "for", "from",
    "is", "are", "was", "can", "that", "every", "its", "it", "not", "has", "until", "when", "while",
}  # fmt: skip


def slug(text: str, words: int = 0) -> str:
    """`text` as a file name, of at most `words` words."""
    got = re.sub(r"[^a-z0-9]+", "-", re.sub(r"['\u2019]", "", text.lower())).strip("-").split("-")
    if words and len(got) > words:
        got = got[:words]
        while len(got) > 1 and got[-1] in LOOSE:
            got.pop()
    return "-".join(got) or "program"


def first_sentence(text: str) -> str:
    return SENTENCE.split(text.strip(), maxsplit=1)[0]


def guessed(value: str, source: str) -> bool:
    """A name nobody shows or publishes: it stands in the table that says so, not in a sentence."""
    return source.startswith("a guess") or value.casefold().startswith("most likely")


@dataclass
class Book:
    ws: Workspace
    facts: Facts
    program: dict[str, Any]
    names: Any
    title: str
    named: str  # shown (the program says it), guess, file (it has no title: the file's name)
    ident: dict[str, Any]
    research: dict[str, Any]
    name: str = ""  # the release's file name
    sem: dict[str, Any] = field(default_factory=dict)

    @staticmethod
    def of(ws: Workspace, facts: Facts | None = None) -> Book:
        facts = facts or Facts.load(ws)
        names = names_of(facts)
        sem = view(facts.semantics, names)
        program = sem.get("_program") or {}
        ident = (program.get("overview") or {}).get("identification") or {}
        research = program.get("research") or {}
        title = str(ident.get("title") or "")
        named = "guess" if ident.get("status") != "identified" else "shown"
        if not title:
            named = "file"
            title = _titled(_input_name(ws))
        return Book(ws, facts, program, names, title, named, ident, research, slug(title), sem)

    # ---- the program ---------------------------------------------------------------------------

    @property
    def kind(self) -> str:
        return str(self.ident.get("kind") or "program")

    def says(self) -> str:
        """`a Commodore 64 game by X`, for one line."""
        who = {what: (value, source) for what, value, source in self.identity()}
        author, source = who["Author"]
        by = f" by {author}" if self.ident.get("author") and not guessed(author, source) else ""
        kind = self.kind if self.kind != "unknown" else "program"
        return f"a Commodore 64 {kind}{by}"

    def matched(self) -> bool:
        return (self.research.get("match") or {}).get("status") == "confirmed"

    def identity(self) -> list[tuple[str, str, str]]:
        """(what, value, where it comes from) for title, author, publisher and year."""
        subject = self.research.get("subject") or {} if self.matched() else {}
        said = " ".join(str(e.get("claim")) for e in self.ident.get("evidence") or []).casefold()
        out = []
        for what in ("title", "author", "publisher", "year"):
            own, web = self.ident.get(what), subject.get(what)
            value = str(own or web or "unknown")
            if what == "title" and self.named == "file":
                rows = "the program shows no title; this is the name of its file"
            elif value == "unknown":
                rows = "neither the program nor a source says it"
                rows = rows if self.research else "the program does not say it"
            elif own and str(own).casefold() in said and not (
                    what == "title" and self.named == "guess"):  # fmt: skip
                rows = "shown by the program"
            elif web and str(web).casefold() == value.casefold():
                rows = "[published sources](#published-sources)"
                rows += "; the program does not show it" if self.named == "guess" or not own else ""
            else:
                rows = "a guess: the program does not show it"
            out.append((what.capitalize(), self.title if what == "title" else value, rows))
        return out

    # ---- names and places ----------------------------------------------------------------------

    def text(self, s: Any) -> str:
        return str(self.names.text(str(s or "")))

    def label(self, key: str) -> str:
        """The name of a subject (`r:$1000`), "" when it has none."""
        rec = self.sem.get(key)
        if isinstance(rec, dict) and rec.get("label"):
            return str(rec["label"])
        if "$" in key:
            return str(self.names.at.get(parse_hex("$" + key.rsplit("$", 1)[-1][:4]), ""))
        return ""

    def place(self, key: str) -> str:
        if not key.startswith(DRAFTS):
            return ""
        at = "$" + key.rsplit("$", 1)[-1][:4]
        name = self.label(key)
        return f"`{name}` (`{at}`)" if name else f"`{at}`"

    def cites(self, cites: list[str]) -> str:
        """The places a question rests on, as addresses."""
        got = [m.group(0) for c in cites for m in [re.search(r"\$[0-9A-F]{4}\b", str(c))] if m]
        return ", ".join(f"`{g}`" for g in dict.fromkeys(got))

    def modules(self) -> list[dict[str, Any]]:
        arch = self.program.get("architecture") or {}
        return [m for m in arch.get("modules") or [] if isinstance(m, dict) and m.get("name")]

    def kinds(self) -> dict[str, str]:
        """Label -> the settled kind of the object there."""
        from rc64.render import settled  # noqa: PLC0415

        out = {}
        for o in self.facts.of("object"):
            name = self.names.at.get(parse_hex(o.data["start"]))
            kind = settled.kind(self.facts.semantics, o.id, o.data.get("kind"))
            if name and kind:
                out[name] = str(kind)
        return out

    def doc(self, name: str) -> dict[str, Any]:
        rec = (self.program.get("docs") or {}).get(name)
        return rec if isinstance(rec, dict) else {}

    def claims(self) -> dict[str, dict[str, Any]]:
        """Claim id -> the claim, with `doc` and `section`, of every page."""
        out = {}
        for d in ("workings", "interesting", "readme"):
            for sec in self.doc(d).get("sections") or []:
                for c in sec.get("claims") or []:
                    if not c.get("dropped") and not c.get("withdrawn"):
                        out[str(c["id"])] = {**c, "doc": d, "section": sec["title"]}
        for b in self.doc("bugs").get("bugs") or []:
            if not b.get("dropped") and not b.get("withdrawn"):
                out[str(b["id"])] = {**b, "text": b.get("what"), "doc": "bugs",
                                     "section": b.get("title")}  # fmt: skip
        return out

    def variables(self) -> list[tuple[int, str, str]]:
        """(address, name, purpose) of every named cell the program keeps something in."""
        cells = {parse_hex(str(r.data.get("addr") or r.data.get("cell") or r.id.split(":")[1]))
                 for r in self.facts.of("cell_profile")}  # fmt: skip
        out = {}
        for key, rec in self.sem.items():
            if not isinstance(rec, dict) or key[:2] not in ("v:", "d:", "u:"):
                continue
            a = parse_hex(key[2:7])
            name = str(self.names.at.get(a) or rec.get("label") or "")
            if not name or not rec.get("purpose") or (key[0] != "v" and a not in cells):
                continue
            out[a] = (a, name, KB_NAME.sub("", self.text(rec["purpose"])))
        return [out[a] for a in sorted(out)]


def _input_name(ws: Workspace) -> str:
    proj = ws.project()
    prov = proj.get("provenance") or {}
    orig = prov.get("original") if isinstance(prov.get("original"), dict) else {}
    return Path(str((orig or {}).get("path") or proj.get("input") or ws.root.name)).stem


def _titled(stem: str) -> str:
    words = re.sub(r"[_\-]+", " ", re.sub(r"\([^)]*\)", "", stem)).split()
    return (
        " ".join(w if any(c.isupper() for c in w) else w.capitalize() for w in words) or "Program"
    )

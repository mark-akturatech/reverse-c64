"""Terminology: a program's `TERMINOLOGY.md` as a controlled vocabulary.

Format (archon-c64's, plus banned synonyms):

    - `Icon`: An icon is a game piece, such as a Unicorn or Wizard. Not: piece, figure.

Each list item whose first token is a back-quoted term (`Light` and `Dark` gives two) defines
it; a `Not:` sentence lists banned synonyms. The vocabulary for label words is the terms'
words, the house abbreviations and every word the KB's text uses at least twice.
"""

from __future__ import annotations

import functools
import json
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rc64.style import names

ITEM = re.compile(r"^\s*[-*]\s+((?:`[^`]+`(?:\s*(?:,|and|/)\s*)?)+)\s*:\s*(.*)$")
TERM = re.compile(r"`([^`]+)`")
BANNED = re.compile(r"\bNot:\s*([^.]*)", re.IGNORECASE)
WORD = re.compile(r"[A-Za-z][a-z]*|[A-Z]+(?![a-z])")
# house abbreviations and label markers (naming.md lists them with their meaning)
ABBREVIATIONS = {
    "ptr", "idx", "cnt", "temp", "txt", "snd", "param", "data", "flag", "state", "smc",
    "fn", "ctl", "curr", "list", "lo", "hi", "pos", "num", "max", "min", "len", "addr", "msb",
    "lsb", "col", "cols", "row", "irq", "nmi", "brk", "zp", "io", "vic", "sid", "cia", "kernal",
    "basic", "rom", "ram", "prg", "init", "calc", "prev", "src", "dst", "dest", "tmp", "buf",
    "char", "chars", "spr", "bg", "fg", "x", "y", "a", "is", "id", "ids", "x2", "msg", "ai",
    "sfx", "fx", "gfx", "petscii",
}  # fmt: skip


@dataclass
class Term:
    name: str
    definition: str
    banned: list[str] = field(default_factory=list)


@dataclass
class Terms:
    terms: list[Term]
    base: frozenset[str]
    words: set[str] = field(default_factory=set)
    banned: dict[str, str] = field(default_factory=dict)  # banned word -> the term to use

    def __post_init__(self) -> None:
        for t in self.terms:
            self.words |= {w.lower() for w in WORD.findall(t.name)}
            for b in t.banned:
                self.banned[b.lower()] = t.name

    def known(self, word: str) -> bool:
        w = word.lower()
        if w.isdigit() or len(w) == 1 or w in self.words or w in ABBREVIATIONS or w in self.base:
            return True
        # a plural or a simple inflection of a known word
        for cut in ("s", "es", "ed", "ing", "d"):
            if w.endswith(cut) and len(w) > len(cut) + 2:
                stem = w[: -len(cut)]
                if stem in self.words or stem in self.base or stem + "e" in self.base:
                    return True
        return False

    def label(self, name: str) -> list[tuple[str, str]]:
        """Banned synonyms and unknown words in a label (prefix groups dropped)."""
        out = []
        for w in label_words(name):
            if w in self.banned:
                out.append(("banned_synonym", f"{w!r}: the term is {self.banned[w]!r}"))
            elif not re.fullmatch(r"[0-9a-f]+", w) and not self.known(w):
                out.append(("unknown_word", f"{w!r} is not a term, an abbreviation or a KB word"))
        return out

    def prose(self, text: str) -> list[tuple[str, str]]:
        """Banned synonyms in a comment (unknown words in prose are not reported)."""
        out = []
        for w in re.findall(r"[A-Za-z]+", text):
            low = w.lower()
            base = low[:-1] if low.endswith("s") and low[:-1] in self.banned else low
            if base in self.banned:
                out.append(("banned_synonym", f"{w!r}: the term is {self.banned[base]!r}"))
        return out


def label_words(name: str) -> list[str]:
    low = name.lower().lstrip("!")
    for p in names.prefixes_of(low):
        low = low[len(p) :] if low.startswith(p) else low
    return [w for w in re.split(r"_+", low) if w and not w.isdigit()]


def parse(text: str) -> list[Term]:
    out: list[Term] = []
    for line in text.splitlines():
        m = ITEM.match(line)
        if m is None:
            continue
        definition = m.group(2).strip()
        banned = []
        b = BANNED.search(definition)
        if b:
            banned = [x.strip().strip("`") for x in re.split(r",|\bor\b", b.group(1)) if x.strip()]
        for name in TERM.findall(m.group(1)):
            for part in name.split("/"):
                out.append(Term(part.strip(), definition, banned))
    return out


def load(path: Path | None, kb_root: Path | None = None) -> Terms:
    """The terms in `path` (none when it is missing) over the KB's vocabulary."""
    terms = parse(path.read_text()) if path is not None and path.is_file() else []
    return Terms(terms, kb_vocabulary(str(kb_root) if kb_root else None))


def find(root: Path) -> Path | None:
    """A workspace's TERMINOLOGY.md: at its root, or under `docs/`."""
    for p in (root / "TERMINOLOGY.md", root / "docs" / "TERMINOLOGY.md"):
        if p.is_file():
            return p
    return None


BEFORE = (".rc64", "ai", "questions", "TERMINOLOGY.before.md")


def asked(root: Path) -> Path | None:
    """The vocabulary the passes before the answers to the open questions were asked with (the
    answers may correct a term: their packets must not move)."""
    p = root.joinpath(*BEFORE)
    return p if p.is_file() else find(root)


@functools.lru_cache(maxsize=4)
def kb_vocabulary(kb_root: str | None = None) -> frozenset[str]:
    """Every word the KB's JSON text uses at least twice (lower case)."""
    root = Path(kb_root) if kb_root else _kb_dir()
    if root is None:
        return frozenset()
    count: Counter[str] = Counter()
    for p in sorted(root.rglob("*.json")):
        if ".build" in p.parts:
            continue
        _words(json.loads(p.read_text()), count)
    return frozenset(w for w, n in count.items() if n >= 2)


def _words(o: Any, count: Counter[str]) -> None:
    stack = [o]
    while stack:
        x = stack.pop()
        if isinstance(x, str):
            low = x.lower()
            count.update(re.findall(r"[a-z]{2,}", low))
            count.update(re.findall(r"\b[a-z][a-z0-9]*[0-9][a-z0-9]*\b", low))  # SP0X, CI2PRA
        elif isinstance(x, dict):
            stack.extend(x.values())
        elif isinstance(x, list):
            stack.extend(x)


def _kb_dir() -> Path | None:
    from rc64 import kbdata  # noqa: PLC0415

    try:
        return kbdata.kb_root()
    except kbdata.KBMissing:
        return None


def term_list(terms: Iterable[Term]) -> list[str]:
    return [t.name for t in terms]

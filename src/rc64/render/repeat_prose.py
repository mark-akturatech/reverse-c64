"""The comments of a loop's copies as one.

`Binder` writes a copy's own number as the loop variable where the texts of several copies show
that the number is the copy's (`hardware sprite 3` in copy 3, `hardware sprite 5` in copy 5), and
leaves every other number alone. `merge` takes the texts written at one place of the body, keeps
the one that says most whole, and adds a text of another copy only when most of its words are in
nothing kept so far.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

MENTION = re.compile(r"(?<![\w$%#])((?:[A-Za-z]\w*?_)?([A-Za-z]+))([ _])(\d+)(?![\w.]*\d|\w)")
WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
TOKEN = re.compile(r"[a-z_]+[a-z0-9_]*|\d+")
SECTION = re.compile(r"^([A-Z][A-Za-z ]+):$")
KEYED = ("Requires", "Preserves", "Mutates", "Returns")
NEW = 0.6  # of a text's words that are in no kept text: it says something else
STOP = frozenset(
    re.findall(
        r"\w+",
        "a an and are as at be been by for from has have in into is it its no not of on one only "
        "or same so that the then there this to until up was when where which while with each "
        "every after before other next",
    )
)


def stem(w: str) -> str:
    for end in ("ing", "ed", "es", "s", "e"):
        if w.endswith(end) and len(w) - len(end) >= 3:
            return w[: -len(end)]
    return w


def words(text: str) -> set[str]:
    return {stem(w) for w in TOKEN.findall(text.lower()) if w not in STOP}


@dataclass
class Binder:
    var: str
    first: int = 0  # the number copy 0 has in its names
    names: list[dict[str, str]] = field(default_factory=list)  # per copy: a name -> what it is now
    links: set[tuple[str, int]] = field(default_factory=set)  # (word, number - the copy's)
    # the same with the words behind it, for a word that is also said with a number of its own
    # (`bit 3 of MSIGX` is the copy's, `bit 7 of the colour byte` is not)
    phrases: set[tuple[str, int, str]] = field(default_factory=set)
    mixed: set[str] = field(default_factory=set)
    plain: set[tuple[str, int, str]] = field(default_factory=set)  # numbers that are no copy's

    def learn(self, texts: Iterable[tuple[int, str]]) -> None:
        by: dict[tuple[str, int], set[int]] = defaultdict(set)
        said: dict[tuple[str, int, str], set[int]] = defaultdict(set)
        with_after: dict[tuple[str, int, str], set[int]] = defaultdict(set)
        number: dict[tuple[str, int], set[int]] = defaultdict(set)
        for k, text in texts:
            for m in MENTION.finditer(text):
                word, n = m[2].lower(), int(m[4])
                d = n - k - self.first
                if d in (-1, 0, 1):
                    by[word, d].add(k)
                    with_after[word, d, self._after(text, m)].add(k)
                said[word, n, self._after(text, m)].add(k)
                number[word, n].add(k)
        self.links = {x for x, ks in by.items() if len(ks) > 1}
        self.phrases = {x for x, ks in with_after.items() if len(ks) > 1 and x[2]}
        self.mixed = {w for (w, _n), ks in number.items() if max(ks) - min(ks) > 2}
        self.plain = {x for x, ks in said.items() if len(ks) > 1 and x[2]}

    @staticmethod
    def _after(text: str, m: re.Match[str]) -> str:
        """The two words behind a number, when they belong to the same phrase."""
        got = re.match(r" ([A-Za-z]+)(?: ([A-Za-z]+))?", text[m.end() :].replace("\n", " "))
        return got[0].strip().lower() if got else ""

    def number(self, d: int) -> str:
        d += self.first
        return f"({self.var})" if d == 0 else f"({self.var} {'+' if d > 0 else '-'} {abs(d)})"

    def bind(self, k: int, text: str) -> str:
        """The text of copy `k` as the loop says it."""
        mine = self.names[k] if k < len(self.names) else {}
        text = WORD.sub(lambda m: mine.get(m[0], m[0]), text)

        def sub(m: re.Match[str]) -> str:
            word, n = m[2].lower(), int(m[4])
            d = n - k - self.first
            after = self._after(text, m)
            if (word, d) not in self.links or (word, n, after) in self.plain:
                return m[0]
            if word in self.mixed and (word, d, after) not in self.phrases:
                return m[0]
            return f"{m[1]}{m[3]}{self.number(d)}"

        return MENTION.sub(sub, text)

    def about(self, k: int, text: str) -> bool:
        """The text still speaks of its own copy: its number, or its place among them."""
        text = re.sub(rf"\({re.escape(self.var)} [+-] \d+\)", "", text)  # (said for every copy)
        nums = {int(n) for n in re.findall(r"(?<![\w$%#+])\d+", text)}
        mine = nums & {k + self.first, k + self.first + 1}
        return bool(mine or re.search(r"\b(?:first|last) (?:of|one|copy)\b", text, re.IGNORECASE))

    def mark(self, k: int, text: str) -> str:
        """The text, with its copy when it speaks of it."""
        return f"({self.var} {k}) {text}" if self.about(k, text) else text


@dataclass
class Kept:
    """The words a loop's comments have said."""

    words: set[str] = field(default_factory=set)

    def add(self, text: str) -> None:
        self.words |= words(text)

    def new(self, text: str, least: float = NEW) -> bool:
        mine = words(text)
        return bool(mine) and len(mine - self.words) >= max(2, least * len(mine))


def fullest(texts: list[tuple[int, str]]) -> tuple[int, str]:
    """The text with the most content (the earliest copy's of equals)."""
    return max(texts, key=lambda t: (len(words(t[1])), -t[0]))


def merge(texts: list[tuple[int, str]], b: Binder, kept: Kept) -> tuple[str, list[str]]:
    """(the text for the place, texts of other copies that say something else)."""
    bound = [(k, b.bind(k, t)) for k, t in texts]
    k, base = fullest(bound)
    kept.add(base)
    more = []
    for j, t in bound:
        if j != k and kept.new(t):
            kept.add(t)
            more.append(b.mark(j, t))
    if len(texts) == 1:
        base = b.mark(k, base)
    return base, more


# ---- headers --------------------------------------------------------------------------------


def sections(header: str) -> list[tuple[str, list[str]]]:
    """(section, items): the description under "", an item with the lines that belong to it."""
    out: list[tuple[str, list[str]]] = [("", [])]
    for line in header.splitlines():
        m = SECTION.match(line)
        if m:
            out.append((m[1], []))
        elif out[-1][0] and line[:1] in (" ", "\t") and out[-1][1]:
            out[-1][1][-1] += "\n" + line
        else:
            out[-1][1].append(line)
    return out


def headers(texts: list[tuple[int, str]], b: Binder, kept: Kept) -> str:
    """One header for all copies: the fullest, and what the others say besides."""
    bound = [(k, b.bind(k, t)) for k, t in texts]
    base, head = fullest(bound)
    kept.add(head)
    out = sections(head)
    for name, items in out:
        if name == "Notes":
            items[:] = [f"- {b.mark(base, x.removeprefix('- '))}" for x in items]
    at = {name: items for name, items in out}
    for k, text in bound:
        if k == base:
            continue
        for name, items in sections(text):
            for item in items if name else ["\n".join(items)]:
                if name == "Review":
                    fresh = item not in at.get(name, [])
                elif name in KEYED:
                    said = Kept(words("\n".join(at.get(name, []))) | _letters(at.get(name, [])))
                    key = item.partition(":")[0]
                    left = (words(key) | _letters([key])) - said.words
                    fresh = kept.new(item) and len(left) * 2 > len(words(key) | _letters([key]))
                else:
                    fresh = kept.new(item)
                if not fresh:
                    continue
                kept.add(item)
                where = name or "Notes"
                if where not in at:
                    at[where] = []
                    order = [n for n, _ in out]
                    i = order.index("Review") if "Review" in order else len(out)
                    out.insert(i, (where, at[where]))
                body = item.removeprefix("- ")
                plain = name in KEYED or name == "Review" or not name
                at[where].append(f"- {body if plain and name else b.mark(k, body)}")
    return "\n".join(line for name, items in out
                     for line in ([f"{name}:"] if name else []) + items)  # fmt: skip


def _letters(items: list[str]) -> set[str]:
    """The registers a line names (`A, X, Y`), too short to count as words elsewhere."""
    return {m.lower() for t in items for m in re.findall(r"\b[AXY]\b", t)}


def note(header: str, b: Binder, k: int, kept: Kept) -> str | None:
    """A header that stands inside one copy, as a comment in the body: its description and the
    notes that say something the loop's header does not."""
    out = []
    for name, items in sections(b.bind(k, header)):
        if name and name != "Notes":
            continue
        for item in items if name else ["\n".join(items)]:
            text = item.removeprefix("- ")
            if kept.new(text):
                kept.add(text)
                out.append(b.mark(k, text))
    return "\n".join(out) or None


def collapse(text: str, loop: str, copies: int) -> str:
    """`x[0], x[1], x[2] (+5 more)` as `x[0] to x[7]`."""
    item = re.escape(loop) + r"\[(\d+)\]"

    def sub(m: re.Match[str]) -> str:
        nums = [int(n) for n in re.findall(item, m[0])]
        if any(b - a != 1 for a, b in zip(nums, nums[1:], strict=False)):
            return m[0]
        more = re.search(r"\(\+(\d+) more\)$", m[0])
        last = nums[-1] + (int(more[1]) if more else 0)
        return f"{loop}[{nums[0]}] to {loop}[{last}]" if last < copies else m[0]

    return re.sub(rf"{item}(?:, {item}){{2,}}(?: \(\+\d+ more\))?", sub, text)

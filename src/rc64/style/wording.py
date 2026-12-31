"""Words the written source and pages do not use.

`tool_words` finds phrases that speak of the reverse itself (the packet a model read, rc64, its
computed ABI): a reader of the source has never seen those. `spelled` writes one spelling per word
(`SPELLING`) in the comments of the source and the prose of the pages as they are written out, so
nothing stored has to change; a program's own strings (in quotes), names and code are left alone.
"""

from __future__ import annotations

import re

# an instruction whose operand is a number where a reader expects a name
BARE = re.compile(r"^\s*(?:\w+:\s*)*[a-z]{3}(?:\.\w+)?\s+\(?(\$[0-9A-Fa-f]{2,4})\b", re.ASCII)
# the CPU port's name where an index picks a cell of the zero page
WRONG_BASE = re.compile(r"^\s*[a-z]{3}(?:\.\w+)?\s+\(?([DR]6510)\s*,\s*[xy]\b", re.ASCII)

# what a finished page or source does not say: that something is open
UNSETTLED = re.compile(
    r"\?\?\?|^#+ .*\b(?:open questions?|still open|unknowns?)\b|\bunknown\b|\bunclear\b"
    r"|\b(?:not|never|nobody|cannot be|could not be) (?:yet |been |is |was )*"
    r"(?:known|knows|understood|settled|determined|explained|clear)\b",
    re.I,
)

TOOL_WORDS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(p, re.IGNORECASE), why)
    for p, why in (
        (r"\b(?:in|from|by|of|outside) (?:the|this) packet\b", "the packet"),
        (r"\b(?:this packet|the packet (?:does|did|shows?|lists?|gives?|has|says|holds))\b",
         "the packet"),
        (r"\brc64\b", "rc64"),
        (r"\bcomputed (?:ABI|summary)\b", "the computed ABI"),
        (r"\b(?:the )?ABI (?:lists?|says|gives?|summary)\b", "the computed ABI"),
        (r"\bcell[ _]profiles?\b", "the cell profile"),
        (r"\bxrefs?\b", "an xref"),
        (r"\bfact (?:ids?|records?)\b", "a fact record"),
        (r"\b(?:the )?(?:program|routine) digest\b", "the digest"),
        (r"\b(?:the )?static (?:analysis|pass)\b", "the analysis"),
        (r"\b(?:the|an?) (?:earlier|first|second|blind) (?:answer|naming|draft)\b",
         "an earlier answer"),
        (r"\bcallee'?s? drafts?\b", "a callee's draft"),
        (r"\b(?:the )?(?:routine|variable|data|mechanical) pass\b", "a pass"),
        (r"\bnot (?:shown|visible|listed|included) "
         r"(?:here|in (?:the|this) (?:listing|routine|group))\b", "what a model was shown"),
        (r"\b(?:reader|writer|caller|user|setter|code|routine)s?\b[^.;:]{0,50} (?:is|are) not "
         r"(?:in|part of) this (?:listing|routine|group|module)\b", "what a model was shown"),
        (r"\[\?\]|\binferred code\b|\bproven entry\b|\bnot reached from\b", "how sure the tool is"),
        (r"\b(?:facts|semantics)\.json\b", "a store file"),
        (r"\bauto(?:matic)? names\b", "tool names"),
        (r"\b(?:written|kept|left|shown) as bytes\b", "how the tool writes a line"),
    )
)  # fmt: skip
# one spelling per word: the start of a word as written elsewhere -> as this source writes it
SPELLING = {"colour": "color"}
_SPELL = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_QUOTED = re.compile(r'"[^"\n]*"|`[^`\n]*`')


def tool_words(text: str) -> list[str]:
    """Every phrase of `text` that speaks of the reverse itself."""
    return list(dict.fromkeys(m.group(0) for p, _why in TOOL_WORDS for m in p.finditer(text)))


def _word(w: str) -> str:
    if "_" in w or any(c.isdigit() for c in w[:-1]):
        return w  # (a name)
    for old, new in SPELLING.items():
        i = w.lower().find(old)
        if i < 0:
            continue
        got = w[i : i + len(old)]
        put = new.upper() if got.isupper() else new.capitalize() if got[0].isupper() else new
        w = w[:i] + put + w[i + len(old) :]
    return w


def spelled(text: str) -> str:
    """`text` with one spelling per word, but for what stands in quotes or backquotes."""
    if not any(old in text.lower() for old in SPELLING):
        return text
    out, at = [], 0
    for m in _QUOTED.finditer(text):
        out += [_SPELL.sub(lambda w: _word(w.group(0)), text[at : m.start()]), m.group(0)]
        at = m.end()
    return "".join([*out, _SPELL.sub(lambda w: _word(w.group(0)), text[at:])])


def second_spellings(text: str) -> list[str]:
    """Words of `text` (a label's words too) spelled the other way."""
    return list(dict.fromkeys(w for w in re.findall(r"[A-Za-z]+", text)
                              for old in SPELLING if old in w.lower()))  # fmt: skip


def comment_at(line: str) -> int:
    """Where a source line's `//` comment starts (-1: none), quotes skipped."""
    quoted, i = False, 0
    while i < len(line) - 1:
        if line[i] == '"':
            quoted = not quoted
        elif not quoted and line[i] == "/" and line[i + 1] == "/":
            return i
        i += 1
    return -1


def source_line(line: str) -> str:
    """A source line with its comment spelled one way."""
    i = comment_at(line)
    return line if i < 0 else line[:i] + spelled(line[i:])


_LINK = re.compile(r"(\]\([^)]*\)|https?://\S+)")


def page(text: str) -> str:
    """A Markdown page with its prose spelled one way: fenced code and links stay."""
    out, fenced = [], False
    for ln in text.split("\n"):
        if ln.lstrip().startswith("```"):
            fenced = not fenced
        elif not fenced:
            ln = "".join(p if i % 2 else spelled(p) for i, p in enumerate(_LINK.split(ln)))
        out.append(ln)
    return "\n".join(out)


NOT_READ = frozenset(("cites", "why", "question", "questions", "open_questions", "evidence",
                      "reason", "reasons", "proposals", "test", "conflicts"))  # fmt: skip
NAMED = frozenset(("label", "name", "term", "definition", "not"))


def in_answer(answer: object, at: str = "", key: str = "") -> list[tuple[str, str]]:
    """(where, what) for each text of a live answer a reader of the source or pages would meet that
    speaks of the reverse itself, and each name or term spelled the other way (prose is spelled one
    way as it is written out)."""
    out: list[tuple[str, str]] = []
    if isinstance(answer, dict):
        for k, v in answer.items():
            if k not in NOT_READ:
                out += in_answer(v, f"{at}.{k}" if at else str(k), str(k))
    elif isinstance(answer, list):
        for i, v in enumerate(answer):
            out += in_answer(v, f"{at}[{i}]", key)
    elif isinstance(answer, str):
        out += [(at, f"{w!r} speaks of the tool, not the program") for w in tool_words(answer)]
        if key in NAMED:
            out += [(at, f"{w!r}: this source writes {_word(w)!r}")
                    for w in second_spellings(answer)]  # fmt: skip
    return out

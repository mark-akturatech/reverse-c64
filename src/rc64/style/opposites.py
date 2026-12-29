"""A name against the purpose beside it: do they say opposite things?

`data__token_y_pos`, "Pixel x position of the current token": one of the two is wrong. They come
apart when a later pass renames what an earlier one described, and no other check compares them.

Deterministic, and sure rather than complete. A pair of opposites counts when the name has one side
and not the other, and the purpose's first clause has the other side while the whole purpose never
has the name's. A word that has another sense in prose counts only where its sense is plain: `X`
and `Y` not as registers ("indexed by Y"), `low` and `high` only of a byte or a nibble, `up` and
`down` not behind the verb they belong to ("looks up"), `left` not as "still there", a row or a
column not as the place something is in ("the next tile in the row").
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Axis:
    """One pair of opposites: each side's words in a name, and in prose the words that show the
    side is meant (`strict`, what the other side has to say) and any mention of it (`loose`)."""

    names: tuple[frozenset[str], frozenset[str]]
    strict: tuple[re.Pattern[str], re.Pattern[str]]
    loose: tuple[re.Pattern[str], re.Pattern[str]]


def _any(words: str) -> re.Pattern[str]:
    return re.compile(rf"\b(?:{words})\b", re.I)


def _pair(a: str, b: str) -> Axis:
    """Two sides given as `|`-separated words, used alike in names and in prose."""
    pats = (_any(a), _any(b))
    return Axis((frozenset(a.split("|")), frozenset(b.split("|"))), pats, pats)


def _verb(stem: str) -> str:
    base = stem.removesuffix("e")
    return f"{stem}|{stem}s|{base}ed|{base}ing"


NOT_REGISTER = (r"(?<!by )(?<!in )(?<!into )(?<!with )(?<!from )(?<!to )(?<!through )(?<!via )"
                r"(?<!register )(?<!plus )(?<!and )(?<!or )")  # fmt: skip
OF_A_PLACE = (r"(?=[ -](?:pos|position|positions|coordinate|coordinates|speed|velocity|"
              r"direction|distance|axis|step|pixel|pixels|scroll)\b)")  # fmt: skip


def _coordinate(c: str, word: str) -> re.Pattern[str]:
    return re.compile(rf"{NOT_REGISTER}\b{c}{OF_A_PLACE}|\b{word}(?:ly)?\b", re.I)


PHRASAL = "|".join(
    r"(?<!\b" + v + r" )"
    for v in ("look", "looks", "looked", "set", "sets", "pick", "picks", "picked", "make", "makes",
              "made", "clean", "cleans", "wait", "ends", "end", "speed", "speeds", "hold", "holds",
              "start", "starts", "power", "give", "gives", "add", "adds", "break", "breaks",
              "keep", "keeps", "build", "builds", "shut", "shuts", "slow", "slows")
).replace("|", "")  # fmt: skip
IN_IT = r"(?<!\bthe )(?<!\ba )(?<!\beach )(?<!\bevery )(?<!\bper )(?<!\bone )(?<!\bthis )"
AXES = (
    Axis((frozenset({"x", "horizontal"}), frozenset({"y", "vertical"})),
         (_coordinate("x", "horizontal"), _coordinate("y", "vertical")),
         (_any("x|horizontal|horizontally|across|columns?"),
          _any("y|vertical|vertically|rows?|lines?"))),
    Axis((frozenset({"lo", "low"}), frozenset({"hi", "high"})),
         (re.compile(r"\b(?:low|lower)(?= (?:byte|nibble|half))", re.I),
          re.compile(r"\b(?:high|upper)(?= (?:byte|nibble|half))", re.I)),
         (_any("low|lower|lo"), _any("high|higher|upper|hi"))),
    Axis((frozenset({"left"}), frozenset({"right"})),
         (re.compile(r"(?<!s )(?<!is )(?<!are )(?<!time )\bleft\b(?! (?:to|over|in|until|before))",
                     re.I),
          re.compile(r"\bright\b(?! (?:after|away|before|at|now|behind))", re.I)),
         (_any("left"), _any("right"))),
    Axis((frozenset({"up"}), frozenset({"down"})),
         (re.compile(PHRASAL + r"\bup(?:ward|wards)?\b(?! to\b)", re.I),
          re.compile(PHRASAL + r"\bdown(?:ward|wards)?\b(?! to\b)", re.I)),
         (_any("up|upwards?|rises?|rising|climbs?|raised?|raises"),
          _any("down|downwards?|falls?|falling|drops?|sinks?|lowers?"))),
    _pair("top", "bottom"),
    _pair("first", "last"),
    Axis((frozenset({"row", "rows"}), frozenset({"col", "cols", "column", "columns"})),
         (re.compile(IN_IT + r"\brows?\b", re.I), re.compile(IN_IT + r"\bcolumns?\b", re.I)),
         (_any("rows?"), _any("cols?|columns?"))),
    _pair("next", "previous|prev"),
    _pair("odd", "even"),
    _pair("min|minimum|lowest|smallest", "max|maximum|highest|largest"),
    _pair("source|src", "destination|dest|dst"),
    _pair("forward|forwards", "backward|backwards"),
    *(_pair(_verb(a), _verb(b)) for a, b in (
        ("enable", "disable"), ("open", "close"), ("load", "save"), ("increase", "decrease"),
        ("increment", "decrement"), ("lock", "unlock"), ("pack", "unpack"), ("mute", "unmute"))),
    _pair("show|shows|showing", "hide|hides|hiding|hidden"),
)  # fmt: skip
CLAUSE = re.compile(r"[,;:.()]|\s-\s|\b(?:when|while|until|unless|if|so that|which|that|and)\b")
NAME_IN_PROSE = re.compile(r"\S*[_$]\S*")


@dataclass(frozen=True)
class Opposed:
    name: str  # the word in the name
    said: str  # the word the purpose has instead
    clause: str  # where the purpose says it


def check(label: str, purpose: str) -> Opposed | None:
    """The first pair of opposites the name and the purpose are on different sides of."""
    words = re.findall(r"[a-z]+", re.split(r"__", label)[-1].replace("_", " ").lower())
    text = NAME_IN_PROSE.sub("#", purpose)
    clause = CLAUSE.split(text, maxsplit=1)[0].strip()
    for ax in AXES:
        for here in (0, 1):
            mine = next((w for w in words if w in ax.names[here]), None)
            if mine is None or any(w in ax.names[1 - here] for w in words):
                continue
            m = ax.strict[1 - here].search(clause)
            if m and not ax.loose[here].search(text):
                return Opposed(mine, m.group(0).strip().lower(), clause)
    return None

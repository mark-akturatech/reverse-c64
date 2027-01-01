"""Tables written as what they are: lines an answer gives for the bytes of a table, each checked
against the bytes before it is used (`_program.values`: `tables`, `functions`, `letters`).

    .byte 32, WHITE                            a run and its color
    .word turtle_shape_list + 3*8              an address
    .byte chars_for_set(3, 1)                  two values in one byte, put together by a function
    bottom_row_text("FAST")                    text in the program's own character codes
    .byte <(FIRST_X + i*SPACING)               a row of a loop, for a table that follows a rule

`letters` is an alphabet: the characters of a string have the codes from `first` on, in order (a
`~` stands for a code that is no letter). It becomes a macro that finds each letter's code, so the
words can be changed in the source. `screen_text` and `reverse_text` are the machine's own.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from rc64 import kickexpr
from rc64.analyze.util import hx, parse_hex
from rc64.kickexpr import Function
from rc64.render import addresses, colours, layout
from rc64.values import drawn, packed, tunes

COLOURS = {n: i for i, n in enumerate(colours.NAMES)}
DATA = re.compile(r"^\.(byte|word) (.+)$")
TEXT = re.compile(r'^([a-z][a-z0-9_]*)\("([^"]+)"\)$')
WORD = re.compile(r"[A-Za-z_]\w*")
NO_LETTER = "~"
SCREEN = "@ABCDEFGHIJKLMNOPQRSTUVWXYZ[~]~~ !~#$%&'()*+,-./0123456789:;<=>?"
STANDARD = {"screen_text": (SCREEN, 0), "reverse_text": (SCREEN, 0x80)}
FINDER = "letter_code"
FIND = (
    f".function {FINDER}(letters, first, char) {{ .for (var i = 0; i < letters.size(); i++) "
    "{ .if (letters.charAt(i) == char) { .return first + i } } "
    '.error "no such letter: " + char }'
)
MOST = 0x10000


class RowError(ValueError):
    pass


@dataclass(frozen=True)
class Source:
    """A definition of `src/const.asm` given as its text (it stands among the functions)."""

    text: str

    def source(self) -> str:
        return self.text


@dataclass(frozen=True)
class Terms:
    """What the lines of the tables may say."""

    names: dict[str, int]
    functions: dict[str, Function]
    letters: dict[str, tuple[str, int]]


@dataclass(frozen=True)
class Row:
    start: int
    end: int
    text: str
    note: str = ""


@dataclass(frozen=True)
class Table:
    start: int
    end: int
    rows: tuple[Row, ...]  # of a loop: those of its first pass
    count: str = ""  # a loop's


def terms(rec: dict[str, Any], names: dict[str, int]) -> Terms:
    mine = {n["name"]: int(n["value"]) for g in rec.get("groups") or [] for n in g["names"]}
    fns = {f["name"]: Function(f["name"], tuple(f["params"]), f["gives"])
           for f in rec.get("functions") or []}  # fmt: skip
    own = {x["name"]: (x["letters"], int(x["first"])) for x in rec.get("letters") or []}
    return Terms({**COLOURS, **names, **mine}, fns, {**STANDARD, **own})


def arguments(text: str) -> list[str]:
    """The operands of a statement, split at the commas outside parentheses."""
    out, deep, at = [], 0, 0
    for i, c in enumerate(text):
        deep += (c == "(") - (c == ")")
        if c == "," and not deep:
            out.append(text[at:i].strip())
            at = i + 1
    return [*out, text[at:].strip()]


def number(text: str, t: Terms, i: int = 0) -> int:
    try:
        got, margin = kickexpr.evaluate(text, i, dict(t.names), dict(t.functions))
    except (kickexpr.ExprError, ZeroDivisionError, RecursionError) as exc:
        raise RowError(f"{text!r}: {exc}") from exc
    if got != int(got) or margin < kickexpr.MARGIN:
        raise RowError(f"{text!r} gives {got:g}, no whole number")
    return int(got)


def gives(text: str, t: Terms, i: int = 0) -> list[int]:
    """The bytes a line puts in memory."""
    if m := TEXT.match(text):
        if m[1] not in t.letters:
            raise RowError(f"{m[1]}: no `letters` has this name")
        letters, first = t.letters[m[1]]
        if bad := [c for c in m[2] if c == NO_LETTER or c not in letters]:
            raise RowError(f"{m[1]} has no letter {bad[0]!r}")
        return [first + letters.index(c) for c in m[2]]
    m = DATA.match(text)
    if m is None:
        raise RowError(f'{text!r}: a line is `.byte ...`, `.word ...` or `name("TEXT")`')
    out: list[int] = []
    for a in arguments(m[2]):
        v = number(a, t, i)
        if m[1] == "word":
            if not 0 <= v <= 0xFFFF:
                raise RowError(f"{a!r} gives {v}, no word")
            out += [v & 0xFF, v >> 8]
        else:
            if not -128 <= v <= 0xFF:
                raise RowError(f"{a!r} gives {v}, no byte")
            out.append(v & 0xFF)
    return out


def read(table: dict[str, Any], t: Terms, image: Any) -> Table:
    """The table with the place of each line; `RowError` when a byte is not the program's."""
    at = start = parse_hex(table["at"])
    count = str(table.get("count") or "")
    n = number(count, t) if count else 1
    if not 1 <= n <= MOST or not table["rows"]:
        raise RowError("no lines" if not table["rows"] else f"count {count!r} gives {n}")
    rows: list[Row] = []
    for i in range(n):
        for text in table["rows"]:
            vals = gives(text, t, i)
            if at + len(vals) > MOST:
                raise RowError("runs past the end of memory")
            for k, v in enumerate(vals):
                if not image.loaded(at + k) or image.read(at + k) != v:
                    has = f"${image.read(at + k):02X}" if image.loaded(at + k) else "nothing"
                    where = f" in pass {i}" if count else ""
                    raise RowError(f"{hx(at + k)} holds {has}, {text!r} gives ${v:02X}{where}")
            if i == 0:
                rows.append(Row(at, at + len(vals), text))
            at += len(vals)
    return Table(start, at, tuple(rows), count)


def lost(facts: Any, t: Terms, table: Table, labels: dict[str, int]) -> int | None:
    """A byte that is half of an address and that its line gives as a number: the program would
    break when something moves."""
    for r in table.rows:
        if addresses.within(facts, r.start, r.end) and not any(
            w in labels for w in WORD.findall(r.text)
        ):
            got = {a: parse_hex(d["target"]) for a, d in addresses.of(facts).items()}
            span = range(r.start, r.end)
            return next(a for a in span if a in got and not layout.stays(facts, got[a]))
    return None


def said(rec: dict[str, Any]) -> set[str]:
    """Every word the tables and functions use (for the constants to define)."""
    out: set[str] = set()
    for x in rec.get("tables") or []:
        out |= {w for text in (*x["rows"], x.get("count") or "") for w in WORD.findall(text)}
    out |= tunes.words(rec)
    return out | {w for f in rec.get("functions") or [] for w in WORD.findall(f["gives"])}


def _labels(r: Any) -> dict[str, int]:
    return {n: a for a, n in {**r.labels, **r.named}.items()}


def _over(r: Any, s: int, e: int) -> Iterator[Table]:
    """The tables that lie in [s, e) and still give its bytes."""
    rec = (r.f.semantics.get("_program") or {}).get("values") or {}
    if r.constants is None:
        return
    for p in packed.over(r.f, s, e):
        rows = tuple(Row(*x) for x in packed.rows(r.f.image.read, p))
        if not any(rows[0].start < a < rows[-1].end for a in r.internal):
            yield Table(rows[0].start, rows[-1].end, rows)
    for p in drawn.over(r.f, s, e):
        at = parse_hex(p["at"])
        if not any(at < a < drawn.end(p) and a in r.named for a in r.internal):
            yield Table(at, drawn.end(p), tuple(Row(*x) for x in drawn.rows(r, p)))
    labels = _labels(r)
    t = terms({**rec, "groups": []}, {**labels, **r.constants.values})
    begins = {a for a in r.internal if a in r.named}
    for lines in tunes.over(r.f, s, e, r.constants.values, r.names(), begins):
        yield Table(lines[0][0], lines[-1][1], tuple(Row(*x) for x in lines))
    for x in sorted(rec.get("tables") or [], key=lambda x: parse_hex(x["at"])):
        if not s <= parse_hex(x["at"]) < e:
            continue
        try:
            got = read(x, t, r.f.image)
        except RowError:
            continue  # (a name another thing has by now: the bytes stay as they are)
        starts = {got.start} if got.count else {w.start for w in got.rows}
        inside = [a for a in r.internal if got.start < a < got.end and a in r.named]
        if got.end <= e and all(a in starts for a in inside) \
                and lost(r.f, t, got, labels) is None:  # fmt: skip
            yield got


def write(r: Any, out: Any, file: str, o: Any) -> bool:
    """Write the object `o` with the lines an answer gave for it; False when it gave none."""
    if r.flat or r.packet or sum(it.obj is o for it in out.items) != 1:
        return False
    s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"]) or MOST
    tables = sorted(_over(r, s, e), key=lambda t: t.start)
    if not tables:
        return False
    at = s
    for t in tables:
        if t.start < at:
            continue
        if t.start > at:
            r.cut_rows(out, file, r.cuts(at, t.start), o.id)
        r.label_line(out, file, t.start)
        if t.count:
            out.emit(file, f"    .for (var i = 0; i < {_text(r, t.count)}; i++) {{")
            size = t.rows[-1].end - t.rows[0].start
            for w in t.rows:  # (the last line of the loop stands for every later pass)
                end = t.end if w is t.rows[-1] else w.end
                r.line(out, file, f"    {_text(r, w.text)}", w.start, end, o.id)
            out.emit(file, "    }")
            assert (t.end - t.start) % size == 0
        else:
            for w in t.rows:
                if w.start != t.start and w.start in r.internal and w.start in r.named:
                    r.label_line(out, file, w.start)
                r.line(out, file, _text(r, w.text), w.start, w.end, o.id, w.note)
        at = t.end
    if at < e:
        r.cut_rows(out, file, r.cuts(at, e), o.id)
    return True


def _text(r: Any, text: str) -> str:
    """The line with every label as this file writes it, and what it calls defined."""
    rec = (r.f.semantics.get("_program") or {}).get("values") or {}
    labels, t = _labels(r), terms(rec, {})
    if m := TEXT.match(text):
        letters, first = t.letters[m[1]]
        const = m[1].upper().removesuffix("_TEXT") + "_LETTERS"
        r.functions[FINDER] = Source(FIND)
        r.functions[const] = Source(f'.const {const} = "{letters}"')
        r.functions[m[1]] = Source(
            f".macro {m[1]}(text) {{ .for (var i = 0; i < text.size(); i++) "
            f"{{ .byte {FINDER}({const}, ${first:02X}, text.charAt(i)) }} }}"
        )
        return text
    for w in set(WORD.findall(text)) & set(t.functions):
        r.functions[w] = t.functions[w]
    return WORD.sub(lambda m: r.ref(labels[m[0]])[0] if m[0] in labels else m[0], text)

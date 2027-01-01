"""Music as the musician thought of it (`scales` and `tunes` of `_program.values`).

`scales`: a table of SID frequencies a semitone apart. Each entry is a note, found by its pitch, and
gets a constant with the number a tune calls it by (`NOTE_CS4`); the table itself says which
notes a line holds. `tunes`: a row of bytes a player reads event by event. An answer says how the
events look (`PLAY_*` then `note`), and every one of them is written from the bytes that are there:

    .byte PLAY_SAWTOOTH_48, NOTE_E4, PLAY_REST_48, 0, PLAY_PULSE_24, NOTE_B4

A field is `note`, `number`, `hex`, `address` (two bytes, low one first), `PREFIX_*` (a constant
that begins so) or one constant's name. The first event whose fields all fit is taken.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterator
from typing import Any

from rc64.ai.overview import Finding
from rc64.analyze.finish import generators
from rc64.analyze.util import hx, parse_hex

NAMES = ("C", "CS", "D", "DS", "E", "F", "FS", "G", "GS", "A", "AS", "B")
NEAR = 40.0  # cents: further off it is no note of the scale
MOST = 0.85  # of a scale's entries have to be that near
OCTAVE = 12
WIDE = 96  # of a line of events
PREFIX = re.compile(r"^[A-Z][A-Z0-9]*$")
FAMILY = re.compile(r"^[A-Z][A-Z0-9_]*_\*$")
CONSTANT = re.compile(r"^[A-Z][A-Z0-9_]*$")
PLAIN = ("note", "number", "hex", "address")
KINDS = ("music", "sound")
Line = tuple[int, int, str, str]  # start, end, statement, what is said behind it


class TuneError(ValueError):
    pass


def values(facts: Any) -> dict[str, Any]:
    rec = (facts.semantics.get("_program") or {}).get("values") or {}
    return rec if isinstance(rec, dict) else {}


# ---- scales --------------------------------------------------------------------------------------


def frequencies(read: Any, x: dict[str, Any]) -> list[int]:
    at, n = parse_hex(x["at"]), int(x["entries"])
    if x["high"] is None:
        return [read(at + 2 * i) | read(at + 2 * i + 1) << 8 for i in range(n)]
    return [read(at + i) | read(parse_hex(x["high"]) + i) << 8 for i in range(n)]


def pitches(freqs: list[int]) -> list[int | None]:
    """The semitone (0 is C0) of each frequency on the clock and tuning they fit best; None for one
    that is no note. Empty when they are no scale."""
    real = [f for f in freqs if f]
    best: tuple[float, list[int | None]] | None = None
    for _fn, info in generators.note_functions():
        table = info["values"]
        got: list[int | None] = []
        off = 0.0
        for f in freqs:
            near = (
                [(abs(1200 * math.log2(f / t)), i) for i, t in enumerate(table) if t] if f else []
            )
            cents, i = min(near, default=(NEAR + 1, 0))
            got.append(i if cents <= NEAR else None)
            off += min(cents, NEAR) if f else 0
        if real and sum(i is not None for i in got) >= MOST * len(real):
            mean = off / len(real)
            if best is None or mean < best[0]:
                best = mean, got
    return best[1] if best else []


def said(i: int) -> str:
    return f"{NAMES[i % OCTAVE]}{i // OCTAVE}".replace("S", "#")


def notes(read: Any, x: dict[str, Any]) -> dict[str, int]:
    """The name of each note and the number a tune calls it by."""
    out: dict[str, int] = {}
    for i, p in enumerate(pitches(frequencies(read, x))):
        v = int(x["first"]) + i * int(x["step"])
        if p is not None and 0 <= v <= 0xFF:
            out.setdefault(f"{x['prefix']}_{NAMES[p % OCTAVE]}{p // OCTAVE}", v)
    return out


def constants(facts: Any) -> Iterator[tuple[str, dict[str, int]]]:
    for x in values(facts).get("scales") or []:
        got = notes(facts.image.read, x)
        sharp = next((n.split("_")[1] for n in got if "S" in n.split("_")[1]), None)
        yield x["what"] + (f" ({sharp} is {sharp.replace('S', '#')})" if sharp else ""), got


def _columns(x: dict[str, Any]) -> list[tuple[int, int, str]]:
    """The parts of a scale's table: where each begins, bytes of an entry, what is in front."""
    if x["high"] is None:
        return [(parse_hex(x["at"]), 2, "")]
    return [(parse_hex(x["at"]), 1, "<"), (parse_hex(x["high"]), 1, ">")]


def scale_lines(read: Any, x: dict[str, Any], breaks: set[int]) -> list[list[Line]]:
    """The lines of each part of a scale's table, an octave to a line."""
    freqs = frequencies(read, x)
    at = pitches(freqs)
    out = []
    for start, size, half in _columns(x):
        cuts = [i for i in range(len(freqs)) if i % OCTAVE == 0 or start + i * size in breaks]
        part = []
        for i, j in zip(cuts, [*cuts[1:], len(freqs)], strict=True):
            named = [p for p in at[i:j] if p is not None]
            ends = list(dict.fromkeys(said(p) for p in (*named[:1], *named[-1:])))
            span = " to ".join(ends)
            text = ", ".join(f"{half}{f}" for f in freqs[i:j])
            part.append((start + i * size, start + j * size,
                         f"{'.byte' if half else '.word'} {text}", span))  # fmt: skip
        out.append(part)
    return out


# ---- tunes ---------------------------------------------------------------------------------------


def words(rec: dict[str, Any]) -> set[str]:
    """The constants the tunes may use (for the source to define)."""
    fields = {f for t in rec.get("tunes") or [] for e in t["events"] for f in (e["first"],
              *e["then"])}  # fmt: skip
    every = {n["name"] for g in rec.get("groups") or [] for n in g["names"]}
    return {n for n in every if n in fields
            or any(FAMILY.match(f) and n.startswith(f[:-1]) for f in fields)}  # fmt: skip


def _by_value(names: dict[str, int], prefix: str) -> dict[int, str]:
    out: dict[int, str] = {}
    for n, v in names.items():
        if n.startswith(prefix) and CONSTANT.match(n):
            out.setdefault(v, n)
    return out


class Reader:
    """Reads the events of one tune."""

    def __init__(self, read: Any, tune: dict[str, Any], names: dict[str, int],
                 scale: dict[str, int], places: dict[int, str]) -> None:  # fmt: skip
        self.read, self.tune, self.names, self.places = read, tune, names, places
        self.notes = {v: n for n, v in scale.items()}
        self.families: dict[str, dict[int, str]] = {}

    def _field(self, f: str, a: int) -> tuple[int, str] | None:
        """The bytes field `f` takes at `a` and how it is written; None when it does not fit."""
        v = self.read(a)
        if f == "number":
            return 1, str(v)
        if f == "hex":
            return 1, f"${v:02X}"
        if f == "note":
            return (1, self.notes[v]) if v in self.notes else None
        if f == "address":
            name = self.places.get(v | self.read(a + 1) << 8)
            return (2, f"<{name}, >{name}") if name else None
        if not f.endswith("*"):
            return (1, f) if self.names.get(f) == v else None
        if f not in self.families:
            self.families[f] = _by_value(self.names, f[:-1])
        return (1, self.families[f][v]) if v in self.families[f] else None

    def event(self, a: int) -> tuple[int, str]:
        v = self.read(a)
        for e in self.tune["events"]:
            if not (e["low"] or 0) <= v <= (0xFF if e["high"] is None else e["high"]):
                continue
            at, got = a, []
            for f in (e["first"], *e["then"]):
                one = self._field(f, at)
                if one is None:
                    break
                at += one[0]
                got.append(one[1])
            else:
                return at, ", ".join(got)
        raise TuneError(f"{hx(a)} holds {v}: none of the events fits it and what is behind it")

    def lines(self, breaks: set[int]) -> list[Line]:
        """The whole tune; a line begins at each of `breaks`."""
        a, end = parse_hex(self.tune["from"]), parse_hex(self.tune["to"]) + 1
        out: list[Line] = []
        line: list[str] = []
        start = a
        while a < end:
            b, text = self.event(a)
            if b > end:
                raise TuneError(f"the event at {hx(a)} runs past {self.tune['to']}")
            if inside := next((x for x in range(a + 1, b) if x in breaks), None):
                raise TuneError(f"{hx(inside)} has a name and lies within the event at {hx(a)}")
            if line and (a in breaks or sum(len(x) + 2 for x in line) + len(text) > WIDE - 6):
                out.append((start, a, ".byte " + ", ".join(line), ""))
                line, start = [], a
            line.append(text)
            a = b
        if line:
            out.append((start, end, ".byte " + ", ".join(line), ""))
        return out


def over(facts: Any, s: int, e: int, names: dict[str, int], places: dict[int, str],
         breaks: set[int]) -> Iterator[list[Line]]:  # fmt: skip
    """The lines of the scales and tunes that lie in [s, e). What does not fit by now (a name
    another thing has) stays as it is."""
    rec, read = values(facts), facts.image.read
    for x in rec.get("scales") or []:
        if formulas(facts, parse_hex(x["at"])):
            continue
        for part in scale_lines(read, x, breaks):
            if s <= part[0][0] and part[-1][1] <= e and _free(part, breaks):
                yield part
    scales = {x["at"]: x for x in rec.get("scales") or []}
    for t in rec.get("tunes") or []:
        if not parse_hex(t["from"]) < e or not parse_hex(t["to"]) >= s:
            continue
        known = {n: v for n, v in notes(read, scales[t["scale"]]).items() if names.get(n) == v} \
            if t["scale"] in scales else {}  # fmt: skip
        try:
            got = Reader(read, t, names, known, places).lines(breaks | {s, e})
        except TuneError:
            continue
        if part := [x for x in got if s <= x[0] < e]:
            yield part


def _free(part: list[Line], breaks: set[int]) -> bool:
    starts = {x[0] for x in part}
    return not any(part[0][0] < b < part[-1][1] and b not in starts for b in breaks)


def formulas(facts: Any, at: int) -> bool:
    """The table is written as a loop over the notes already: that says more than its numbers."""
    from rc64.render import fills  # noqa: PLC0415

    placed = fills.placed(facts)
    return any(o.id in placed and parse_hex(o.data["start"]) == at for o in facts.of("object"))


# ---- the question and the checks -----------------------------------------------------------------


def asked(facts: Any, held: dict[int, tuple[int, str]]) -> dict[int, tuple[int, str]]:
    """The tables of plain numbers that are music, or a list of its notes."""
    from rc64.render import settled  # noqa: PLC0415

    out = {}
    for o in facts.of("object"):
        s = parse_hex(o.data["start"])
        if s in held and (
            settled.kind(facts.semantics, o.id, None) in KINDS
            or held[s][1].rpartition(".")[2].startswith("snd__")
            or _rising(facts.image.read, s, held[s][0])
        ):
            out[s] = held[s]
    return out


def _rising(read: Any, s: int, e: int) -> bool:
    n = (e - s) // 2
    if n < OCTAVE:
        return False
    freqs = frequencies(read, {"at": hx(s), "high": None, "entries": n})
    got = [p for p in pitches(freqs) if p is not None]
    return len(set(got)) > OCTAVE // 2 and got == sorted(got)


def question(d: Any) -> list[str]:
    if not d.tunes:
        return []
    return ["", f"## Music written as plain numbers ({len(d.tunes)}): say in `scales` which table "
            "holds the notes and in `tunes` how the events of each tune read",
            "",
            *(f"- {hx(a)}-{hx(e - 1)} {n}" for a, (e, n) in sorted(d.tunes.items()))]  # fmt: skip


def missing(answer: dict[str, Any], d: Any) -> list[int]:
    """The music that an answer from before it was asked about left as numbers."""
    if "tunes" in answer:
        return []
    kept = {parse_hex(a) for k in answer["kept"] for a in k["at"] if a.startswith("$")}
    return sorted(kept & set(d.tunes))


def reopened(answer: dict[str, Any], d: Any, music: list[int]) -> dict[str, Any]:
    """The answer without what it says of these tables (their labels stay)."""
    left = {hx(a) for a in music}
    spans = [range(a, d.tunes[a][0]) for a in music]
    return {
        **answer,
        "kept": [{**k, "at": at} for k in answer["kept"]
                 if (at := [a for a in k["at"] if a not in left])],
        "tables": [t for t in answer["tables"] if not any(parse_hex(t["at"]) in s for s in spans)],
    }  # fmt: skip


def _spans(x: dict[str, Any]) -> list[range]:
    return [range(at, at + int(x["entries"]) * size) for at, size, _half in _columns(x)]


def check(answer: dict[str, Any], d: Any, names: dict[str, int], taken: set[str],
          seen: dict[int, str]) -> list[Finding]:  # fmt: skip
    out: list[Finding] = []
    read, loaded = d.facts.image.read, d.facts.image.loaded
    places = {a: n for n, a in d.places.items()}
    places |= {parse_hex(x["at"]): x["name"] for x in answer["labels"] if x["at"][:1] == "$"}
    breaks = set(places)

    def plain(span: range, where: str) -> bool:
        if not span or any(not loaded(a) or a not in d.data for a in span):
            out.append(Finding("no_number", where, f"{hx(span.start)}: not all of it is written "
                               "as plain bytes"))  # fmt: skip
            return False
        for a in span:
            if seen.setdefault(a, where) != where:
                out.append(Finding("twice", where, f"{hx(a)} is in {seen[a]} already"))
                return False
        return True

    scales: dict[str, dict[str, int]] = {}
    for i, x in enumerate(answer["scales"]):
        where = f"scales[{i}]"
        if not all(re.fullmatch(r"\$[0-9A-F]{4}", a) for a in (x["at"], x["high"] or x["at"])):
            out.append(Finding("no_number", where, "`at` and `high` are addresses like $A059"))
            continue
        if not PREFIX.match(x["prefix"]) or not x["what"].strip() or "\n" in x["what"]:
            out.append(Finding("name", where, "`prefix` is one word such as NOTE, `what` one line"))
            continue
        if not 1 <= x["step"] <= 4 or not OCTAVE // 2 <= x["entries"] <= 128:  # noqa: PLR2004
            out.append(Finding("value", where, "`step` is 1 to 4, `entries` 6 to 128"))
            continue
        if not formulas(d.facts, parse_hex(x["at"])) and not all(
            [plain(s, where) for s in _spans(x)]
        ):
            continue
        got = notes(read, x)
        if not got:
            out.append(Finding("wrong_value", where, f"{x['at']}: these are no frequencies a "
                               "semitone apart"))  # fmt: skip
        if both := sorted(set(got) & (taken | {n for s in scales.values() for n in s})):
            out.append(Finding("name_taken", where, f"{both[0]}: choose another `prefix`"))
        scales[x["at"]] = got
    for i, t in enumerate(answer["tunes"]):
        where = f"tunes[{i}]"
        if not all(re.fullmatch(r"\$[0-9A-F]{4}", t[k]) for k in ("from", "to")):
            out.append(Finding("no_number", where, "`from` and `to` are addresses like $A059"))
            continue
        fields = {f for e in t["events"] for f in (e["first"], *e["then"])}
        if t["scale"] is None and "note" in fields or t["scale"] not in {None, *scales}:
            out.append(Finding("no_number", where, "`scale` is the `at` of one of your `scales`"))
            continue
        if bad := sorted(f for f in fields if f not in PLAIN and f not in names
                         and not (FAMILY.match(f) and _by_value(names, f[:-1]))):  # fmt: skip
            out.append(Finding("name", where, f"{bad[0]}: a field is note, number, hex, address, "
                               "a constant, or PREFIX_* for those that begin so"))  # fmt: skip
            continue
        if not plain(range(parse_hex(t["from"]), parse_hex(t["to"]) + 1), where):
            continue
        try:
            Reader(read, t, names, scales.get(t["scale"] or "", {}), places).lines(breaks)
        except TuneError as exc:
            out.append(Finding("wrong_value", where, str(exc)))
    return out

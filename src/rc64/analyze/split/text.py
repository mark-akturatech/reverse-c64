"""The `split_text` pass: text regions as strings whose rows round-trip through `.text`.

A text region is a run of bytes a sink says are printed (`CHROUT`, `STROUT`: PETSCII) or
written to the screen as characters (screen codes), else a detector's text candidate. Inside
it every string a table entry, a terminator-bounded accessor or an inline argument names is a
piece; strings nothing names on their own are rows of their neighbours. A row is `text` only
when its bytes are exactly what KickAssembler's `.text` writes under the row's encoding (the
KB table `kick_encodings`); control codes, terminators and bytes with no exact character are
`hex` rows that say what they are.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from rc64 import encodings
from rc64.analyze.base import RunContext, StoreView
from rc64.analyze.data.vic import configs
from rc64.analyze.split.common import (
    Region,
    Row,
    Splitter,
    authority_of,
    hex_rows,
    regions,
    row,
    span,
    splitter_types,
)
from rc64.analyze.util import hx, image, parse_hex
from rc64.store.records import Record

SCREEN_MAX = 1000  # a whole screen image is `split_screen`'s, not text
TABLE_MIN = 3  # consecutive terminated strings that make a string table


@dataclass
class Mark:
    """A string start something names, and how."""

    basis: str  # pointer_entry, accessor_base
    by: set[str] = field(default_factory=set)
    tables: set[str] = field(default_factory=set)


def is_text_screen(view: StoreView, sink: Record) -> bool:
    """A screen sink that holds strings, not a screen image: smaller than a screen, written by
    code (not merely where the VIC looks), and read up to a terminator or mostly letters."""
    s, e = span(sink)
    if sink.data["kind"] != "screen_data" or e - s >= SCREEN_MAX:
        return False
    if not {"flow", "copy"} & set(sink.data["evidence"]):
        return False
    for i in sink.supports:
        a = view.get(i) if i.startswith("acc:") else None
        if a is not None and a.data.get("size_evidence") == "terminator":
            return True
    lettered = sum(
        min(e, ce) - max(s, cs)
        for cs, ce in (span(c) for c in view.of("cand") if c.data["kind"] == "screen_text")
        if cs < e and s < ce
    )
    return 2 * lettered >= e - s


def string_rows(data: bytes, encoding: str, terminated: bool) -> list[Row]:
    """One string as rows: `text` runs, a `hex` row per control code, `hex` rows for bytes
    with no exact character, and the terminator on its own."""
    body = data[:-1] if terminated else data
    petscii = encoding.startswith("petscii")
    out: list[Row] = []
    i = 0
    while i < len(body):
        j = i
        while j < len(body) and encodings.char(body[j], encoding) is not None:
            j += 1
        if j > i:
            out.append(row(j - i, 1, "text", encoding=encoding))
            i = j
            continue
        name = encodings.control(body[i]) if petscii else None
        if name is not None:
            out.append(row(1, 1, "hex", comment=name))
            i += 1
            continue
        while (
            j < len(body)
            and encodings.char(body[j], encoding) is None
            and not (petscii and encodings.control(body[j]))
        ):
            j += 1
        out += hex_rows(j - i)
        i = j
    if terminated:
        out.append(row(1, 1, "hex", comment="terminator"))
    return out


def guess(kind: str, data: bytes) -> str:
    """A candidate's encoding: its family (`text`: PETSCII, else screen codes), and mixed case
    when it holds the second set of letters (`$C1-$DA` in PETSCII, `$41-$5A` beside `$01-$1A`
    in screen codes). Also the `text_values` pass's guess for a text object."""
    if kind == "text":
        return "petscii_mixed" if any(0xC1 <= b <= 0xDA for b in data) else "petscii_upper"
    both = any(0x41 <= b <= 0x5A for b in data) and any(0x01 <= b <= 0x1A for b in data)
    return "screencode_mixed" if both else "screencode_upper"


class SplitText(Splitter):
    name = "split_text"
    family = "text"
    needs = frozenset({"accessor", "cand", "sink", "vic_layout_fact"})
    uses = frozenset({"dispatch_table", "inline_arg_bytes", "ins", "pointer", "xref"})
    produces = splitter_types("text")

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        self.view = view
        self.img = image(view)
        self.lower = self._lower_case()
        marks, terms = self._marks()
        hard = regions(view, ["text"])
        screens = [s for s in view.of("sink") if is_text_screen(view, s)]
        hard += self._screen_regions(screens)
        taken = [(g.start, g.end) for g in hard]
        soft = [
            g
            for g in regions(view, [], ["text", "screen_text"])
            if not any(s < g.end and g.start < e for s, e in taken)
        ]
        for g in sorted(hard, key=lambda g: g.start):
            petscii = g.kind == "text"
            case = "mixed" if self.lower or (petscii and self._has(g, 0x0E)) else "upper"
            enc = ("petscii_" if petscii else "screencode_") + case
            yield from self._region(g, enc, "sink", marks, terms, g.authority)
        for g in soft:
            yield from self._region(g, self._guess(g), "candidate", marks, terms, "inferred")
        taken += [(g.start, g.end) for g in soft]
        for r in sorted(view.of("inline_arg_bytes"), key=lambda r: span(r)):
            s, e = span(r)
            fits = self._inline(s, e)
            if fits is not None and not any(a < e and s < b for a, b in taken):
                g = Region(s, e, "inline_args", [r])
                yield from self._region(g, fits, "candidate", marks, terms, "inferred")

    # evidence --------------------------------------------------------------------------------

    def _lower_case(self) -> bool:
        """The program shows the ROM's lower-case set (`$D018` character base `$1800`)."""
        return any(c.charset_is_rom() and c.charset & 0x3FFF == 0x1800 for c in configs(self.view))

    def _has(self, g: Region, byte: int) -> bool:
        return any(self.img.read(a) == byte for a in range(g.start, g.end))

    def _guess(self, g: Region) -> str:
        return guess(g.kind, bytes(self.img.read(a) for a in range(g.start, g.end)))

    def _inline(self, s: int, e: int) -> str | None:
        """The encoding under which the bytes after a call are all letters, digits and
        spaces (less a closing zero), when there is one; the first that fits is the guess."""
        data = bytes(self.img.read(a) for a in range(s, e))
        body = data[:-1] if data and data[-1] == 0 else data
        if len(body) < 2:
            return None
        for enc in ("screencode_upper", "petscii_upper", "screencode_mixed", "petscii_mixed"):
            text = encodings.decode(body, enc)
            if text is not None and all(ch.isalnum() or ch == " " for ch in text):
                return enc
        return None

    def _marks(self) -> tuple[dict[int, Mark], dict[int, str]]:
        """String starts with a reference of their own, and each string's terminator."""
        marks: dict[int, Mark] = {}
        terms: dict[int, str] = {}
        modes = {x.data["site"]: x.data["mode"] for x in self.view.of("xref")}
        for a in self.view.of("accessor"):
            if a.data.get("size_evidence") != "terminator":
                continue
            s, _ = span(a)
            through = any(modes.get(site) == "izy" for site in a.data["sites"])
            m = marks.setdefault(s, Mark("pointer_entry" if through else "accessor_base"))
            if through:
                m.basis = "pointer_entry"
            m.by.add(a.id)
            m.tables |= set(a.data.get("tables", []))
            if a.data.get("terminator"):
                terms[s] = a.data["terminator"]
        for r in self.view.of("inline_arg_bytes"):
            s, _ = span(r)
            marks.setdefault(s, Mark("accessor_base")).by.add(r.id)
        return marks, terms

    def _screen_regions(self, sinks: list[Record]) -> list[Region]:
        out: list[Region] = []
        for s in sorted(sinks, key=lambda r: (span(r), r.id)):
            a, b = span(s)
            if out and a <= out[-1].end:
                out[-1].end = max(out[-1].end, b)
                out[-1].sources.append(s)
            else:
                out.append(Region(a, b, "screen_data", [s]))
        return out

    # records ---------------------------------------------------------------------------------

    def _region(
        self,
        g: Region,
        enc: str,
        basis: str,
        marks: dict[int, Mark],
        terms: dict[int, str],
        auth: str,
    ) -> Iterable[Record]:
        inside = sorted(a for a in marks if g.start <= a < g.end)
        named = {terms[a] for a in inside if a in terms}
        term: int | None = None
        if len(named) == 1 and next(iter(named)) != "bit7":
            term = parse_hex(next(iter(named)))
        elif not named and self.img.read(g.end - 1) == 0:
            term = 0  # a printed or guessed string that ends in zero: zero-terminated
        cuts = {g.start, *inside}
        strings: list[tuple[int, int, bool]] = []
        a = g.start
        while a < g.end:
            e = a + 1
            done = False
            while e < g.end and e not in cuts:
                if term is not None and self.img.read(e - 1) == term:
                    done = True
                    break
                e += 1
            if not done and term is not None and self.img.read(e - 1) == term:
                done = True
            strings.append((a, e, done))
            a = e
        rows: list[Row] = []
        for s, e, done in strings:
            rows += string_rows(bytes(self.img.read(x) for x in range(s, e)), enc, done)
        cites = {*g.ids, *(i for a in inside for i in marks[a].by)}
        auth = authority_of(self.view, cites, auth)
        yield self.split(
            g.start,
            g.end,
            g.kind,
            rows,
            auth,
            cites,
            self._tables(strings, marks),
            None,
            encoding=enc,
            encoding_basis=basis,
            strings=len(strings),
            terminator=None if term is None else f"${term:02X}",
        )
        for s, e, _ in strings:
            m = marks.get(s)
            if m is None:
                continue
            by = {*m.by, *m.tables, *(r.id for r in g.sources if span(r)[0] < e and s < span(r)[1])}
            yield self.piece(s, e, g.kind, m.basis, authority_of(self.view, by, auth), by)

    @staticmethod
    def _tables(strings: list[tuple[int, int, bool]], marks: dict[int, Mark]) -> list[dict]:  # type: ignore[type-arg]
        """Three or more terminated strings in a row are one string table."""
        out: list[dict] = []  # type: ignore[type-arg]
        run: list[tuple[int, int, bool]] = []
        for s in [*strings, None]:
            if s is not None and s[2]:
                run.append(s)
                continue
            if len(run) >= TABLE_MIN:
                by: set[str] = set()
                for a, _, _ in run:
                    if a in marks:
                        by |= marks[a].tables or marks[a].by
                out.append({"start": hx(run[0][0]), "end": hx(run[-1][1]), "by": sorted(by)})
            run = []
        return out

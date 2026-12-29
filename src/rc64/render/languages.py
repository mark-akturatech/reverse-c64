"""Data that is a small language, written in it: the streams of a
`stream_language` record as calls of one macro per command, its sequences and address tables as
`.word` lists of labels.

`run` works on the rendered rows, before unused labels go: the rows a language explains keep their
orig text and give way, in the readable tree, to the new ones. Every line is evaluated against the
image first; `repeat_proof` then assembles the tree, and `undo` puts the bytes back when that
fails. The definitions go to `src/const.asm`.
"""

from __future__ import annotations

import itertools
from collections import Counter
from typing import Any

from rc64 import kickexpr
from rc64.analyze.util import hx, parse_hex
from rc64.render import byte_rows, homes, language_names, prose
from rc64.render.language_names import WAVES, Command, Language
from rc64.render.output import WORD, Output, Row
from rc64.render.tree import PlanError

WIDTH = 100  # of a line of commands
WORDS = 4  # addresses on a line


def _bytes(row: Row) -> bool:
    return (row.text or "").strip().startswith((".byte", ".word", ".fill", ".text"))


def of(r: Any) -> Languages | None:
    """The program's languages, their streams labelled; None when it has none."""
    langs = language_names.usable(r.f)
    if not langs:
        return None
    got = Languages(r, langs)
    got.name_starts()
    return got


def constants(r: Any) -> None:
    if r.languages is not None:
        r.languages.constants()


def run(r: Any, out: Output) -> None:
    if r.languages is not None:
        r.languages.run(out)
        out.languages = r.languages


class Languages:
    def __init__(self, r: Any, langs: list[Language]) -> None:
        self.r = r
        self.labels: dict[int, str] = {}  # the labels given here
        self.waves = not self._names() & set(WAVES.values())
        self.langs: list[Language] = []
        for g in langs:
            macros = {c.name for c in g.commands}
            if macros & self._names():
                continue  # (a label of the program has a command's name)
            if {language_names.note_name(i) for i in g.scale} & self._names():
                g.notes, g.scale = {}, {}
            self.langs.append(g)
        self.used_notes: dict[str, int] = {}
        self.used_waves: set[int] = set()
        self.called: set[str] = set()  # the macros the source uses
        self.lines = 0
        self.heads: dict[int, list[str]] = {}  # the comment above a label within a stretch
        self.idle: set[int] = set()  # labels nothing names
        self.new: set[int] = set()  # the rows written here
        self.gone: dict[int, tuple[Row, str | None]] = {}  # the rows they replace

    def _names(self) -> set[str]:
        return {*self.r.named.values(), *self.r.labels.values()}

    # ---- labels -------------------------------------------------------------------------------

    def name_starts(self) -> None:
        """A label for every stream, sequence and address table that has none."""
        r = self.r
        taken = self._names()
        for g in self.langs:
            role = "snd__" if g.sound else "data__"
            groups = ((g.streams, f"{role}{g.kind}_pattern" if g.sound else f"{role}{g.kind}"),
                      (g.lists, f"{role}{g.kind}_sequence"),
                      (g.tables, f"data__{g.kind}_addr_list"))  # fmt: skip
            for spans, stem in groups:
                for n, (s, _e) in enumerate(spans, 1):
                    name = f"{stem}_{n}" if len(spans) > 1 else stem
                    if s in r.named or name in taken:
                        continue
                    self.labels[s] = r.named[s] = r.labels[s] = name
                    r.internal.add(s)
                    r.tiers[s] = "auto"
            for _s, e in g.spans():  # (what code reads behind a table is not in the table)
                o = r.obj_at(e)
                if e not in r.named and o is not None and o.data["class"] == "unknown":
                    r.named[e] = r.labels[e] = f"u_{e:04x}"
                    r.internal.add(e)
                    r.tiers[e] = "auto"
        r.label_addrs = sorted(r.named)

    # ---- constants ----------------------------------------------------------------------------

    def constants(self) -> None:
        """A constant for each command byte that has none, also where the player compares it."""
        c = self.r.constants
        sets = {t: x for x in self.r.f.of("index_set") for t in x.data.get("command_tables") or []}
        for g in self.langs:
            new = []
            for cmd in g.commands:
                if cmd.value is None or (cmd.const and c.values.get(cmd.const) == cmd.value):
                    continue
                name = cmd.const or f"{g.kind}_{cmd.name.removeprefix(g.kind + '_')}".upper()
                if c.values.get(name, cmd.value) != cmd.value or name in self._names():
                    cmd.const = ""
                    continue
                cmd.const = name
                c.values[name] = cmd.value
                new.append((name, f"${cmd.value:02X}", cmd.value))
                for m in sets[g.data["table"]].data["members"] if g.data["table"] in sets else []:
                    if m["how"] == "compare" and m["value"] == cmd.value:
                        c.at.setdefault(parse_hex(m["site"]), name)
            self._block(g, new)
        done = set(c.at)
        c.wanted = [w for w in c.wanted if not {parse_hex(a) for a in w["sites"]} <= done]

    def _block(self, g: Language, new: list[tuple[str, str, int]]) -> None:
        c = self.r.constants
        mine = {cmd.const for cmd in g.commands}
        for _what, defs in c.blocks:
            if mine & {d[0] for d in defs}:
                defs += new
                defs.sort(key=lambda d: d[2])
                return
        if new:
            c.blocks.append((f"{g.kind} command values", sorted(new, key=lambda d: d[2])))

    def definitions(self) -> list[str]:
        """The lines for `src/const.asm`."""
        out: list[str] = []
        if self.used_waves:
            out += ["", "// the control register of a voice"]
            out += [f".const {WAVES[b]} = ${b:02X}" for b in sorted(self.used_waves)]
        if self.used_notes:
            say = {g.tuning for g in self.langs if g.scale}
            out += ["", f"// note frequencies, {' and '.join(sorted(say))}"]
            out += [f".const {n} = ${v:04X}" for n, v in
                    sorted(self.used_notes.items(), key=lambda x: x[1])]  # fmt: skip
        for g in self.langs:
            macros = [c for c in g.commands if c.name in self.called]
            if not macros:
                continue
            reader = self.r.homes.names(None).get(self._reader(g))
            by = f", as {reader} reads them" if reader else ""
            out += ["", f"// the commands of the {g.kind} data{by}"]
            for c in macros:
                out += language_names.macro(g, c)
        return out

    def _reader(self, g: Language) -> int:
        site = parse_hex(g.data["table"].split(":")[1])
        return max((e for e in self.r.entries if e <= site), default=-1)

    # ---- rows ---------------------------------------------------------------------------------

    def run(self, out: Output) -> None:
        spans: dict[int, tuple[int, Language, str]] = {}
        for g in self.langs:
            for kind in ("streams", "lists", "tables"):
                for s, e in getattr(g, kind):
                    spans[s] = (e, g, kind)
        if not spans:
            return
        words: Counter[str] = Counter()
        for row in (x for rows in out.rows.values() for x in rows):
            words.update(WORD.findall(row.text or ""))
        # (a label of a tool that nothing names is dropped later: it need not cut a line)
        keep = self.r.keep()
        self.idle = {a for a, n in self.r.named.items()
                     if words[n] < 2 and a not in keep}  # fmt: skip
        for file, rows in out.rows.items():
            if any(row.span and a < row.span[1] and row.span[0] < v[0]
                   for row in rows for a, v in spans.items()):  # fmt: skip
                self._file(file, rows, spans)

    def _file(self, file: str, rows: list[Row], every: dict[int, Any]) -> None:
        """A stretch is written where its first row stands, when this file has all its bytes."""
        self.r.cur = homes.module_of_file(file)
        have = {a for row in rows if row.span and _bytes(row) for a in range(*row.span[:2])}
        spans = {s: v for s, v in every.items() if have.issuperset(range(s, v[0]))}
        for i, row in enumerate(rows):
            if row.label and not row.span and any(s < row.label[0] < v[0]
                                                  for s, v in spans.items()):  # fmt: skip
                self._inner(rows, i)
        new: list[Row] = []
        for row in rows:
            new.append(row)
            hit = sorted(a for a, v in spans.items()
                         if row.span and a < row.span[1] and row.span[0] < v[0])  # fmt: skip
            if not hit or row.span is None or not _bytes(row):
                continue
            s, e, obj = row.span
            self._hide(row)
            for a in hit:
                if s < a:
                    new += self._plain(s, a, obj, row.said)
                if a >= s:
                    end, g, kind = spans[a]
                    new += self._write(a, end, g, kind, obj)
                s = max(s, spans[a][0])
            if s < e:
                new += self._plain(s, e, obj, row.said)
        rows[:] = new
        self.r.cur = None

    def _inner(self, rows: list[Row], i: int) -> None:
        """The label at row `i` lies within a stretch: it goes, with the comment above it, to the
        command that holds its byte."""
        label = rows[i].label
        assert label is not None
        head: list[str] = []
        j = i - 1
        while j >= 0 and rows[j].span is None and rows[j].label is None and (
            rows[j].text is None or not (rows[j].text or "").strip()
            or (rows[j].text or "").startswith("//")
        ):  # fmt: skip
            if (text := rows[j].text) is not None:
                head.insert(0, text)
                self._hide(rows[j])
            j -= 1
        self.heads[label[0]] = head
        self._hide(rows[i])

    def _hide(self, row: Row) -> None:
        self.gone[id(row)] = (row, row.text)
        row.text = None

    def _row(self, text: str, span: tuple[int, int, str | None] | None = None,
             label: tuple[int, str] | None = None) -> Row:  # fmt: skip
        row = Row(text, None, span, label)
        self.new.add(id(row))
        self.lines += 1
        return row

    def _label(self, a: int, where: str = "") -> list[Row]:
        """The label at `a` with the comment it had; `where`: it is inside a command."""
        name = self.r.named[a]
        head = [self._row(t) for t in self.heads.get(a, [])]
        return [*head, self._row(f".label {name} = {where}" if where else f"{name}:",
                                 None, (a, name))]  # fmt: skip

    def _plain(self, s: int, e: int, obj: str | None, said: str | None) -> list[Row]:
        out = []
        for a, b, text in byte_rows.split(self.r.img.read, s, e):
            head = prose.left(text)
            out.append(self._row(f"{head} {said}" if said else f"{prose.INDENT}{text}",
                                 (a, b, obj)))  # fmt: skip
        return out

    def _write(self, s: int, e: int, g: Language, kind: str, obj: str | None) -> list[Row]:
        if kind != "streams":
            return self._words(s, e, obj)
        out: list[Row] = []
        line: list[str] = []
        first = s
        inner = {a for a in self.r.named if s < a < e} - self.idle

        def flush(end: int) -> None:
            nonlocal line, first
            if line:
                out.append(self._row(prose.INDENT + "; ".join(line), (first, end, obj)))
            line, first = [], end

        base = self.r.named.get(s)
        calls = [(a, c, self._call(g, c, a, s)) for a, c in g.decode(self.r.img.read, s, e)]
        lead = False  # the command before ends its line
        for n, (a, c, text) in enumerate(calls):
            held = sorted(x for x in inner if a < x < a + 1 + c.args)
            after = itertools.takewhile(lambda x: x[1].joins, calls[n + 1 :])
            block = [*line, text, *(x[2] for x in after)]
            wide = len(prose.INDENT + "; ".join(block)) > WIDTH and not (c.joins and line)
            if a in inner or held or c.leads or lead or wide:
                flush(a)
            if a in inner:
                out += self._label(a)
            for x in held:
                out += self._label(x, f"{base} + {x - s}" if base else hx(x))
            line.append(text)
            lead = c.effect != "plain" or len(c.params) > 2
        flush(e)
        return out

    def _call(self, g: Language, c: Command, a: int, s: int) -> str:
        raw = bytes(self.r.img.read(a + k) for k in range(1 + c.args))
        names = self.r.names()
        args = []
        for p in c.params:
            v = p.value(raw)
            text = language_names.argument(g, p, v, self.waves, names.get)
            if text is None:
                text = f"${v:04X}"
            self._check(g, p, text, v, a)
            args.append(text)
        self.called.add(c.name)
        return f"{c.name}({', '.join(args)})"

    def _check(self, g: Language, p: Any, text: str, v: int, a: int) -> None:
        """The argument, evaluated with the constants it names, is the bytes in the image."""
        if p.role == "target":
            return  # (a label; the proof assembles it)
        known: dict[str, int] = {}
        if p.role == "frequency" and v in g.notes:
            i = g.notes[v]
            known = {language_names.note_name(i): g.scale[i]}
            self.used_notes |= known
        if p.role == "control" and self.waves:
            bits = {b for b in WAVES if v & b}
            self.used_waves |= bits
            known = {WAVES[b]: b for b in bits}
        got = 0
        for part in text.split(" | "):
            got |= round(kickexpr.evaluate(part, 0, known)[0])
        if got != v:
            raise PlanError(f"{hx(a)}: {text} is {got}, the image has {v}")

    def _words(self, s: int, e: int, obj: str | None) -> list[Row]:
        out: list[Row] = []
        names, read = self.r.names(), self.r.img.read
        inner = {a for a in self.r.named if s < a < e} - self.idle
        cuts = sorted({s, e, *(a for a in inner if (a - s) % 2 == 0)})
        odd = sorted(a for a in inner if (a - s) % 2)
        base = self.r.named.get(s)
        for a in odd:
            out += self._label(a, f"{base} + {a - s}" if base else hx(a))
        for x, y in zip(cuts, cuts[1:], strict=False):
            if x > s:
                out += self._label(x)
            for a in range(x, y, 2 * WORDS):
                b = min(a + 2 * WORDS, y)
                vals = [read(k) | read(k + 1) << 8 for k in range(a, b, 2)]
                text = ", ".join(names.get(v, f"${v:04X}") for v in vals)
                out.append(self._row(f"{prose.INDENT}.word {text}", (a, b, obj)))
        return out

    # ---- the proof ----------------------------------------------------------------------------

    def undo(self, files: list[dict[str, list[Row]]]) -> None:
        """The bytes as they were, in every set of rows given."""
        for rows in [r for f in files for r in f.values()]:
            rows[:] = [x for x in rows if id(x) not in self.new]
        for row, text in self.gone.values():
            row.text = text
        self.new, self.gone, self.lines = set(), {}, 0

    def report(self) -> list[str]:
        if not self.lines:
            return []
        kinds = ", ".join(
            f"{g.kind} ({len(g.streams)} streams, {sum(e - s for s, e in g.streams)} bytes)"
            for g in self.langs
        )
        return [f"data written as commands: {kinds}"]

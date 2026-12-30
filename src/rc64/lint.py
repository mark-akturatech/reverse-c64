"""`rc64 lint`: faults a reader of the rendered source would see.

It reads the files the renderer wrote (`main.asm`, `src/`, `unprocessed/`) beside the facts and the
semantics, and reports, per finding, file, line, code and text. It refuses nothing and knows no
exceptions: a name no pass was asked for yet is no finding, a name a pass gave and the source does
not show is. The codes:

- `tool_name_answered`: a tool's name in the source for something an answer or the KB has named;
- `raw_address`: an operand or a comment writes as a number an address the KB or a label names;
- `prose_name`: a comment uses a name nothing in the source has;
- `note_doubled`: a tool note on (or above) a line the analyst commented;
- `entry_name`: a field of a record array named after one of its entries;
- `io_not_named`: an access to `$D000-$DFFF` that neither names its register nor has evidence that
  I/O is banked out there;
- `name_contradicts`: a name and the purpose beside it say opposite things (`y` and "x position")
  and no answer has looked at it since;
- `tool_name`: a tool's name in the source or a page that no kept question accounts for
  (`style/tool_names.py`; what no pass was asked about is no finding);
- `tool_word`: a comment or page that speaks of the reverse itself (`style/wording.py`);
- `spelling`: a word spelled the other way in a comment or page;
- `review_note`: names proposed for something (`CANDIDATES`), which the orig tree and
  `docs/REVIEW.md` keep;
- `form`: an object written as something else than an answer settled it to be (`render/forms.py`);
- `removed`: a clean source or its page that names something removed, or speaks of the crack
  (`clean/words.py`);
- `bare_address`: in a finished program, an operand that is a number and not a name;
- `code_base`: a load with an index from a label of code: the table lies behind it;
- `address_table`: a table of addresses written as numbers;
- `picture_numbers`: the bytes of a sprite written as plain numbers;
- `unexplained`: in a finished program, a file under `unprocessed/`, or bytes an instruction refers
  to that no answer explains; and code nothing runs with neither name nor header.
"""

from __future__ import annotations

import bisect
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rc64 import kbdata
from rc64.analyze.data import io_view
from rc64.analyze.data.record_arrays import ENTRY
from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.render import chips, forms, settled
from rc64.semantics import name_against, tables
from rc64.style import tool_names as tool_name_scan
from rc64.style import wording

CODES = ("tool_name_answered", "raw_address", "prose_name", "note_doubled", "entry_name",
         "io_not_named", "citation", "tool_name", "tool_word", "spelling", "review_note",
         "form", "unexplained", "bare_address", "code_base", "address_table", "removed",
         "picture_numbers", "name_contradicts")  # fmt: skip
# the pages written as prose (the generated tables may name the tool that made them)
PAGES = ("WORKINGS.md", "INTERESTING.md", "BUGS.md", "README.md", "CHEATS.md", "PATTERNS.md",
         "SOURCE_GUIDE.md", "TERMINOLOGY.md")  # fmt: skip
PICTURED = 8  # this many plain numbers in a row under a sprite's name are its bytes
WORD = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")
SNAKE = re.compile(r"^[a-z][a-z0-9]*(?:_+[a-z0-9]+)+$")  # a name's shape: no word of prose has it
ADDR = re.compile(r"(?<![#+\w-])\$([0-9A-Fa-f]{4})\b(?!-)")
# the column the renderer ends a line with: the address, and an instruction's bytes
COLUMN = re.compile(r"\s*\$[0-9A-F]{4}(?:: (?:[0-9A-F]{2} ?)+)?$")
LABEL = re.compile(r"^(?:\.label |\.const )?([A-Za-z_]\w*)(?=:| =)")
# a load from memory with an index, and an instruction's line
INDEXED = re.compile(r"^\s*(?:lda|ldx|ldy|ora|and|eor|adc|sbc|cmp)\s+(?:\w+\.)?([A-Za-z_]\w*)"
                     r"(?:[+-][$\w]+)?\s*,\s*[xy]\s*$")  # fmt: skip
INSTRUCTION = re.compile(r"^\s+[a-z]{3}(?:\.\w+)?(?:\s|$)")
QUOTED = re.compile(r'"[^"]*"')
CITATION = re.compile(r"\bkb:[a-z0-9:_.-]+|\b(?:ins|xref|cell|edge|r|d|v|l|c):\$[0-9A-F]{4}\b")
ARGUMENT = re.compile(r"\b([A-Za-z_]\w*): ")


@dataclass(frozen=True)
class Finding:
    code: str
    file: str
    line: int
    text: str
    why: str

    def row(self) -> dict[str, Any]:
        return {"code": self.code, "file": self.file, "line": self.line, "text": self.text,
                "why": self.why}  # fmt: skip


@dataclass
class Line:
    file: str
    n: int
    code: str  # the statement, without the comment
    comment: str  # the comment without `//` and the address column
    at: int | None  # the instruction or data address the line stands for


def files(root: Path) -> list[Path]:
    out = [root / "main.asm", *sorted((root / "src").rglob("*.asm"))]
    return [p for p in [*out, *sorted((root / "unprocessed").glob("*.asm"))] if p.is_file()]


def read(root: Path, linemap: list[dict[str, Any]]) -> list[Line]:
    at: dict[tuple[str, int], int] = {}
    for r in linemap:
        if "label" not in r:  # (a loop's line stands for several copies: the first)
            at.setdefault((r["file"], r["line"]), parse_hex(r["start"]))
    out = []
    for p in files(root):
        rel = str(p.relative_to(root))
        for n, raw in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            code, mark, comment = raw.partition("//")
            comment = COLUMN.sub("", comment).strip() if mark else ""
            out.append(Line(rel, n, code.rstrip(), comment, at.get((rel, n))))
    return out


def defined(lines: list[Line]) -> set[str]:
    """Every name the source defines: labels, `.label`s, constants, argument labels."""
    out: set[str] = set()
    for ln in lines:
        m = LABEL.match(ln.code.strip())
        if m:
            out.add(m.group(1))
        out.update(ARGUMENT.findall(ln.code))
    return out


class Lint:
    def __init__(self, root: Path, facts: Facts, linemap: list[dict[str, Any]]) -> None:
        self.f = facts
        self.root = root
        self.lines = read(root, linemap)
        self.names = defined(self.lines)
        # (a loop's comment names its copies by the names the docs use)
        self.names |= {str(r["name"]) for r in linemap if "[" in str(r.get("label"))}
        self.labels = facts.labels()
        # (other things prose may name: a module, a data format, the stem of a 16-bit pair)
        self.said = {Path(ln.file).stem for ln in self.lines}
        self.said |= set(facts.semantics.get("_formats") or {})
        self.said |= {n[:-3] for n in self.names if n.endswith("_lo")}
        self.beneath = {parse_hex(r.data["addr"]) for r in facts.of("label_under_io")}
        self.out: list[Finding] = []

    def say(self, code: str, ln: Line, text: str, why: str) -> None:
        self.out.append(Finding(code, ln.file, ln.n, text, why))

    def run(self) -> list[Finding]:
        answered = self._answered()
        kb = self._kb()
        self.ins = self.f.ins()
        fields = self._fields()
        doubled = self._notes()
        cold = chips.unreached(self.f)
        review = False
        self._finished()
        for ln in self.lines:
            if ln.comment.startswith("- CANDIDATES"):
                self.say("review_note", ln, "CANDIDATES", "a development note")
            # (the items still to settle, to the end of their comment, cite their evidence)
            review = not ln.code and (review or ln.comment.startswith(("Review:", "REJECTED:")))
            # (a file's name is the place it was made for, not a label)
            words = WORD.findall(QUOTED.sub("", ln.code)) + WORD.findall(ln.comment)
            for w in dict.fromkeys(words):
                if w in answered:
                    self.say("tool_name_answered", ln, w, f"has a name now: {answered[w]}")
            self._addresses(ln, kb)
            if not review:
                self._words(ln.file, ln.n, ln.comment)
            # (generated lines, a file's head among them, say the program's and the kinds' names)
            prose = "" if ln.file == "main.asm" or ln.n <= 3 else ln.comment
            for w in dict.fromkeys(WORD.findall(prose)):
                if SNAKE.match(w) and w not in self.names and w not in answered \
                        and w not in self.said:  # fmt: skip
                    self.say("prose_name", ln, w, "the source defines no such name")
            for cite in dict.fromkeys(CITATION.findall("" if review else prose)):
                self.say("citation", ln, cite, "an id of the store or the KB, not the program's")
            m = LABEL.match(ln.code.strip())
            if m and m.group(1) in fields:
                self.say("entry_name", ln, m.group(1), fields[m.group(1)])
            if ln.at in doubled and ln.comment:
                note, said = doubled[ln.at]
                if note and note in ln.comment.replace(said, ""):
                    self.say("note_doubled", ln, note, "the analyst commented this line")
            if ln.at in self.ins or ln.at in cold:
                self._io(ln, cold.get(ln.at or 0))
        self._contradicts()
        self._pages(answered)
        return self.out

    def _words(self, file: str, n: int, text: str) -> None:
        for w in wording.tool_words(text):
            self.out.append(Finding("tool_word", file, n, w, "speaks of the reverse itself"))
        if wording.spelled(text) != text:
            w = ", ".join(wording.second_spellings(text))
            self.out.append(Finding("spelling", file, n, w, "one spelling: "
                                    + ", ".join(wording.SPELLING.values())))  # fmt: skip

    def _finished(self) -> None:
        """What a finished program has no more: bytes and code no answer explains; and at any time
        an object written as something it was settled not to be."""
        sem = self.f.semantics
        for form, rows in self._forms().items():
            for oid, file in rows:
                if not forms.fits(sem, oid, form):
                    self.out.append(Finding("form", file, 1, form, f"{oid} is settled as "
                                            f"{settled.kind(sem, oid, None)}"))  # fmt: skip
        if not forms.finished(self.f):
            return
        for p in sorted((self.root / "unprocessed").glob("*.asm")):
            self.out.append(Finding("unexplained", str(p.relative_to(self.root)), 1, p.name,
                                    "a finished program has no such file"))  # fmt: skip
        for oid, why in forms.unexplained(self.f):
            self.out.append(Finding("unexplained", "", 0, oid, why))
        for ln in self.lines:
            if m := wording.WRONG_BASE.match(ln.code):
                self.say(
                    "bare_address", ln, m.group(1), "an index over the zero page, not the port"
                )
            if m := wording.BARE.match(ln.code):
                self.say("bare_address", ln, m.group(1), "nothing says what lies there")
            if ln.comment.startswith("Nothing in the program is seen to run"):
                self.say("unexplained", ln, "unused code", "it has neither name nor header")

        self._tables()

    def _tables(self) -> None:
        """Tables named by what lies in front of them, and addresses written as numbers."""
        from rc64.render import page_tables, sprite_records  # noqa: PLC0415
        from rc64.render.source import Renderer  # noqa: PLC0415

        code: set[str] = set()
        open_: list[str] = []
        for ln in self.lines:
            if m := LABEL.match(ln.code):
                open_ += [m.group(1)] if ln.code.rstrip().endswith(":") else []
            elif ln.code.strip():
                code.update(open_ if INSTRUCTION.match(ln.code) else ())
                open_ = []
        for ln in self.lines:
            if (m := INDEXED.match(ln.code)) and m.group(1) in code:
                self.say("code_base", ln, m.group(1), "code, not the table that is read")
        label = ""
        for ln in self.lines:
            if m := LABEL.match(ln.code):
                label = m.group(1) if ln.code.rstrip().endswith(":") else ""
            elif ln.code.strip():
                if label and sprite_records.pictures(label) and ln.code.count("$") >= PICTURED:
                    self.say("picture_numbers", ln, label, "nobody sees the shape")
                label = ""
        r = Renderer(self.f)
        for a in page_tables.unnamed(r):
            at = next((ln for ln in self.lines if ln.at == a), None)
            if at is not None:
                self.say("address_table", at, self.labels.get(a, hx(a)), "nothing says where the "
                         "entries lead")  # fmt: skip

    def _forms(self) -> dict[str, list[tuple[str, str]]]:
        """Written form -> (object, file), from the line map and what the lines are."""
        out: dict[str, set[tuple[str, str]]] = {}
        spans = sorted((parse_hex(o.data["start"]), parse_hex(o.data["end"]), o.id)
                       for o in self.f.of("object") if o.data["class"] == "data")  # fmt: skip
        for ln in self.lines:
            code = ln.code.strip()
            form = "text" if code.startswith(".text ") else (
                "binary" if code.startswith(".import binary ") else "")  # fmt: skip
            if form and ln.at is not None:
                i = bisect.bisect_right(spans, (ln.at, 0x10000, "")) - 1
                if i >= 0 and spans[i][0] <= ln.at < spans[i][1]:
                    out.setdefault(form, set()).add((spans[i][2], ln.file))
        return {k: sorted(v) for k, v in out.items()}

    def _pages(self, answered: dict[str, str]) -> None:
        """The pages beside the source, and every tool name a reader would meet (one that has a
        name now is `tool_name_answered` already)."""
        for name in PAGES:
            for p in (self.root / "docs" / name, self.root / name):
                if p.is_file():
                    rel, text = str(p.relative_to(self.root)), p.read_text(encoding="utf-8")
                    if wording.page(text) != text:
                        self.out.append(Finding("spelling", rel, 1, name, "two spellings"))
                    for n, line in enumerate(text.splitlines(), 1):
                        if line.startswith("<!--"):
                            continue  # (a note to whoever edits the file: no page shows it)
                        for w in wording.tool_words(line):
                            self.out.append(Finding("tool_word", rel, n, w,
                                                    "speaks of the reverse itself"))  # fmt: skip
        for h in tool_name_scan.scan(self.root, self.f):
            if h.cls == "failure" and h.name not in answered:
                self.out.append(Finding("tool_name", h.file, h.line, h.name,
                                        f"nothing has named {h.subject}"))  # fmt: skip

    # ---- what each code looks for ----------------------------------------------------------

    def _contradicts(self) -> None:
        for _key, name, why in name_against.standing(self.f.semantics):
            at = next((ln for ln in self.lines if (m := LABEL.match(ln.code.strip()))
                       and m.group(1) == name), None)  # fmt: skip
            if at is not None:  # (a name the source does not define has no line to show)
                self.say("name_contradicts", at, name, why)

    def _answered(self) -> dict[str, str]:
        """Tool name -> the name an answer or the KB gives its subject."""
        out: dict[str, str] = {}
        tools: dict[int, str] = {}
        for lab in self.f.of("label"):
            d = lab.data
            a = parse_hex(d["addr"])
            if d.get("tool_name") and d["tool_name"] != d["name"]:
                out[str(d["tool_name"])] = str(d["name"])
            if d.get("tier") in ("auto", "derived"):
                tools[a] = str(d["name"])
        for key, rec in self.f.semantics.items():
            if key[:2] in ("r:", "d:", "u:", "v:", "l:", "c:") and isinstance(rec, dict):
                a = parse_hex(key[2:])
                if rec.get("label") and tools.get(a, rec["label"]) != rec["label"]:
                    out[tools[a]] = str(rec["label"])
        regs = kbdata.registers()
        for a in (0, 1):
            if a in tools and a in regs and regs[a].symbol:
                out[tools[a]] = str(regs[a].symbol)
        return {k: v for k, v in out.items() if k not in self._kept()}

    def _kept(self) -> set[str]:
        """Names two things have had: today's name of one is no fault for the other."""
        return {n for n in self.labels.values()
                if n not in {lab.data["name"] for lab in self.f.of("label")
                             if lab.data.get("tier") in ("auto", "derived")}}  # fmt: skip

    def _kb(self) -> dict[int, str]:
        """Addresses the KB names whatever the program: chips and ROM entries, and the cells and
        vectors this source names by the KB."""
        out = {a: n for a, n in kbdata.symbols().items() if io_view.in_io(a) and a < 0xDE00}
        for e in self.f.of("edge"):
            if e.data.get("external") and e.data.get("rom"):
                t = parse_hex(e.data["dst"])
                got = kbdata.rom_entry(t)
                if got is not None:
                    out[t] = io_view.operand_text(got[1], t - got[0])
        return out

    def _addresses(self, ln: Line, kb: dict[int, str]) -> None:
        for where, text in (("operand", ln.code), ("comment", ln.comment)):
            if where == "operand" and (ln.at not in self.ins or text.lstrip().startswith(".")):
                continue
            if where == "comment" and (not text or text == f"{ln.at or 0:04X}"):
                continue
            if where == "comment" and not ln.code and ADDR.fullmatch(text):
                continue  # the address line above a label
            for m in ADDR.finditer(text):
                a = int(m.group(1), 16)
                named = kb.get(a) or (self.labels.get(a) if where == "operand" else None)
                if where == "comment" and a in self.beneath:
                    continue  # (the register or the program's own bytes: the number says both)
                if named and not self._beneath(ln, a):
                    self.say("raw_address", ln, m.group(0), f"{named} is its name")

    def _beneath(self, ln: Line, a: int) -> bool:
        """The line's instruction reaches the RAM under I/O, not the register at `a`."""
        x = self.f.by_id().get(f"xref:{hx(ln.at)}") if ln.at is not None else None
        return x is not None and x.data.get("io") == "no" and io_view.in_io(a)

    def _fields(self) -> dict[str, str]:
        out = {}
        for r in self.f.of("record_array"):
            for fld in r.data["fields"]:
                name = self.labels.get(parse_hex(fld["at"]), "")
                if ENTRY.search(name.split("__")[-1]):
                    out[name] = (f"a field of {r.data['count']} entries ({r.id}), named after one "
                                 "of them")  # fmt: skip
        return out

    def _notes(self) -> dict[int | None, tuple[str, str]]:
        """Instruction -> the tool's note as the source words it, for lines an analyst
        commented."""
        from rc64.render.source import Renderer  # noqa: PLC0415

        said = {parse_hex(at) for rec in self.f.semantics.values() if isinstance(rec, dict)
                for at in (rec.get("comments") or {})}  # fmt: skip
        if not said:
            return {}
        from rc64.render.comments import worded  # noqa: PLC0415

        r = Renderer(self.f)
        return {
            a: (worded(r, t), r.prose.inline.get(a, "")) for a, t in r.comments.items() if a in said
        }

    def _io(self, ln: Line, cold: tuple[str, str, int] | None) -> None:
        x = self.f.by_id().get(f"xref:{hx(ln.at)}") if ln.at is not None else None
        if x is None and cold is not None:
            self._unreached(ln, *cold)
        if x is None or x.data["mode"] not in ("abs", "abx", "aby"):
            return
        d = x.data
        touches = any(parse_hex(lo) < io_view.IO_END and parse_hex(hi) > io_view.IO
                      for lo, hi in d["ranges"])  # fmt: skip
        if not touches or ln.code.lstrip().startswith("."):
            return
        if d.get("io") == "no" and d.get("port"):
            return
        op = parse_hex(d["base"])
        reg = io_view.register_name(op, d["ranges"])
        if reg is None:
            if io_view.fold_io(op)[1] is not None and f"${op:04X}" not in ln.code:
                self.say("io_not_named", ln, ln.code.strip(), f"reaches ${op:04X}")
            return
        want = self.labels.get(reg[0], reg[1])
        if want not in WORD.findall(ln.code):
            self.say("io_not_named", ln, ln.code.strip(), f"reaches {reg[1]} (${reg[0]:04X})")

    def _unreached(self, ln: Line, mn: str, mode: str, op: int) -> None:
        """Code no proven entry reaches has no access records: the operand itself says."""
        if mode not in ("abs", "abx", "aby") or mn in ("jsr", "jmp"):
            return
        reg = io_view.register_name(op) if io_view.in_io(op) else None
        if reg is None or ln.code.lstrip().startswith("."):
            return
        if self.labels.get(reg[0], reg[1]) not in WORD.findall(ln.code):
            self.say("io_not_named", ln, ln.code.strip(), f"reaches {reg[1]} (${reg[0]:04X})")


def workspace(ws: Any, facts: Facts | None = None) -> list[Finding]:
    """`ws` as its reader sees it: the clean source when there is one (`clean.view.shown`)."""
    import json  # noqa: PLC0415

    from rc64.clean import view, words  # noqa: PLC0415

    state = ws.state if isinstance(ws, view.Clean) else {}
    p = ws.build_dir / "linemap.json"
    raw = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else []
    rows = raw if isinstance(raw, list) else raw.get("lines", [])
    got = Lint(ws.source_root, tables.joined(facts or Facts.load(ws, moves=True)), rows).run()
    return got + [Finding("removed", f, n, "", why)
                  for f, n, why in words.found(ws.source_root, state)]  # fmt: skip


def counts(found: list[Finding]) -> dict[str, int]:
    n = Counter(f.code for f in found)
    return {c: n[c] for c in CODES if n[c]}


def tool_names(root: Path, facts: Facts) -> dict[str, int]:
    """What still has a tool's name, by kind: no finding, the work that is left. `unused`: names
    the source defines and no line uses (filler, bytes nothing reads, code nothing calls); a
    label the source does not define (the renderer prints no label nothing uses) is not
    counted."""
    used: set[str] = set()
    defined: set[str] = set()
    for ln in read(root, []):
        code = ln.code.strip()
        if m := LABEL.match(code):
            defined.add(m.group(1))
        defined |= set(ARGUMENT.findall(code))
        used |= set(WORD.findall(QUOTED.sub("", LABEL.sub("", code, count=1))))
    entries = {r.data["entry"] for r in facts.of("routine")}
    n: Counter[str] = Counter()
    for lab in facts.of("label"):
        if lab.data.get("tier") in ("auto", "derived") and lab.data["name"] in defined:
            a = lab.data["addr"]
            kind = str(lab.data["name"]).split("_")[0]
            n[kind if lab.data["name"] in used or a in entries else "unused"] += 1
    return dict(n.most_common())


def summary(found: list[Finding], root: Path, facts: Facts) -> str:
    by = counts(found)
    left = tool_names(root, facts)
    return (f"lint: {len(found)} findings"
            + (f" ({', '.join(f'{c} {k}' for c, k in by.items())})" if by else "")
            + f"; tool names left: {sum(left.values())}"
            + (f" ({', '.join(f'{k} {v}' for k, v in left.items())})" if left else ""))  # fmt: skip

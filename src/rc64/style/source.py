"""House-style checks over KickAssembler source text: names, comment kinds,
fall throughs, multi-label jumps and terminology.

The scanner is line based. A comment block is a run of own-line comments; it is the header of
the label on the line right after it (no blank line between). A label is code when the next
statement after it is an instruction, data when it is a data directive. A code label is a
routine's entry when something calls it or takes its address, or when nothing branches or jumps to
it; each entry takes a routine header, and running into one is a fall through. Any other flat
label, like a multi-label (`!loop`), names a place inside a routine.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from rc64.render.prose import WIDTH
from rc64.style import comments, names
from rc64.style.terms import Terms

LABEL = re.compile(r"^\s*(!?[A-Za-z_][A-Za-z0-9_]*)\s*:(?!:)\s*(.*)$")
DEFINE = re.compile(r"^\s*\.(const|label|var)\s+([A-Za-z_][A-Za-z0-9_]*)\s*=")
INSTR = re.compile(r"^\s*([a-zA-Z]{3})(\.[a-z]+)?(\s+(.*))?$")
DATA = re.compile(r"^\s*\.(byte|by|word|wo|dword|text|fill|fillword|lohifill|import\s+binary)\b")
# directives that may stand between a header and its label, or a label and its first statement
ASIDE = re.compile(r"^\s*\.(const|var|label|enum|align)\b")
DIVIDER = re.compile(r"^\s*//\s*-{20,}\s*$")
DOUBLE_JUMP = re.compile(r"![A-Za-z_][A-Za-z0-9_]*(\+\+|--)")
MULTI_REF = re.compile(r"![A-Za-z_][A-Za-z0-9_]*[+-]")
DISASSEMBLY = re.compile(r"^\s*[0-9A-Fa-f]{4}\s+([0-9A-Fa-f]{2}\s+){1,3}[a-z]{3}\b")
TODO = re.compile(r"^\s*TODO\b", re.IGNORECASE)
ENDS = {"rts", "rti", "jmp", "brk"}


@dataclass
class Finding:
    rule: str
    file: str
    line: int
    detail: str


@dataclass
class Report:
    findings: list[Finding] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)  # kind -> how many seen

    def add(self, rule: str, file: str, line: int, detail: str) -> None:
        self.findings.append(Finding(rule, file, line, detail))

    def seen(self, kind: str, n: int = 1) -> None:
        self.counts[kind] = self.counts.get(kind, 0) + n


def _split_comment(line: str) -> tuple[str, str | None]:
    """(code, comment text or None), ignoring `//` inside quotes."""
    quote = False
    for i, ch in enumerate(line):
        if ch == '"':
            quote = not quote
        elif not quote and line.startswith("//", i):
            return line[:i], line[i + 2 :]
    return line, None


def _mnemonic(code: str) -> str | None:
    m = INSTR.match(code)
    if m and m.group(1).lower() in names_mnemonics():
        return m.group(1).lower()
    return None


_MN: set[str] = set()


def names_mnemonics() -> set[str]:
    if not _MN:
        from rc64.semantics.naming import MNEMONICS  # noqa: PLC0415

        _MN.update(MNEMONICS)
    return _MN


REFS = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*")
BRANCHES = {"bcc", "bcs", "beq", "bmi", "bne", "bpl", "bvc", "bvs", "jmp"}


@dataclass
class Uses:
    """How the code of all the files names its labels (a qualified name by its last part)."""

    taken: set[str] = field(default_factory=set)  # called, or its address used
    branched: set[str] = field(default_factory=set)  # only branched or jumped to

    def read(self, text: str) -> None:
        for raw in text.splitlines():
            code = _split_comment(raw)[0].strip()
            code = _label(code)[1].strip() or code
            mn = _mnemonic(code)
            if mn is None and not DATA.match(code):
                continue
            words = {w.rsplit(".", 1)[-1] for w in REFS.findall(code)}
            (self.branched if mn in BRANCHES else self.taken).update(words)

    def entry(self, label: str) -> bool:
        return label in self.taken or label not in self.branched


def scan(path: Path, text: str, report: Report, terms: Terms | None,
         uses: Uses | None = None) -> None:  # fmt: skip
    """Check one source file into `report` (`uses`: how every file names the labels)."""
    if uses is None:
        uses = Uses()
        uses.read(text)
    f = str(path)
    lines = text.splitlines()
    block: list[tuple[int, str]] = []  # the comment block being read: (line, text)
    file_header_done = False
    last_ins: str | None = None  # the mnemonic of the last statement if it was an instruction
    marked = False  # a `// fall through` since that instruction
    for n, raw in enumerate(lines, 1):
        code, text_c = _split_comment(raw)
        stripped = code.strip()
        if stripped and text_c is not None and len(raw) > WIDTH:
            report.add("inline_too_long", f, n, f"{len(raw)} characters (an inline comment's "
                       f"line fits in {WIDTH}; say more in a block description)")  # fmt: skip
        if not stripped and text_c is None:
            if block and not file_header_done:
                _file_header(block, f, report)
                file_header_done = True
            block = []
            continue
        if not stripped:  # an own-line comment
            body = text_c or ""
            if DIVIDER.match(raw):
                report.seen("divider")
            elif comments.marker(body) == "fall_through":
                marked = True
                report.seen("fall_through")
            block.append((n, body))
            continue
        label, rest = _label(stripped)
        if label is not None:
            entry = uses.entry(label)
            _label_found(label, rest, n, lines, block, f, report, terms, entry)
            runs_in = last_ins is not None and last_ins not in ENDS and not marked
            if not label.startswith("!") and runs_in and entry and _is_code(rest, lines, n):
                report.add("fall_through_unmarked", f, n, f"{label}: the code above runs into it")
            stripped = rest.strip()
        elif block and ASIDE.match(stripped) and _next_is_label(lines, n):
            pass  # (a `.enum` or `.const` between a header and its label keeps the header)
        elif block:
            _blocks(block, f, report, terms, file_header_done)
        if block:
            file_header_done = True
        if not (label is None and ASIDE.match(stripped) and _next_is_label(lines, n)):
            block = []
        _statement(stripped, text_c, n, f, report, terms)
        mn = _mnemonic(stripped) if stripped else None
        if mn is not None:
            last_ins, marked = mn, False
        elif stripped and not stripped.startswith(("}", "{")) and label is None:
            last_ins = None
        if (d := DEFINE.match(stripped)) is not None:
            _define(d.group(1), d.group(2), n, f, report, terms)
    if block and not file_header_done:
        _file_header(block, f, report)


def _label(stripped: str) -> tuple[str | None, str]:
    m = LABEL.match(stripped)
    if m is None or m.group(1).lower() in names_mnemonics():
        return None, stripped
    return m.group(1), m.group(2)


def _next_is_label(lines: list[str], n: int) -> bool:
    for raw in lines[n:]:
        code = _split_comment(raw)[0].strip()
        if not code or ASIDE.match(code):
            continue
        return _label(code)[0] is not None
    return False


def _is_code(rest: str, lines: list[str], n: int) -> bool:
    """The first statement at or after the label is an instruction."""
    if rest.strip():
        return _mnemonic(_split_comment(rest)[0].strip()) is not None
    for raw in lines[n:]:
        code = _split_comment(raw)[0].strip()
        if not code:
            continue
        if (LABEL.match(code) and not _mnemonic(code)) or ASIDE.match(code):
            continue
        return _mnemonic(code) is not None
    return False


def _label_found(
    label: str,
    rest: str,
    n: int,
    lines: list[str],
    block: list[tuple[int, str]],
    f: str,
    report: Report,
    terms: Terms | None,
    entry: bool = True,
) -> None:
    if label.startswith("!"):
        report.seen("multi_label")
        for rule, detail in names.multi_label(label):
            report.add(rule, f, n, detail)
        if block:
            _blocks(block, f, report, terms, True)
        return
    code = _is_code(rest, lines, n)
    kind = "code" if code else "variable"
    inside = code and not entry
    report.seen("code_label" if inside else "routine_label" if code else "data_label")
    for rule, detail in names.findings(label, kind):
        report.add(rule, f, n, f"{label}: {detail}")
    if terms is not None:
        for rule, detail in terms.label(label):
            report.add(rule, f, n, f"{label}: {detail}")
    if inside:
        if block:
            _blocks(block, f, report, terms, True)
        return
    head = [(i, t) for i, t in block if not DIVIDER.match("//" + t)]
    # a header starts at its address line; comment lines above it belong to the code above
    at = [k for k, (_, t) in enumerate(head) if comments.ADDRESS_LINE.match(t.strip())]
    if at and at[-1] > 0:
        _blocks(head[: at[-1]], f, report, terms, True)
        head = head[at[-1] :]
    grouped = not code and _continues_data(lines, (head[0][0] if head else n) - 1)
    if not any(t.strip() for _, t in head):
        if not grouped:
            report.add("no_header", f, n, f"{label}: no header comment above it")
        return
    report.seen("routine_header" if code else "data_header")
    body = [t[1:] if t.startswith(" ") else t for _, t in head]
    with_address = not (grouped and not at)
    for rule, detail in comments.header(body, with_address=with_address, routine=code):
        report.add(rule, f, n, f"{label}: {detail}")
    _prose(" ".join(body[1:]), head[0][0], f, report, terms, header=True)


def _continues_data(lines: list[str], before: int) -> bool:
    """The line above (1-based `before`, comments skipped) is data with no blank line between:
    the label is a member of the table group above it, whose header covers it."""
    i = before
    while i >= 1:
        code, c = _split_comment(lines[i - 1])
        if not code.strip() and c is None:
            return False
        if code.strip():
            body = _label(code.strip())[1]
            return bool(DATA.match(body) or (not body.strip() and _label(code.strip())[0]))
        i -= 1
    return False


def _blocks(
    block: list[tuple[int, str]], f: str, report: Report, terms: Terms | None, after_head: bool
) -> None:
    """Own-line comments that head no label: dividers, section titles, block comments."""
    if any(DIVIDER.match("//" + t) for _, t in block):
        report.seen("section")
        return
    for n, t in block:
        body = t.strip()
        if not body:
            continue
        if DISASSEMBLY.match(body):
            report.add("commented_code", f, n, f"disassembly left in a comment: {body[:40]!r}")
            continue
        if TODO.match(body):
            report.add("todo", f, n, body[:60])
            continue
        kind = comments.marker(body)
        report.seen(kind or "block")
        if kind is None:
            for rule, detail in comments.inline(body, None, set()):
                if rule in ("mechanical_verb", "empty_comment"):
                    continue  # a block may name the step it introduces, or draw a table
                report.add(rule, f, n, detail)
            _terms(body, n, f, report, terms)


def _file_header(block: list[tuple[int, str]], f: str, report: Report) -> None:
    report.seen("file_header")
    text = [t.strip() for _, t in block if not DIVIDER.match("//" + t)]
    if not any(text):
        report.add("file_header", f, block[0][0], "a file header says what the file holds")


def _statement(
    code: str, text_c: str | None, n: int, f: str, report: Report, terms: Terms | None
) -> None:
    if DOUBLE_JUMP.search(code):
        report.add("double_jump", f, n, f"a multi-label jump over another: {code.strip()!r}")
    if text_c is None:
        return
    body = text_c.strip()
    mn = _mnemonic(code)
    if TODO.match(body) or " TODO" in body:
        report.add("todo", f, n, body[:60])
        return
    if mn is None:
        report.seen("data_inline")
        for rule, detail in comments.raw_addresses(body):
            report.add(rule, f, n, detail)
        _terms(body, n, f, report, terms)
        return
    report.seen("inline")
    operand = INSTR.match(code)
    used = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", operand.group(4) or "")) if operand else set()
    for rule, detail in comments.inline(body, mn, {u.lower() for u in used}):
        report.add(rule, f, n, detail)
    _terms(body, n, f, report, terms)


def _define(what: str, name: str, n: int, f: str, report: Report, terms: Terms | None) -> None:
    if what == "var":
        return  # an assembler variable, not a label
    kind = "constant" if what == "const" or name.isupper() else "variable"
    for rule, detail in names.findings(name, kind):
        report.add(rule, f, n, f"{name}: {detail}")
    if terms is not None:
        for rule, detail in terms.label(name):
            report.add(rule, f, n, f"{name}: {detail}")


def _prose(
    text: str, n: int, f: str, report: Report, terms: Terms | None, header: bool = False
) -> None:
    for rule, detail in comments.raw_addresses(text, header=header):
        report.add(rule, f, n, detail)
    _terms(text, n, f, report, terms)


def _terms(text: str, n: int, f: str, report: Report, terms: Terms | None) -> None:
    if terms is None:
        return
    for rule, detail in terms.prose(text):
        report.add(rule, f, n, detail)


def check_files(paths: Iterable[Path], terms: Terms | None) -> Report:
    report, uses = Report(), Uses()
    texts = [(p, p.read_text(errors="replace")) for p in paths]
    for _p, text in texts:
        uses.read(text)
    for p, text in texts:
        scan(p, text, report, terms, uses)
    return report

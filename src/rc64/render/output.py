"""The rendered output: two trees from one render pass.

Every file is a list of rows. A row has the text of the readable tree (what people read, at the
workspace root) and the text of the orig tree (the audit copy under `build/orig/`, with the drift
assertions, the address and bytes column and the address lines); either may be absent. `finish`
drops the definitions of labels nothing uses, then projects the rows into both trees and their
line maps, counting line numbers only then.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.util import hx
from rc64.render import tree
from rc64.semantics import tables
from rc64.style import wording

SAME = "\0same"  # (the orig text is the readable text)
WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
QUOTED = re.compile(r'"[^"]*"')  # (file names in `#import` and `.import binary` are no use)
MAP_MARK = "// (memory map)"  # replaced in the orig `main.asm` by the memory map emitter


@dataclass
class Row:
    text: str | None  # the readable tree's line
    orig: str | None  # the orig tree's line
    span: tuple[int, int, str | None] | None = None  # the bytes the line produces
    label: tuple[int, str] | None = None  # (address, name) of the label the line defines
    said: str | None = None  # the comment at the end of an instruction's line
    raw: tuple[int, str, str] | None = None  # first line of a wrapped comment: lines, text, indent
    local: str | None = None  # the multi-label the readable line defines (`!loop`)
    more: list[tuple[int, int, str | None]] = field(default_factory=list)  # a loop's other copies
    # the labels of the copies a loop's line stands for: address, flat name, as code writes it
    names: list[tuple[int, str, str]] = field(default_factory=list)


@dataclass
class Output:
    rows: dict[str, list[Row]] = field(default_factory=dict)
    files: dict[str, list[str]] = field(default_factory=dict)  # the readable tree (finish)
    orig: dict[str, list[str]] = field(default_factory=dict)  # the orig tree (finish)
    linemap: list[dict[str, Any]] = field(default_factory=list)
    orig_linemap: list[dict[str, Any]] = field(default_factory=list)
    binaries: dict[str, bytes] = field(default_factory=dict)  # `.bin` files of the source tree
    counts: dict[str, int] = field(default_factory=dict)
    items: list[tree.Item] = field(default_factory=list)  # the placement plan
    names: dict[int, str] = field(default_factory=dict)  # labels at byte positions
    raw_left: list[str] = field(default_factory=list)  # addresses no label names, in comments
    dropped: list[str] = field(default_factory=list)  # labels nothing uses, not printed
    defined: dict[int, str] = field(default_factory=dict)  # label address -> file it is in
    constants: Any = None  # what the values are called, what has no name (`constants.Constants`)
    languages: Any = None  # the data written as commands (`languages.Languages`)
    pieces: list[Any] = field(default_factory=list)  # where each piece lies (`layout.Piece`)
    local: Any = None  # what became of the local labels (`local.Report`)
    repeats: Any = None  # the loops and macros (`repeats.Repeats`)

    def emit(
        self,
        file: str,
        text: str | None,
        start: int | None = None,
        end: int | None = None,
        obj: str | None = None,
        orig: str | None = SAME,
        label: tuple[int, str] | None = None,
        said: str | None = None,
        raw: tuple[int, str, str] | None = None,
    ) -> None:
        """A row of both trees (`orig` gives the orig tree's own text, None leaves it out)."""
        span = (start, end, obj) if start is not None and end is not None and end > start else None
        o = text if orig == SAME else orig
        self.rows.setdefault(file, []).append(Row(text, o, span, label, said, raw))
        if label is not None:
            self.defined.setdefault(label[0], file)

    def audit(self, file: str, text: str) -> None:
        """A row of the orig tree only: a drift assertion, an address line."""
        self.emit(file, None, orig=text)

    def has(self, file: str) -> bool:
        return file in self.rows

    def last(self, file: str) -> str:
        """The readable text of the file's last row that has one ("" when none)."""
        for r in reversed(self.rows.get(file, [])):
            if r.text is not None:
                return r.text
        return ""

    def drop_unused(self, keep: set[int]) -> None:
        """Drop the label rows nothing uses (a label whose address is in `keep` always stays)."""
        used: set[str] = set()
        for rows in self.rows.values():
            for r in rows:
                for t in {r.text, r.orig}:
                    if t:
                        words = WORD.findall(QUOTED.sub("", t))
                        if r.label is not None and words and r.label[1] in words:
                            words.remove(r.label[1])  # (its own definition)
                        used.update(words)
        gone = {
            a: n
            for rows in self.rows.values()
            for r in rows
            if r.label is not None
            for a, n in [r.label]
            if a not in keep and n not in used
        }
        self.dropped = sorted(set(gone.values()))
        for rows in self.rows.values():
            rows[:] = [r for r in rows if r.label is None or r.label[0] not in gone]

    def finish(self) -> None:
        """Write both trees and their line maps."""
        for d in (self.files, self.orig):
            d.clear()
        for lm in (self.linemap, self.orig_linemap):
            lm.clear()
        for file, rows in self.rows.items():
            for tree_files, lm, pick in (
                (self.files, self.linemap, 0),
                (self.orig, self.orig_linemap, 1),
            ):
                if all((r.orig if pick else r.text) is None for r in rows):
                    continue
                lines = tree_files.setdefault(file, [])
                for r in rows:
                    t = r.orig if pick else r.text
                    if t is None:
                        continue
                    lines.append(wording.source_line(t))
                    for a, name, written in r.names if not pick else []:
                        lm.append({"file": file, "line": len(lines), "label": written,
                                   "start": hx(a), "end": hx(a), "name": name})  # fmt: skip
                    for s, e, obj in [r.span, *r.more] if r.span is not None else []:
                        lm.append({"file": file, "line": len(lines), "start": hx(s),
                                   "end": hx(e), "object": obj})  # fmt: skip
                    if r.span is None and r.label is not None and not t.startswith("//"):
                        a, name = r.label
                        entry = {"file": file, "line": len(lines), "label": name,
                                 "start": hx(a), "end": hx(a)}  # fmt: skip
                        if r.local and not pick:  # (`label` as written, `name` for the outside)
                            entry |= {"label": r.local, "name": name}
                        lm.append(entry)

    def lines(self) -> int:
        return sum(len(v) for v in self.files.values())


def module_heads(facts: Any, name: Any) -> dict[str, tuple[str, str]]:
    """Module -> (title, purpose) from the architecture (`_program.architecture.modules`, in the
    architect's order), addresses in the purpose written as labels by `name`."""
    arch = (facts.semantics.get("_program") or {}).get("architecture") or {}
    out: dict[str, tuple[str, str]] = {}
    for m in arch.get("modules") or [] if isinstance(arch, dict) else []:
        if isinstance(m, dict) and m.get("name"):
            out[str(m["name"])] = (str(m.get("title") or ""), name(str(m.get("purpose") or "")))
    # (the final rewrite's own words for a file, the common file's among them)
    for ctx, c in tables.contexts(facts.semantics).items():
        h = c.get("file_header")
        if h:
            out[tree.FALLBACK if ctx == "shared" else ctx] = (h["title"], name(h["purpose"]))
    return out


def what(file: str, title: str) -> str:
    if file == tree.RESOURCES:
        return f"{title}: graphics, text and music{PLACED}"
    if file.startswith("unprocessed/"):
        what = (
            "memory nothing refers to" if file == tree.RAM else "bytes whose purpose is not known"
        )
        return f"{title}: {what}, kept as they are"
    if file == f"src/{tree.FALLBACK}.asm":
        return f"{title}: code and data that several modules share"
    return f"{title}: module {file.removeprefix('src/').removesuffix('.asm')}"


def file_head(
    out: Output, file: str, text: str, heads: dict[str, tuple[str, str]], home: Any
) -> None:
    """The first lines of a file: `#importonce`, the namespace of a module when there are
    several, and the module's title and purpose (else `text`)."""
    from rc64.render import homes, prose  # noqa: PLC0415

    out.emit(file, "#importonce")
    m = homes.module_of_file(file)
    if m and home.multi:
        out.emit(file, f".filenamespace {home.space[m]}")
    if m and m in heads:
        head, purpose = heads[m]
        out.emit(file, prose.DIVIDER)
        out.emit(file, f"// {head}" if head else f"// {m}")
        for ln in prose.wrap(purpose) if purpose else []:
            out.emit(file, ln)
        out.emit(file, prose.DIVIDER)
        return
    out.emit(file, f"// {text}")


SYSTEM_NOTES = {
    "src/io.asm": "chip registers and ROM entries",
    "src/const.asm": "named constants",
    "src/variables.asm": "cells outside the program and every zero-page name",
    tree.RESOURCES: "graphics, text and music",
    tree.UNKNOWN: "bytes whose purpose is not known",
    tree.RAM: "memory nothing refers to",
    f"src/{tree.FALLBACK}.asm": "code and data that several modules share",
}


def program_line(facts: Any, title: str) -> str:
    """What the program is, as the overview identified it: its name (or the file's), what kind of
    program, by whom and when."""
    d = ((facts.semantics.get("_program") or {}).get("overview") or {}).get("identification") or {}
    name = str(d.get("title") or title)
    if d.get("title") and d.get("status") != "identified":
        name += " (the program shows no title: the name is a guess)"
    if not d.get("kind"):
        return f"{name}: a Commodore 64 program"
    by = f" by {d['author'] or d['publisher']}" if d.get("author") or d.get("publisher") else ""
    if d.get("author") and d.get("publisher") and d["publisher"] != d["author"]:
        by += f", published by {d['publisher']}"
    year = f", {d['year']}" if d.get("year") else ""
    kind = str(d["kind"]).replace("_", " ")
    return f"{name}: a Commodore 64 {kind}{by}{year}"


PLACED = ", each at its original address"
ASSEMBLES = "// This source assembles to the bytes of {}."


def main_rows(
    out: Output,
    title: str,
    order: list[str],
    heads: dict[str, tuple[str, str]],
    line: str,
    placed: Any,
) -> None:
    """`main.asm`: the imports, modules in the architect's order (then any other module, then the
    fallback). The readable file starts with what the program is (`line`), gives each import's
    title and points to the memory map; the orig file holds the memory map (`MAP_MARK`)."""
    from rc64.render import layout, prose  # noqa: PLC0415

    known = list(heads)
    mods = [f for f in order if f.startswith("src/") and f != tree.RESOURCES]
    rank = {f"src/{m}.asm": i for i, m in enumerate(known)}
    last = (f"src/{tree.FALLBACK}.asm", f"src/{tree.DEFAULT_MODULE}.asm")
    mods.sort(key=lambda f: (f in last, rank.get(f, len(rank)), f))
    rest = [f for f in order if not f.startswith("src/")]
    files = ["src/io.asm", "src/const.asm", "src/variables.asm", *mods]
    if tree.RESOURCES in order:
        files.append(tree.RESOURCES)
    for ln in prose.wrap(line):
        out.emit("main.asm", ln, orig=None)
    out.emit("main.asm", ASSEMBLES.format(title), orig=None)
    out.emit("main.asm", "// The memory map is docs/MEMORY_MAP.md; every label's address is in "
             "build/main.sym.", orig=None)  # fmt: skip
    out.audit("main.asm", f"// {title}: rendered by rc64 from facts.json (orig: the audit copy)")
    out.audit("main.asm", "// Every line that produces bytes carries its original address in the "
              "comment.")  # fmt: skip
    out.audit("main.asm", MAP_MARK)
    out.emit("main.asm", "")
    if placed is not None:  # (None: the text an answer is asked about)
        line = f'#import "{layout.FILE}"'
        out.emit("main.asm", f"{line:<40}// where each piece lies in memory", orig=None)
        for ln in layout.text(title, placed):
            out.emit(layout.FILE, ln, orig=None)
    for f in [*files, *rest]:
        m = f.removeprefix("src/").removesuffix(".asm")
        note = heads[m][0] if m in heads and heads[m][0] else SYSTEM_NOTES.get(f, "")
        line = f'#import "{f}"'
        out.emit("main.asm", f"{line:<40}// {note}" if note else line, orig=line)

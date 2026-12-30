"""Semantics prose in the rendered source, and the line width (house style, Line width).

The renderer writes what `rc64 set` and `rc64 ai routines write` keep in `semantics.json`:

- a routine's or data object's `header` above its label, between two dividers (in the orig
  tree after the address line, `// 0164`, as the house header has it);
- `blocks` (block descriptions) as own lines above their instruction, at its indent;
- `comments` (inline, keyed by instruction) on the instruction's line, in place of the tool's
  note (the orig tree adds the address column after it; the address is in `build/linemap.json`);
- `review` items: the header's last section, `Review:`, one tagged item
  each (`CANDIDATES`, the names proposed, in the orig tree only); a rejected comment or block
  also as `// REJECTED: "<text>" - <reason> (<ids>)` lines above its instruction (an inline
  comment never carries the tag).

Headers and block descriptions wrap at `WIDTH` at word boundaries; a wrapped `- ` item goes on
two spaces in under its text. Nothing is cut: a single word longer than the line stays whole.
Inline comments never wrap. One whose line would pass `WIDTH` is refused when written
(`inline_too_long`); the renderer still never drops text, so a tool note too long for its line
(`opcode patched by ..., operand patched by ...`) becomes a block description above the
instruction, and so would an inline comment written before the rule.
"""

from __future__ import annotations

import re
import textwrap
from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.semantics import tables
from rc64.style.comments import normalise_header

WIDTH = 120
DIVIDER = "//" + "-" * (WIDTH - 2)
CODE_COL = 40  # where a line's comment starts
ADDR_COL = 84  # where the address (and bytes) column starts after a tool note
INDENT = "    "  # an instruction's indent


@dataclass
class Prose:
    headers: dict[int, str] = field(default_factory=dict)
    blocks: dict[int, str] = field(default_factory=dict)
    tried: dict[int, str] = field(default_factory=dict)  # names proposed: the orig tree's only
    inline: dict[int, str] = field(default_factory=dict)
    data: set[int] = field(default_factory=set)  # the headers of data, not of a routine


WORD = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")


def renames(facts: Any) -> dict[str, str]:
    """Tool name -> current name for every label a human or model renamed (label `tool_name`):
    prose written while a cell or routine still had its tool name (`zp_10`, `sub_8d16`) is
    rendered with the name it has now."""
    out = tables.names(facts) if hasattr(facts, "memo") else {}
    out = dict(out)  # (the pieces of a joined table, as places in it)
    for lab in facts.of("label"):
        old, new = lab.data.get("tool_name"), lab.data.get("name")
        if old and new and old != new:
            out[str(old)] = str(new)
    return out


def renamed(text: str, names: dict[str, str] | None) -> str:
    if not names:
        return text
    return WORD.sub(lambda m: names.get(m.group(0), m.group(0)), text)


CHIP = re.compile(r"( \()?(?<![\w$-])\$([0-9A-F]{4})\b(?![-\w])(\))?")


# evidence an answer put in its prose: a KB id, or a fact's (`(kb:topic:tape)`, `(xref:$0811)`)
CITED = re.compile(r"\s*[(\[](?:see )?(?:kb:|[a-z_]+:\$[0-9A-F]{4})[^()\[\]]*[)\]]")


def uncited(text: str) -> str:
    """The prose without citations in brackets: they are the store's, not the reader's (a review
    item keeps its evidence until it is settled)."""
    return CITED.sub("", text)


def chip_names(text: str, chips: dict[int, str]) -> str:
    """Chip registers written by their number said by name, as the code line says them; the number
    in brackets behind its own name goes (`SCROLY ($D011)`)."""

    def sub(m: re.Match[str]) -> str:
        name = chips.get(int(m.group(2), 16))
        if name is None:
            return m.group(0)
        if m.group(1) and m.group(3) and text[: m.start()].endswith(name):
            return ""
        return (m.group(1) or "") + name + (m.group(3) or "")

    return CHIP.sub(sub, text)


def read(semantics: dict[str, Any], names: dict[str, str] | None = None,
         chips: dict[int, str] | None = None) -> Prose:  # fmt: skip
    """Headers of routines (`r:`), data objects (`d:`) and variables (`v:`, a shared cell's
    uses), block descriptions and inline comments, by address; tool names in them replaced by
    the current names (`names`, from `renames`), chip registers by name (`chips`)."""
    p = _read(semantics)
    if names:
        for d in (p.headers, p.blocks, p.inline, p.tried):
            for a, t in d.items():
                d[a] = renamed(t, names)
    if chips:
        for d in (p.headers, p.blocks, p.inline, p.tried):
            for a, t in d.items():
                d[a] = chip_names(t, chips)
    return p


def _read(semantics: dict[str, Any]) -> Prose:
    p = Prose()
    for key, v in semantics.items():
        if isinstance(v, dict) and key[:2] == "v:" and v.get("header"):
            p.headers.setdefault(parse_hex(key[2:]), uncited(str(v["header"])))  # (uses)
            p.data.add(parse_hex(key[2:]))
        if not isinstance(v, dict) or key[:2] not in ("r:", "c:", "d:", "u:"):
            continue
        head = uncited(str(v["header"])) if v.get("header") else ""
        if head and key[0] == "r":
            head = normalise_header(head)
        review = v.get("review") or []
        names = [it for it in review if it.get("kind") == "CANDIDATES"]
        # (the names tried are a development note: no reader of the source needs them)
        if names and (key[0] != "c" or f"r:{key[2:]}" not in semantics):
            p.tried[parse_hex(key[2:])] = review_section(names)
        # (placed: above their instruction)
        section = [it for it in review if not _placed(it) and it not in names]
        if section:
            head = (head or "No draft name was accepted yet.") + "\n" + review_section(section)
        if head and (key[0] != "c" or f"r:{key[2:]}" not in semantics):
            p.headers[parse_hex(key[2:])] = head
            if key[0] in "du":
                p.data.add(parse_hex(key[2:]))
        for at, text in (v.get("blocks") or {}).items():
            p.blocks[parse_hex(at)] = uncited(str(text))
        for it in review:
            if _placed(it):
                a = parse_hex(it["at"])
                line = f'REJECTED: "{it["text"]}"' + _why(it)
                p.blocks[a] = line + (f"\n{p.blocks[a]}" if a in p.blocks else "")
        for at, text in (v.get("comments") or {}).items():
            p.inline[parse_hex(at)] = uncited(str(text))
    return p


def _placed(it: dict[str, Any]) -> bool:
    """A rejected comment or block: shown where it was written, not in `Review:`."""
    return it.get("kind") == "REJECTED" and bool(it.get("at")) and it.get("where") != "header"


def _why(it: dict[str, Any]) -> str:
    why = f" - {it['reason']}" if it.get("reason") else ""
    return why + (f" ({', '.join(it['evidence'])})" if it.get("evidence") else "")


def review_section(items: list[dict[str, Any]]) -> str:
    """The header's last section: one `- KIND: text` item per review item."""
    out = ["Review:"]
    for it in items:
        text = f'"{it["text"]}"' if it.get("kind") == "REJECTED" else str(it["text"])
        where = f" at {it['at']}" if it.get("at") else ""
        out.append(
            f"- {it['kind']}{where}: {text}" + (_why(it) if it["kind"] == "REJECTED" else "")
        )
    return "\n".join(out)


def wrap(text: str, indent: str = "") -> list[str]:
    """`text` as `//` lines of at most `WIDTH` characters at `indent`; an item's continuation
    lines sit two spaces in under its text, an indented line keeps its indent."""
    out: list[str] = []
    for raw in text.splitlines() or [""]:
        body = raw.rstrip()
        if not body.strip():
            out.append(f"{indent}//")
            continue
        lead = " " * (len(body) - len(body.lstrip()))
        hanging = body.lstrip().startswith(("- ", "REJECTED: "))
        sub = lead + ("  " if hanging else "")
        out += textwrap.wrap(
            body.lstrip(),
            WIDTH,
            initial_indent=f"{indent}// {lead}",
            subsequent_indent=f"{indent}// {sub}",
            break_long_words=False,
            break_on_hyphens=False,
        )
    return out


def address_line(out: Any, file: str, a: int, p: Prose) -> None:
    """Above a label: with a header, an empty line and the house layout (a divider, the header,
    a divider), with the address as four hex digits (`// 0164`) after the first divider in the
    orig tree; with none, the orig tree's `// $XXXX` line. The names
    proposed for it (`tried`) are the orig tree's."""
    header, tried = p.headers.get(a), p.tried.get(a)
    more = wrap(tried) if tried else []
    if header is None:
        out.audit(file, f"// {hx(a)}")
        for ln in more:
            out.audit(file, ln)
        return
    last = out.last(file) if hasattr(out, "last") else ""
    if last and not last.startswith(("*=", ".pseudopc")):
        out.emit(file, "")
    if a in p.data and len(wrap(header)) == 1:  # (one line about a table or a cell needs no frame)
        out.audit(file, f"// {a:04X}")
        _wrapped(out, file, header, "")
        for ln in more:
            out.audit(file, ln)
        return
    out.emit(file, DIVIDER)
    out.audit(file, f"// {a:04X}")  # (the house header's address line: four hex digits)
    _wrapped(out, file, header, "")
    for ln in more:
        out.audit(file, ln)
    out.emit(file, DIVIDER)


def block(out: Any, file: str, text: str | None) -> None:
    """A block description above an instruction, at its indent."""
    if text:
        _wrapped(out, file, text, INDENT)


def lines(out: Any, file: str, text: str) -> None:
    """Comment lines above a table's bytes, as they are."""
    for t in text.split("\n"):
        out.emit(file, f"{INDENT}{t}")


def _wrapped(out: Any, file: str, text: str, indent: str) -> None:
    """The wrapped lines, the first of them carrying the text as it was."""
    lines = wrap(text, indent)
    for i, line in enumerate(lines):
        out.emit(file, line, raw=None if i else (len(lines), text, indent))


def left(text: str) -> str:
    """The statement and the comment marker, the comment column padded."""
    body = f"{INDENT}{text}"
    return (f"{body:<{CODE_COL}}" if len(body) < CODE_COL - 1 else body + "  ") + "//"


def code_line(
    out: Any,
    file: str,
    text: str,
    where: str,
    span: tuple[int, int, str],
    note: str = "",
    prose: str = "",
) -> None:
    """One byte-emitting line: the statement and its comment (`prose`, an inline comment from
    semantics, else the tool's `note`). A comment that would take the readable line past `WIDTH`
    goes, whole, to a block description above it. The orig line adds the address column `where`
    after the comment (past `WIDTH` if it must: the orig tree is checked, not read)."""
    s, e, obj = span
    said = prose or note
    head = left(text)
    if said and len(f"{head} {said}") <= WIDTH:
        full = f"{head} {said}"
        out.emit(file, full, s, e, obj, orig=f"{full:<{ADDR_COL}} {where}", said=said)
        return
    if said:
        block(out, file, said)
    out.emit(file, f"{INDENT}{text}", s, e, obj, orig=f"{head} {where}")


def inline_room(text: str) -> int:
    """Characters an inline comment may take on the line of the statement `text`."""
    return WIDTH - len(left(text)) - 1


_CACHE: list[Any] = []  # (facts, renderer): one, the facts a check is running on


def room_at(facts: Any, a: int) -> int | None:
    """Characters an inline comment may take on the rendered line of the instruction at `a`
    (None when `a` is not an instruction, or renders as `.byte`)."""
    from rc64.cpu.decode import decode  # noqa: PLC0415
    from rc64.render import comments  # noqa: PLC0415
    from rc64.render.source import Renderer  # noqa: PLC0415

    if not _CACHE or _CACHE[0][0] is not facts:
        _CACHE[:] = [(facts, Renderer(facts))]
    r = _CACHE[0][1]
    d = r.ins.get(a)
    if d is None:
        return None
    shift = a - parse_hex(d.get("stored_at", hx(a)))
    ins = decode(lambda x: r.img.read(x - shift), a)
    txt = comments.argument_label(r, r.text(ins), a, ins.length, set(r.ins))
    return None if txt is None else inline_room(txt)

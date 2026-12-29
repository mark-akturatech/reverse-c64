"""The pages under `docs/` of a release.

`take` turns a page of the workspace into one for a stranger: lines about how it was made go, its
pictures stay when the release shows them, its "Still open" list goes. `build` gives the five
pages with what belongs into them (`merge`), and the pages that stay in the workspace:
`OPEN-QUESTIONS.md` and `VARIABLES.md`, written here from the records.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rc64.analyze.util import parse_hex
from rc64.clean.scrub import Scrub
from rc64.clean.view import Clean
from rc64.publish import merge
from rc64.publish.records import Book, first_sentence
from rc64.publish.source import Tree

# (page in the workspace, page in the release, what it holds): the order of the README's table
PAGES = (
    ("docs/WORKINGS.md", "WORKINGS.md", "how the program works, system by system, with its sound "
                                        "and data formats"),
    ("docs/INTERESTING.md", "INTERESTING.md", "tricks, tables worth changing, unused content"),
    ("docs/BUGS.md", "BUGS.md", "bugs in the original program and how each was tested"),
    ("docs/CHEATS.md", "CHEATS.md", "memory changes that change the program, tested on an "
                                    "emulator"),
    ("TERMINOLOGY.md", "TERMINOLOGY.md", "the words the source and the docs use"),
)  # fmt: skip
PICTURE = re.compile(r"^!\[([^\]]*)\]\(([^)]+\.png)\)\s*$")
NOTE = re.compile(r"\[\^\d+\]")
MADE = re.compile(r"\brc64\b|<!--.*-->|\.rc64/")
DROPPED_COLUMNS = {"status", "evidence"}
NOTES_HEAD = (
    "The notes say how each statement is known. An input such as `joystick` is a fixed sequence of "
    "stick or key presses, the same in every test; `idle` is none."
)
STAMP = re.compile(r"\b(\d{4}-\d\d-\d\d)T\d\d:\d\d:\d\d(?:\+00:00|Z)")  # (the day is enough)
MACHINE = re.compile(r"\brc64(?:'s|\u2019s) (?:own )?machine\b")
NOT_RUN = re.compile(r"^Not run yet:")


@dataclass
class Pages:
    files: dict[str, bytes] = field(default_factory=dict)  # release path -> contents
    open: list[tuple[str, str]] = field(default_factory=list)  # (page, question)
    images: dict[str, str] = field(default_factory=dict)  # content hash -> the release's picture
    stays: dict[str, bytes] = field(default_factory=dict)  # pages for the workspace's docs/


def take(text: str, page: str, root: Path, out: Pages) -> str:
    """The workspace page `text` as the release's `docs/<page>`."""
    lines = tool_lines(text.split("\n"))
    lines, still = _still_open(lines)
    out.open += [(page, q) for q in still]
    lines = _drop_columns(lines)
    done: list[str] = []
    shown: set[str] = set()
    heading, said = "", ""
    for ln in lines:
        m = PICTURE.match(ln)
        if m:
            pic = _picture(m.group(2), root, page, heading, said, out)
            at = pic.rpartition("(")[2]
            if pic and at not in shown:  # (a page shows a picture once)
                done.append(pic)
            shown.add(at)
            continue
        if ln.startswith("#"):
            heading = NOTE.sub("", ln.lstrip("# ")).strip()
        elif ln.strip() and not ln.startswith(("|", "`", "[^", "Where:")):
            said = NOTE.sub("", ln).strip()
        done.append(ln)
    got = "\n".join(done)
    got = got.replace("](../TERMINOLOGY.md)", "](TERMINOLOGY.md)")
    first = got.find("\n[^1]: ")
    if first >= 0:
        got = got[:first] + f"\n## Notes\n\n{NOTES_HEAD}\n" + got[first:]
    return re.sub(r"\n{3,}", "\n\n", got).rstrip("\n") + "\n"


def _picture(link: str, root: Path, page: str, heading: str, said: str, out: Pages) -> str:
    """The picture when it is one of the release's, "" for the others: the text says it all."""
    p = root / "docs" / link
    at = out.images.get(hashlib.sha256(p.read_bytes()).hexdigest()) if p.is_file() else None
    if at is None:
        return ""
    alt = (
        (heading if page == "BUGS.md" else first_sentence(said))
        .replace("[", "(")
        .replace("]", ")")
        .replace("`", "")
    )
    return f"![{alt}](../{at})"


def tool_lines(lines: list[str]) -> list[str]:
    """Without the paragraphs that say which command wrote the page."""
    out: list[str] = []
    fenced = False
    for ln in lines:
        fenced ^= ln.startswith("```")
        ln = MACHINE.sub("an emulated C64", ln)
        if not fenced and MADE.search(ln) and not ln.startswith(("|", "- ", "#", "[^")):
            kept = [s for s in re.split(r"(?<=[.])\s+", ln) if not MADE.search(s)]
            ln = "" if ln.startswith("<!--") else " ".join(kept)
        if NOT_RUN.match(ln):
            ln = "Not checked on an emulator yet."
        ln = STAMP.sub(r"\1", ln)
        out.append(ln)
    return out


def _still_open(lines: list[str]) -> tuple[list[str], list[str]]:
    """The page without its open questions (`Still open`, `Open questions`), and those."""
    out: list[str] = []
    asked: list[str] = []
    inside = False
    for ln in lines:
        if ln.startswith(("## ", "[^")):
            inside = ln.strip() in ("## Still open", "## Open questions")
        if not inside:
            out.append(ln)
        elif ln.startswith("- "):
            asked.append(ln[2:].strip())
        elif ln.startswith("  ") and asked:
            asked[-1] += " " + ln.strip()
    return out, asked


def _drop_columns(lines: list[str]) -> list[str]:
    """Tables without the columns that hold the workspace's own state."""
    out: list[str] = []
    gone: list[int] = []
    for i, ln in enumerate(lines):
        if not ln.startswith("|"):
            gone = []
            out.append(ln)
            continue
        cells = re.split(r"(?<!\\)\|", ln.strip())[1:-1]
        if not gone and i + 1 < len(lines) and re.match(r"^\|[\s:|-]+$", lines[i + 1]):
            gone = [k for k, c in enumerate(cells) if c.strip().lower() in DROPPED_COLUMNS]
            if not gone:
                gone = [-1]
        kept = [c for k, c in enumerate(cells) if k not in gone]
        out.append("|" + "|".join(kept) + "|")
    return out


# ---- the pages written here ---------------------------------------------------------------------


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def variables(b: Book) -> str | None:
    rows = b.variables()
    if not rows:
        return None
    out = [f"# {b.title}: variables", "",
           "Every variable of the program that has a name. Addresses are the original "
           "program's."]  # fmt: skip
    for head, lo, hi in (("Zero page", 0, 0x100), ("Below the program's screen and "
                                                   "code", 0x100, 0x400),
                         ("Main memory", 0x400, 0x10000)):  # fmt: skip
        mine = [r for r in rows if lo <= r[0] < hi]
        if mine:
            out += [
                "",
                f"## {head}",
                "",
                "| Address | Name | What it holds |",
                "| --- | --- | --- |",
            ]
            out += [
                f"| `${a:0{2 if a < 0x100 else 4}X}` | `{n}` | {_cell(w)} |" for a, n, w in mine
            ]
    return "\n".join(out) + "\n"


CUT = (
    ("unreached_code", "Code nothing calls", ""),
    ("text_never_shown", "Text that is never shown", ""),
    ("never_read", "Data nothing reads",
     "No instruction reads these bytes or takes their address."),
    ("entries_never_indexed", "Table entries never used", ""),
)  # fmt: skip


def cut(b: Book, tree: Tree) -> str | None:
    """What today's facts list as unused, each row with what its record says it is."""
    from rc64.ai import data_cut  # noqa: PLC0415

    run = {parse_hex(a) for r in b.facts.of("routine")
           for a in [*r.data["blocks"], *(r.data.get("shared") or [])]}  # fmt: skip
    # (an island is found before the last routines are: one that a routine runs is no cut code)
    items = [i for i in data_cut.gather(b.facts, b.sem) if i["kind"] != "unreached_code"
             or not any(parse_hex(i["start"]) <= a <= parse_hex(i["end"])
                        for a in run)]  # fmt: skip
    if not items:
        return None
    page = b.ws.docs_dir / "CUT-CONTENT.md"
    shown = page.read_text(encoding="utf-8") if page.is_file() else ""
    named = dict(re.findall(r"^\| `(\$[0-9A-F]{4})-[^|]*\| ([^|]+?) \|", shown, flags=re.M))
    source = set(re.findall(r"\w+", " ".join(t.decode("utf-8") for f, t in tree.files.items()
                                             if f.endswith(".asm"))))  # fmt: skip
    # (part of a table that was named as a whole since: the code reads the table)
    items = [i for i in items if i["kind"] != "never_read"
             or "+" not in named.get(i["start"], "")]  # fmt: skip
    if not items:
        return None
    out = ["As far as the code shows. Addresses are the original program's."]
    known = {k for k, _h, _s in CUT}
    for kind, head, says in (*CUT, ("", "Other", "")):
        mine = [i for i in items if i["kind"] == kind or not kind and i["kind"] not in known]
        if not mine:
            continue
        out += ["", f"## {head}", "", *([says, ""] if says else []),
                "| Where | Name | What it is |", "| --- | --- | --- |"]  # fmt: skip
        for i in mine:
            tried = (b.names.at.get(parse_hex(i["start"])), named.get(i["start"]), i.get("label"))
            name = next((n for n in tried if n and n.split("+")[0] in source), "")
            out.append(f"| `{i['start']}`-`{i['end']}` | {f'`{name}`' if name else ''} "
                       f"| {_cell(_cut_says(b, i))} |")  # fmt: skip
    return "\n".join(out) + "\n"


def _cut_says(b: Book, i: dict[str, Any]) -> str:
    text = b.text(i["text"])
    if i["kind"] == "unreached_code":
        m = re.match(r"(\d+) instructions", text)
        return f"{m.group(1)} instructions" if m else "code"
    if i["kind"] == "entries_never_indexed":
        return text.replace("no access reaches", "are never used")
    rec = b.sem.get(str(i.get("object"))) or {}
    whole = i["start"] == str(i.get("object") or "")[2:]
    if whole and rec.get("purpose"):
        return b.text(rec["purpose"])
    return "" if i["kind"] == "never_read" else text


def reread(b: Book) -> bool:
    """The final rewrite has read the whole program again, every routine with its open questions."""
    from rc64.style import tool_names  # noqa: PLC0415

    return bool((b.program.get("rewrite") or {}).get("contexts")) and not tool_names.partial(
        b.facts
    )


def analysts(b: Book) -> tuple[list[tuple[str, str]], int]:
    """(place, question) the analysts left at single routines and cells, and how many are taken as
    answered: the final rewrite read their subject again and kept no question about it."""
    from rc64.ai import docs_packet  # noqa: PLC0415

    out, settled = [], 0
    again = reread(b)
    for q in docs_packet.open_questions(b.ws, b.facts.semantics):
        key = str(q["subject"]).replace("cell:", "v:").replace("data:", "d:")
        if (again or (b.sem.get(key) or {}).get("status") == "final") and q.get(
            "kind"
        ) != "unsettled_name":
            settled += 1
            continue
        kept = [s for s in re.split(r"(?<=[.?])\s+", b.text(q["question"])) if not _tool_talk(s)]
        if kept:
            at = b.cites(q["cites"])
            out.append((b.place(key) or "The program",
                        " ".join(kept) + (f" (See {at}.)" if at else "")))  # fmt: skip
        else:
            settled += 1
    return out, settled


def _tool_talk(s: str) -> bool:
    from rc64.style import wording  # noqa: PLC0415

    return bool(wording.tool_words(s)) or bool(re.search(r"\b(?:packet|facts|the tools)\b", s))


def questions(b: Book, pages: Pages, tree: Tree) -> str:
    """`OPEN-QUESTIONS.md`: what the pages, the source and the analysts left open."""
    out = [f"# {b.title}: open questions", "",
           "What is not settled. Anybody who can answer one of these is welcome to it. Addresses "
           "are "
           "the original program's."]  # fmt: skip
    asked = {q: p for p, q in reversed(pages.open)}
    for page in dict.fromkeys(p for p, _q in pages.open):
        out += ["", f"## From [{page}]({page})", ""]
        cites = _cited(b, page)
        out += [f"- {q}" + (f" (See {cites[q]}.)" if cites.get(q) else "")
                for q, p in reversed(asked.items()) if p == page]  # fmt: skip
    marks = [r for r in tree.remarks if r.kind in ("open", "uncertain")]
    if marks:
        out += ["", "## Remarks on the source", ""]
        out += [f"- `{r.place or Path(r.file).stem}` in `{r.file}`: {r.text}" for r in marks]
    single, _n = analysts(b)
    if single:
        out += ["", "## About single routines and variables", ""]
        out += [f"- {place}: {q}" for place, q in single]
    gone = [r for r in tree.remarks if r.kind == "rejected"]
    if gone:
        out += ["", "## Readings that were considered and rejected", ""]
        out += [f"- `{r.place or Path(r.file).stem}` in `{r.file}`: {r.text}" for r in gone]
    if len(out) == 3:
        out += ["", "Nothing is open."]
    return "\n".join(out) + "\n"


def _cited(b: Book, page: str) -> dict[str, str]:
    """Question (as the page shows it) -> the addresses it rests on."""
    doc = b.doc(page.removesuffix(".md").lower())
    return {b.text(q["question"]): b.cites(q.get("cites") or [])
            for q in doc.get("open_questions") or []}  # fmt: skip


def count_open(text: str) -> int:
    head = text.split("\n## Readings that were considered", 1)[0]
    return sum(ln.startswith("- ") for ln in head.split("\n"))


def _page(b: Book, src: str, name: str, out: Pages) -> str:
    p = b.ws.root / src
    text = p.read_text(encoding="utf-8") if p.is_file() else ""
    if isinstance(b.ws, Clean):  # (the words' page is the workspace's, whatever was removed)
        text = Scrub(b.ws.state).text(text)
    return take(text, name, b.ws.root, out) if text else ""


def build(b: Book, tree: Tree, shots: dict[str, str], sid: str | None,
          tracks: list[dict[str, Any]]) -> Pages:  # fmt: skip
    """The five pages and those that stay in the workspace. `shots`: content hash -> the release's
    picture; `sid`: its sound file."""
    from rc64.style import wording  # noqa: PLC0415

    out = Pages(images=shots)
    got = {name: _page(b, src, name, out) for src, name, _what in PAGES}
    sound = merge.sound(_page(b, "docs/SOUND.md", "SOUND.md", out), tracks, sid)
    for name, title, text in (
        ("WORKINGS.md", merge.SOUND, sound),
        ("INTERESTING.md", merge.UNUSED, cut(b, tree) or ""),
        *((n, merge.OTHERS, merge.published(b, n)) for _s, n, _w in PAGES),
    ):
        if text.strip():
            page = got[name] or f"# {b.title}\n"
            got[name] = merge.insert(page, title, text, "s")
    there = {n for n, text in got.items() if text}
    for name, text in got.items():
        if text:
            out.files[f"docs/{name}"] = wording.page(merge.relink(text, there)).encode()
    for name, page_ in (("OPEN-QUESTIONS.md", questions(b, out, tree)),
                        ("VARIABLES.md", variables(b))):  # fmt: skip
        if page_:
            out.stays[name] = wording.page(page_).encode()
    return out

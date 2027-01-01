"""The README of a release: the same sections in the same order for every
program, each statement from a settled record with a note that says where it comes from. A section
with nothing in it is left out.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rc64 import restore
from rc64.ai import archive, music, scores
from rc64.publish import merge, standard
from rc64.publish.pages import PAGES
from rc64.publish.records import Book, guessed
from rc64.publish.resources import tracks
from rc64.publish.runnable import Plan

VERSION = "5.25"
HOW = {"Observed": "tested on an emulator", "Observed, forced": "tested on an emulator, with the "
       "machine first put into the state it needs", "Code": "read from the code",
       "Conclusion": "concluded from the code"}  # fmt: skip
DOC_FILES = {"workings": "WORKINGS.md", "interesting": "INTERESTING.md", "bugs": "BUGS.md"}
HINT = re.compile(
    r" \([^)]*[/`][^)]*\)"
)  # the command that would do it: for the owner, not a reader
MISSING_HEAD = "This is a draft. The work on the program is not finished"


@dataclass
class Facts:
    """What the README states about the files, measured by the caller."""

    plan: Plan
    exact: str  # file names
    runs: str
    sha256: str  # of what main.asm gives
    original: str  # of the program the source was made from
    size: int
    files: list[str]  # every other path of the release
    pictures: list[tuple[str, str]]  # (path, caption), the first one leads
    sheets: list[tuple[str, str]]
    seen: bool  # the program was seen to run
    removed: set[str] = field(default_factory=set)  # what is not in the source: crack, other
    missing: list[str] = field(default_factory=list)  # a draft
    crt: str = ""  # what `cartconv` calls the kind of cartridge a `.crt` is

    @property
    def lead(self) -> tuple[str, str] | None:
        return self.pictures[0] if self.pictures else None


def anchor(title: str) -> str:
    """GitHub's anchor of a heading."""
    return re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-")


class Notes:
    """Footnotes, one per set of sources."""

    def __init__(self, b: Book) -> None:
        self.b = b
        self.claims = b.claims()
        self.rows: list[str] = []

    def mark(self, cites: list[str]) -> str:
        says = self.says(cites)
        if not says:
            return ""
        if says not in self.rows:
            self.rows.append(says)
        return f"[^{self.rows.index(says) + 1}]"

    def says(self, cites: list[str]) -> str:
        pages: dict[str, list[str]] = {}
        own, code = False, False
        web: list[str] = []
        for c in dict.fromkeys(str(x) for x in cites):
            if c.startswith("claim:"):
                cl = self.claims.get(c.removeprefix("claim:"))
                f = DOC_FILES.get(str(cl["doc"])) if cl else None
                if cl and f:
                    sec = str(cl["section"])
                    how = HOW.get(str(cl.get("label")), HOW["Code"])
                    hows = pages.setdefault(f"[{sec}](docs/{f}#{anchor(sec)})", [])
                    hows += [how] if how not in hows else []
            elif c.startswith("research:"):
                items = self.b.research.get("items") or []
                n = int(c.split(":")[1])
                web += items[n].get("sources") or [] if n < len(items) else []
            elif c == "overview":
                own = True
            else:
                code = True
        out = []
        if own:
            out.append("the program's own text and pictures")
        out += [f"{link} ({_how(hows)})" for link, hows in pages.items()]
        if web:
            out.append(f"[published sources](#published-sources) ({', '.join(dict.fromkeys(web))})")
        if code and not out:
            out.append("the program's code")
        return "; ".join(out)

    def block(self) -> list[str]:
        return [f"[^{i}]: {_upper(r)}." for i, r in enumerate(self.rows, 1)]


def _how(hows: list[str]) -> str:
    """`Observed` and `Observed, forced` together are one thing said once."""
    order = [h for h in HOW.values() if h in hows]
    if HOW["Observed"] in order and HOW["Observed, forced"] in order:
        order.remove(HOW["Observed"])
        order[0] = (
            "tested on an emulator, in part with the machine first put into the state it needs"
        )
    return "; ".join(order)


def _upper(s: str) -> str:
    return s[:1].upper() + s[1:]


def _paragraph(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _linked(text: str) -> str:
    """Page names in prose as links into docs/."""
    names = "|".join(re.escape(p[1]) for p in PAGES)
    return re.sub(rf"(?<![\[/`\w])({names})", r"[\1](docs/\1)", text)


def editor(b: Book) -> dict[str, Any]:
    rec = b.program.get("publish")
    return rec if isinstance(rec, dict) else {}


def opening(b: Book, notes: Notes) -> list[str]:
    """What the program is: the editor's words, else the first section of the docs' own opening."""
    said = editor(b).get("opening")
    if not said:
        secs = b.doc("readme").get("sections") or []
        said = [c for c in secs[0]["claims"] if not c.get("dropped")] if secs else []
    out: list[str] = []
    for c in said:
        out += [_linked(_paragraph(b.text(c["text"]))) + notes.mark(c.get("cites") or []), ""]
    return out


def identity(b: Book) -> list[str]:
    out = ["## The original", "", "| | | Where this comes from |", "| --- | --- | --- |"]
    who = music.row(b.program)
    out += [f"| {what} | {value} | {source} |" for what, value, source in
            [*b.identity(), *([who] if who else [])] if value != "unknown"]  # fmt: skip
    return [*out, ""]


def origin(b: Book, f: Facts) -> list[str]:
    """The file the source gives back, and what is known of its way here."""
    prov = b.ws.project().get("provenance") or {}
    p = f.plan
    out = []
    if p.state is not None:
        text = "The source was made from the memory of a running machine"
        if prov.get("route") == "program_start":
            text += (", taken at the first instruction of the program itself"
                     f" (`{prov.get('entry')}`)")  # fmt: skip
        out.append(text + ".")  # (what stood in front stays in the workspace: RELEASE-LAYOUT.md)
        put = restore.said(prov)
        if put:
            out += ["", put]
        changes = (prov.get("changes") or {}).get("pokes") or []
        if changes and "crack" not in f.removed:
            out += ["", "The program was changed before it was packed: "
                    + ", ".join(f"`{c}`" if isinstance(c, str) else _change(c) for c in changes)
                    + ". These changes are part of the source."]  # fmt: skip
        elif prov.get("route") == "program_start" and not changes and not put:
            out += ["", "Changes made to the program before it was packed cannot be seen: there "
                        "is no "
                    "unchanged original to compare with."]  # fmt: skip
    elif p.kind == "cartridge":
        text = f"The source was made from a cartridge image of {f.size:,} bytes."
        if prov.get("route") == "cartridge":
            text += " The cartridge was taken back out of a program file that held a copy of it."
        out.append(text)
        put = restore.said(prov)
        if put:
            out += ["", put]
    else:
        out.append(f"The source was made from a program file of {f.size:,} bytes that loads at "
                   f"`${p.load:04X}` and ends at `${p.end - 1:04X}`. It may differ from the "
                   "first release: somebody can have changed or unpacked it before.")  # fmt: skip
    out += [
        "",
        f"SHA-256 of {'the memory' if p.state is not None else 'the original'}: `{f.original}`",
    ]
    orig = prov.get("original") if isinstance(prov.get("original"), dict) else None
    if orig and orig.get("sha256"):
        out[-1] += f"; of the file it was taken from: `{orig['sha256']}`"
    return [*out, ""]


def _change(c: dict[str, Any]) -> str:
    at = c.get("addr") or c.get("at") or c.get("start") or "?"
    return f"`{at}`"


def running(b: Book, f: Facts, notes: Notes) -> list[str]:
    out = ["## Running it", ""]
    if f.plan.kind == "cartridge":
        first = f"[Build](#building-it) `{f.runs}`, then attach it" if f.crt else (
            f"Attach `{f.runs}`")  # fmt: skip
        out += [f"{first} as a cartridge: `x64sc -cartcrt {f.runs}` with "
                "[VICE](https://vice-emu.sourceforge.io/).", ""]  # fmt: skip
    else:
        out += [f"Open `{f.runs}` in [VICE](https://vice-emu.sourceforge.io/):", "", "```",
                f"x64sc {f.runs}", "```", ""]  # fmt: skip
        out += [f"On a real C64, copy the file to a disk, then "
                f"`LOAD\"{Path(f.runs).stem.upper()[:16]}\",8,1` "
                "and `RUN`.", ""]  # fmt: skip
    if not f.seen:
        out += ["This has not been tried on an emulator yet.", ""]
    rows = editor(b).get("controls") or []
    if rows:
        out += ["### Controls", "", "| Input | What it does |", "| --- | --- |"]
        out += [f"| {_cell(b.text(r['input']))} | {_cell(b.text(r['does']))}"
                f"{notes.mark(r.get('cites') or [])} |" for r in rows]  # fmt: skip
        out.append("")
    return out


def _cell(t: str) -> str:
    return t.replace("|", "\\|")


def building(f: Facts) -> list[str]:
    p = f.plan
    out = ["## Building it", "",
           "You need Java and [KickAssembler](https://theweb.dk/KickAssembler/) "
           f"(made with version {VERSION})"
           + (", and `cartconv`, which comes with VICE." if f.crt else "; nothing else.")
           + " In this directory:", "", "```"]  # fmt: skip
    if f.crt:
        name = Path(f.runs).stem.replace("-", " ").title()
        out += [f"java -jar KickAss.jar main.asm -binfile -o {standard.ROM}",
                f'cartconv -p -t {f.crt} -n "{name}" -i {standard.ROM} -o {f.runs}']  # fmt: skip
    else:
        out += [f"java -jar KickAss.jar main.asm -o {f.exact}"]
    if p.two:
        out += [f"java -jar KickAss.jar run.asm -o {f.runs}"]
    out += ["```", ""]
    whole = "the original program byte for byte" if not f.removed else "the program"
    if p.kind == "packed":
        out += [f"The first line gives `{f.exact}`, {whole} as it lies in memory. {p.why} "
                f"The second line packs it into `{f.runs}`, which "
                + ("sets up what the program needs and starts it." if p.state is not None else
                   "unpacks the same bytes to the same place and starts them."), "",
                "Change the source, run both lines, and the changed program is in "
                f"`{f.runs}`.", ""]  # fmt: skip
    elif f.crt:
        out += ["The first line gives the cartridge's memory, and the second puts it into an "
                "emulator's cartridge file.", ""]  # fmt: skip
    elif p.kind == "cartridge":
        out += [f"This gives the cartridge's memory; `{f.runs}` holds the same bytes in an "
                "emulator's cartridge file.", ""]  # fmt: skip
    else:
        out += [f"This gives `{f.runs}`, {whole}.", ""]
    made = "the build lines make it" if f.crt or p.kind != "cartridge" else "only its source is"
    out += [f"The program itself is not in the repository: {made}.", ""]
    if f.crt:
        out += [f"To check your build, run `java -jar KickAss.jar main.asm -o {f.exact}`:", ""]
    out += [f"SHA-256 of `{f.exact}` from the unchanged source: `{f.sha256}`", ""]  # fmt: skip
    return out


def removed(f: Facts) -> list[str]:
    """What the source does not hold of the original."""
    if not f.removed:
        return []
    what = []
    if "crack" in f.removed:
        what.append("the code and text that a crack had added were removed, and what it had "
                    "overwritten was put back where the original bytes are known")  # fmt: skip
    if "other" in f.removed:
        what.append("bytes that nothing in the program uses were removed")
    said = "; ".join(what)
    return [f"{_upper(said)}. Everything else is the original's, and the program was compared "
            "with it step by step and on an emulator.", ""]  # fmt: skip


def layout(b: Book, f: Facts) -> list[str]:
    out = ["## The source", ""]
    mods = {str(m["name"]): _paragraph(b.text(m.get("title") or m.get("purpose") or ""))
            for m in b.modules()}  # fmt: skip
    rows = [("main.asm", "Includes the others in the order they lie in memory")]
    rows += [("run.asm", f"Makes `{f.runs}`")] if "run.asm" in f.files else []
    main = (b.ws.root / "main.asm").read_text(encoding="utf-8")
    said = dict(re.findall(r'^#import "([^"]+)"\s*// (.+)$', main, flags=re.M))
    for p in f.files:
        if p.startswith("src/") and p.endswith(".asm"):
            stem = Path(p).stem
            rows.append((p, _upper(mods.get(stem) or said.get(p) or stem.replace("_", " "))))
    out += ["| File | What it holds |", "| --- | --- |"]
    out += [f"| [`{p}`]({p}) | {_cell(w)} |" for p, w in rows]
    if any(p.startswith("assets/") for p in f.files):
        out.append("| `assets/` | Graphics and other data the source imports |")
    return [*out, ""]


def contents(f: Facts) -> list[str]:
    """The pages, with what each holds."""
    got = [(name, what) for _src, name, what in PAGES if f"docs/{name}" in f.files]
    if not got:
        return []
    out = ["## Documentation", "", "| Page | What it holds |", "| --- | --- |"]
    return [*out, *(f"| [{n}](docs/{n}) | {w} |" for n, w in got), ""]


def media(b: Book, f: Facts) -> list[str]:
    out = [f"- [{c}]({p})" for p, c in f.pictures[1:]]
    out += [f"- [{Path(p).name}]({p}): {c}" for p, c in f.sheets]
    sid = next((p for p in f.files if p.endswith(".sid")), None)
    if sid:
        n = len(tracks(b))
        what = f"its {n} tunes and sound effects" if n > 1 else "its sound"
        lengths = sid.removesuffix(".sid") + ".songlengths"
        more = f", with [the length of each]({lengths})" if lengths in f.files else ""
        out.append(f"- [{Path(sid).name}]({sid}): {what} for a SID player such as `vsid`{more}")
        out += music.lines(b.program)
    return ["## Pictures and sound", "", *out, ""] if out else []


def credits_(b: Book) -> list[str]:
    who = {w: v for w, v, s in b.identity() if v != "unknown" and not guessed(v, s)}
    made = who.get("Author")
    out = ["## Credits", ""]
    line = f"The program was made by {made}" if made else "The program does not say who made it"
    if who.get("Publisher") and who["Publisher"] != made:
        line += f"{' and' if made else '. It was'} published by {who['Publisher']}"
    if (made or who.get("Publisher")) and who.get("Year"):
        line += f" ({who['Year']})"
    out += [line + ". This directory holds its code and data, taken from the finished program; the "
            "names, comments and pages were added."]  # fmt: skip
    return [*out, "", *archive.lines(b.program)]


def made(f: Facts) -> list[str]:
    same = (
        "The assembled source was compared with the program and is the same byte for byte."
        if not f.removed
        else "The source was first made to give the original byte for byte; then what is named "
        "above was removed."
    )
    text = (
        "This is not the source the program was written from. It was worked out from the finished "
        "program with rc64, a set of analysis tools, and an AI model (Claude) that chose the "
        f"names and wrote the comments and pages. {same} Statements marked as tested were tried "
        "on an emulator; the others are readings of the code, and names are the reader's choice, "
        "not the original author's."
    )
    return ["## How this was made", "", text, ""]


def build(b: Book, f: Facts) -> str:
    notes = Notes(b)
    out = [f"# {b.title}", ""]
    if f.missing:
        out += [
            f"> **{MISSING_HEAD}:**",
            ">",
            *(f"> - {HINT.sub('', _paragraph(m))}" for m in f.missing),
            "",
        ]
    out += [f"The source of {b.title}, {b.says()}, worked out from the finished program: it "
            + ("assembles to the same bytes" if not f.removed else "assembles to the program")
            + ", with its routines and variables named and explained."
            if not f.missing else
            f"The source of {b.title}, {b.says()}, worked out from the finished "
            f"program."]  # fmt: skip
    out += [""]
    if f.lead:
        out += [f"![{f.lead[1]}]({f.lead[0]})", ""]
    out += opening(b, notes)
    out += scores.lines(b.program)
    out += running(b, f, notes)
    out += building(f)
    out += layout(b, f)
    out += contents(f)
    out += media(b, f)
    out += identity(b)
    out += origin(b, f)
    out += removed(f)
    out += credits_(b)
    out += merge.readme_sources(b)
    out += made(f)
    out += notes.block()
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).rstrip("\n") + "\n"

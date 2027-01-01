"""The doc pages as Markdown: WORKINGS.md, INTERESTING.md, BUGS.md
and docs/README.md from their records, in the shape of a finished reverse's docs (owner,
2026-12-15): prose in sections with each claim's evidence as a footnote, bugs split into the
ones a player sees and the ones they probably won't, a docs index, and "Still open" last.
"""

from __future__ import annotations

from typing import Any

from rc64.ai import docs_code, docs_packet
from rc64.ai.docs_write import (
    NOTHING,
    ORIGINAL,
    Shown,
    _all,
    _title,
    evidence,
    shows_block,
    still_open,
)
from rc64.facts import Facts
from rc64.store.workspace import Workspace

INDEX = (  # (file under docs/ or the workspace root, what it holds)
    ("WORKINGS.md", "how the program works, system by system"),
    (
        "INTERESTING.md",
        "the clever parts with their code, how its developer worked, unused features",
    ),
    ("BUGS.md", "bugs in the original program and how each was tested"),
    ("CHEATS.md", "memory changes that change the game, and which were tested on VICE"),
    ("TERMINOLOGY.md", "the words the source and the docs use"),
    ("SOURCE_GUIDE.md", "the source files, a reading order and how the modules depend"),
    ("PATTERNS.md", "recurring techniques and idioms, per subsystem"),
    ("MEMORY_MAP.md", "what every address range holds"),
    ("CUT-CONTENT.md", "content in the program that is never used"),
    ("DATA_FORMATS.md", "the formats of the program's data"),
    ("ASSETS.md", "graphics and other resources"),
)


class Notes:
    """Footnotes in order of first use."""

    def __init__(self, sh: Shown) -> None:
        self.sh = sh
        self.rows: list[str] = []
        self.seen: set[str] = set()  # (pictures the page shows)

    def mark(self, c: dict[str, Any]) -> str:
        self.rows.append(evidence(c, self.sh))
        return f"[^{len(self.rows)}]"

    def lines(self) -> list[str]:
        if not self.rows:
            return []
        return ["", *(f"[^{i}]: {r}" for i, r in enumerate(self.rows, 1))]


def _picture(c: dict[str, Any], seen: set[str], ws: Workspace) -> list[str]:
    """A confirmed test's picture, once per page: one the page already shows is left out."""
    import hashlib  # noqa: PLC0415

    pic = (c.get("result") or {}).get("picture")
    if not pic or (c.get("result") or {}).get("verdict") != "confirmed":
        return []
    p = ws.root / pic
    sig = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else pic
    if sig in seen:
        return []
    seen.add(sig)
    return ["", f"![{c['id']}]({pic.removeprefix('docs/')})"]


def _sections(rec: dict[str, Any], sh: Shown, notes: Notes, facts: Facts) -> list[str]:
    out = []
    files = docs_code.source(sh.ws.root)
    for sec in rec.get("sections") or []:
        shown = [c for c in sec.get("claims") or [] if not _out(c)]
        if not shown:
            continue
        out += ["", f"## {sh.text(sec['title'])}"]
        if sec.get("intro"):
            out += ["", sh.text(sec["intro"])]
        for c in shown:
            # (a readme line sums up claims that carry their own notes in their docs)
            mark = "" if c["id"].startswith("readme-") else notes.mark(c)
            out += ["", f"{sh.text(c['text'])}{mark}", *docs_code.block(c, facts, files),
                    *shows_block(c, facts), *_picture(c, notes.seen, notes.sh.ws)]  # fmt: skip
    return out


def _out(c: dict[str, Any]) -> bool:
    gone = c.get("dropped") or c.get("withdrawn")
    return bool(gone) or (c.get("result") or {}).get("verdict") == "refuted"


def module_table(facts: Facts, sh: Shown) -> list[str]:
    from rc64.render.output import module_heads  # noqa: PLC0415

    heads = module_heads(facts, lambda t: t)  # (as the source files say it)
    arch = docs_packet.program(facts.semantics).get("architecture")
    mods = arch.get("modules") or [] if isinstance(arch, dict) else []
    if not mods:
        return []
    out = ["", "| Module | What it does | Routines |", "| --- | --- | --- |"]
    for m in mods:
        out.append(f"| `{m.get('name')}` | {sh.text(heads.get(str(m.get('name')), ('', ''))[1])} | "
                   f"{len(m.get('routines') or [])} |")  # fmt: skip
    return out


def page(ws: Workspace, facts: Facts, doc: str, rec: dict[str, Any], sh: Shown) -> str:
    title = docs_packet.TITLES[doc].format(title=_title(facts.semantics))
    title = title[:1].upper() + title[1:]
    notes = Notes(sh)
    out = [f"# {title}", ""]
    if doc == "workings":
        out += [f"How the program works and where to find the code. {ORIGINAL} Each statement "
                "ends with a note saying how it is known: Observed (seen on VICE), Code (read "
                "from the instructions) or Conclusion (inferred from what the code is for).",
                *module_table(facts, sh)]  # fmt: skip
        out += _sections(rec, sh, notes, facts)
    elif doc == "interesting":
        out += [f"The clever parts of the program and how they work, how its developer worked as "
                f"far as the code shows it, and things worth changing. {ORIGINAL} Code is from the "
                "source here; tables show the original bytes."]  # fmt: skip
        out += _sections(rec, sh, notes, facts)
    elif doc == "bugs":
        out += bug_lines(rec, sh, notes)
    else:
        out += readme_lines(ws, rec, sh, notes, facts)
    still = still_open(rec, sh, ws)
    pages = docs_packet.program(sh.sem).get("docs") or {}
    asks = {d: (pages.get(d) or {}).get("open_questions") or [] for d in docs_packet.DOCS}
    there = [docs_packet.FILES[d] for d, qs in asks.items() if any(
        not q.get("withdrawn") for q in qs)]  # fmt: skip
    if still and still[-1] == NOTHING and there:  # (what is open stands on another page)
        still[-1] = f"The open questions are in {', '.join(there)}."
    out += still
    out += notes.lines()
    return "\n".join(out) + "\n"


def _bug(b: dict[str, Any], sh: Shown, notes: Notes) -> list[str]:
    where = ", ".join(f"`{w}`" for w in b.get("where") or [])
    out = ["", f"### {sh.text(b['title'])}{notes.mark(b)}", "", sh.text(b["what"]), "",
           sh.text(b["why"])]  # fmt: skip
    if where:
        out += ["", f"Where: {where}."]
    return out + _picture(b, notes.seen, notes.sh.ws)


def bug_lines(rec: dict[str, Any], sh: Shown, notes: Notes) -> list[str]:
    bugs = rec.get("bugs") or []
    kept = [b for b in bugs if b["verdict"] == "kept" and not _out(b)]

    def seen(b: dict[str, Any]) -> bool:
        return (b.get("result") or {}).get("verdict") == "confirmed"

    # (what a player would notice first; then what play itself showed; then the writer's order)
    order = sorted(kept, key=lambda b: (b.get("visible") != "yes",
                                        bool((b.get("result") or {}).get("forced"))))  # fmt: skip
    out = [
        f"Bugs found in the original program. {ORIGINAL} Each bug says how it was tested on "
        "VICE: reproduced from the program's own start and input, reproduced only with the "
        "machine put into the state the bug needs (forced), or not reproduced (suspected)."
    ]
    groups = (
        ("Bugs you can see", [b for b in order if seen(b) and b.get("visible") == "yes"]),
        ("Bugs you probably won't notice",
         [b for b in order if seen(b) and b.get("visible") != "yes"]),
        ("Suspected bugs (not reproduced)", [b for b in order if not seen(b)]),
    )  # fmt: skip
    for head, mine in groups:
        if mine:
            out += ["", f"## {head}"]
            for b in mine:
                out += _bug(b, sh, notes)
    gone = [b for b in bugs if b["verdict"] == "dismissed" and not _out(b)]
    if gone:
        out += ["", "## Looked at and not bugs"]
        for b in gone:
            out += ["", f"- **{sh.text(b['title'])}**: {sh.text(b['why'])}{notes.mark(b)}"]
    if not kept and not gone:
        out += ["", "No bugs are known."]
    return out


def readme_lines(ws: Workspace, rec: dict[str, Any], sh: Shown, notes: Notes,
                 facts: Facts) -> list[str]:  # fmt: skip
    out = _sections(rec, sh, notes, facts)[1:]  # (its sections follow the title)
    out += ["", "## All the documents", "", "| Document | What it holds |", "| --- | --- |"]
    for name, what in INDEX:
        here = ws.root / "docs" / name
        if here.is_file():
            out.append(f"| [{name}]({name}) | {what} |")
        elif (ws.root / name).is_file():
            out.append(f"| [{name}](../{name}) | {what} |")
    return out


def all_claims(rec: dict[str, Any]) -> list[dict[str, Any]]:
    return _all(rec)

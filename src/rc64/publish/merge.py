"""Pages of the workspace put into the five of a release (release-layout): the sound page and the
tracks of the `.sid` into WORKINGS, the unused content and what others wrote about changes into
INTERESTING, published bugs, cheats and words into their pages. Text is moved, never written.
"""

from __future__ import annotations

import re
from typing import Any

from rc64.publish.records import Book
from rc64.style.wording import UNSETTLED

NOTE = re.compile(r"\[\^(\w+)\]")
SOUND = "The sound player, its data and every sound"
UNUSED = "What the program holds and never uses"
OTHERS = "Published by others"
WEB = ("These are other people's statements, not checked against the program; the numbers are "
       "those of the sources in the [README](../README.md#published-sources).")  # fmt: skip
SECTIONS = {"controls_rules": "Controls and rules", "terms": "Words",
            "design_history": "History", "cut_changed": "Cut or changed features",
            "known_bugs": "Known bugs", "pokes_cheats": "Cheats",
            "versions": "Versions"}  # fmt: skip
# the page a kind of published statement goes to; the others are in the README
PLACE = {"cut_changed": "INTERESTING.md", "known_bugs": "BUGS.md", "pokes_cheats": "CHEATS.md",
         "terms": "TERMINOLOGY.md"}  # fmt: skip
# pages that became part of another, and those a reader does not get
MOVED = {"SOUND.md": f"WORKINGS.md#{SOUND.lower().replace(',', '').replace(' ', '-')}",
         "CUT-CONTENT.md": f"INTERESTING.md#{UNUSED.lower().replace(' ', '-')}",
         "RESEARCH.md": "../README.md#published-sources"}  # fmt: skip
LINK = re.compile(r"\[([^\]]+)\]\((?:docs/)?([A-Z_-]+\.md)(#[^)]*)?\)")


def insert(page: str, title: str, text: str, tag: str) -> str:
    """`text` as the section `title` of `page`, in front of its notes; its own notes go to the end
    under other numbers."""
    body = text.strip("\n").split("\n")
    body = [re.sub(r"^(#{2,5}) ", r"#\1 ", ln) for ln in body]
    body = [NOTE.sub(lambda m: f"[^{tag}{m.group(1)}]", ln) for ln in body]
    notes = [ln for ln in body if ln.startswith("[^")]
    said = "\n".join(ln for ln in body if not ln.startswith("[^")).strip("\n")
    at = page.find("\n## Notes\n")
    head, tail = (page, "") if at < 0 else (page[:at], page[at:])
    out = f"{head.rstrip()}\n\n## {title}\n\n{said}\n"
    if notes:
        tail = (tail.rstrip("\n") or "\n## Notes\n") + "\n" + "\n".join(notes) + "\n"
    return out + tail


def sections(text: str) -> list[tuple[str, str]]:
    """(heading, text) of a page's second level; what stands in front has the heading ""."""
    parts = re.split(r"^## (.+)$", text, flags=re.M)
    return [("", parts[0]), *zip(parts[1::2], parts[2::2], strict=True)]


def sound(text: str, tracks: list[dict[str, Any]], sid: str | None) -> str:
    """The workspace's sound page for WORKINGS: without how it was exported and proven, each sound
    with its number in the `.sid`."""
    out = []
    for head, body in sections(text):
        if head in ("", "Proof"):
            continue
        if head == "Sounds" and tracks and sid:
            body = (f"\n\nThe number is the song in [{sid.rsplit('/', 1)[-1]}](../{sid}).\n\n"
                    + _numbered(body.strip("\n"), tracks) + "\n\n")  # fmt: skip
        out.append(f"## {head}\n\n{body.strip()}\n")
    return "\n".join(out)


def _numbered(table: str, tracks: list[dict[str, Any]]) -> str:
    number = {str(t.get("name")): str(i) for i, t in enumerate(tracks, 1)}
    out = []
    for i, ln in enumerate(table.split("\n")):
        if ln.startswith("|"):
            first = ln.split("|")[1].strip()
            lead = ("number" if i == 0 else "---:" if set(first) <= set("-: ")
                    else number.get(first, ""))  # fmt: skip
            ln = f"| {lead} {ln}"
        out.append(ln)
    return "\n".join(out)


def rows(b: Book, section: str) -> list[str]:
    out = []
    for i in b.research.get("items") or []:
        if i.get("section") != section or UNSETTLED.search(str(i["claim"])) \
                or CRACKED.search(str(i["claim"])):  # fmt: skip
            continue  # (what a source does not know, and copies that were tampered with)
        term = f"**{i['term']}**: " if i.get("term") else ""
        row = f"- {term}{str(i['claim']).rstrip()} ({', '.join(i.get('sources') or [])})"
        if i.get("quote"):
            row += f" “{i['quote']}”"
        if i.get("disagreement"):
            row += f" The sources disagree: {i['disagreement']}"
        out.append(row)
    return out


def published(b: Book, page: str) -> str:
    """What others wrote that belongs on `page` ("" when nothing does)."""
    got = [r for sec, p in PLACE.items() if p == page for r in rows(b, sec)]
    return "\n".join([WEB, "", *got]) if got and b.research.get("sources") else ""


def readme_sources(b: Book) -> list[str]:
    """The README's section: what is known of the program from others, and the sources."""
    sources = b.research.get("sources") or []
    if not sources:
        return []
    out = ["## Published sources", "", "Collected from the web"
           + (f" on {b.research['searched']}" if b.research.get("searched") else "")
           + ". These are other people's statements in short; they were not used as facts about "
           "the code."]  # fmt: skip
    if b.named == "guess":
        out += ["", "The program itself shows no title. "
                + ("The sources describe a program that fits what it shows." if b.matched() else
                   "Whether these sources mean this program is a guess.")]  # fmt: skip
    for sec, head in SECTIONS.items():
        got = rows(b, sec) if sec not in PLACE else []
        out += ["", f"### {head}", "", *got] if got else []
    for sec in dict.fromkeys(str(i.get("section")) for i in b.research.get("items") or []):
        if sec not in SECTIONS:
            out += ["", f"### {sec.replace('_', ' ').capitalize()}", "", *rows(b, sec)]
    out += ["", "### Sources", ""]
    out += [f"- {s['id']}: [{str(s['title']).replace('[', '(').replace(']', ')')}]({s['url']})"
            for s in sources]  # fmt: skip
    return [*out, ""]


CRACKED = re.compile(r"\bcrack(?:ed|er|ers|s|tro\w*)\b|\btrained (?:release|version|copy)|"
                     r"\btrainers?\b", re.I)  # fmt: skip
PAGE = re.compile(r"\b[A-Z][A-Z_-]+\.md\b")
END = re.compile(r"(?<=[.!?])\s+(?=[A-Z`\"(])")


def settled(text: str, there: set[str]) -> str:
    """Without the sentences that speak of a page a reader does not get, and those that say what
    nobody knows (a heading or a table that does is left for the check to refuse)."""

    def idle(s: str) -> bool:
        linked = {m.group(2) for m in LINK.finditer(s)}
        away = any(w not in there and w != "README.md" and not (w in MOVED and w in linked)
                   for w in PAGE.findall(s))  # fmt: skip
        return away or UNSETTLED.search(s) is not None

    out, fenced = [], False
    for ln in text.split("\n"):
        fenced ^= ln.startswith("```")
        if (
            fenced
            or ln.startswith(("#", "|", "```"))
            or not (UNSETTLED.search(ln) or PAGE.search(ln))
        ):
            out.append(ln)
            continue
        lead = re.match(r"- |\[\^\w+\]: |", ln)
        head = lead.group(0) if lead else ""
        said = END.split(ln[len(head) :])
        kept = [s for s in said if not idle(s)]
        if len(kept) == len(said):
            out.append(ln)
        elif kept or head.startswith("[^"):  # (a note stays: the text refers to it)
            out.append(head + " ".join(kept))
    return "\n".join(out)


ADDRESS = re.compile(r"(?<![#\w])\$([0-9A-F]{4})\b")
POKE = re.compile(r"\bPOKE (\d+)")
ORIGINALS = re.compile(r"\b(All addresses|Addresses) are the original program's\.")


def follow(text: str, to: dict[int, int], data: bytes) -> str:
    """The addresses in a page as the program that the source builds has them: the pieces behind
    removed bytes closed up. `to`: original -> built, for what moved; `data`: the built program."""
    if not to:
        return text
    load = data[0] | data[1] << 8

    def there(at: int) -> int:
        return to.get(at, at)

    def cheat(ln: str) -> str:
        """A cheat's row: the bytes in place now, for an instruction may name what moved."""
        cells = ln.split(" | ")
        m = re.fullmatch(r"`\$([0-9A-F]{4})`", cells[1]) if len(cells) > 4 else None
        if m is None or not re.fullmatch(r"`[0-9A-F]{2}(?: [0-9A-F]{2})*`", cells[3]):
            return ln
        n, off = len(cells[3].split()), there(int(m.group(1), 16)) - load + 2
        if 2 <= off <= len(data) - n:
            cells[3] = f"`{data[off : off + n].hex(' ').upper()}`"
        return " | ".join(cells)

    out = "\n".join(cheat(ln) if ln.startswith("| ") else ln for ln in text.split("\n"))
    out = ADDRESS.sub(lambda m: f"${there(int(m.group(1), 16)):04X}", out)
    out = POKE.sub(lambda m: f"POKE {there(int(m.group(1)))}", out)
    return ORIGINALS.sub(r"\1 are those of the program this source builds.", out)


def relink(text: str, there: set[str]) -> str:
    """Links to pages that became part of another, and none to pages a reader does not get."""

    def one(m: re.Match[str]) -> str:
        label, page, frag = m.group(1), m.group(2), m.group(3) or ""
        if page in there:
            return f"[{label}]({page}{frag})"
        return f"[{label}]({MOVED[page]})" if page in MOVED else label

    return LINK.sub(one, text)

"""What a release may not hold. Reads a finished directory; writes nothing.

`directory` runs the checks that need only the files (and, for tool names, the program's facts):
links, pages and resources nothing refers to, private paths and addresses, words and names of the
tools, open remarks and addresses in the source, pictures that show nothing. `rebuilt` assembles the
release alone and compares it; `standing` holds it against the one layout and asks git what would be
pushed. That the program runs is `rc64.publish.prove`.
"""

from __future__ import annotations

import re
import shutil
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from rc64 import verify
from rc64.publish import runnable, standard
from rc64.publish.readme import anchor
from rc64.render import png
from rc64.style import comments, wording

TEXT = (".md", ".asm", ".py", ".songlengths", ".txt", ".json")
LINK = re.compile(r"\]\(([^)\s]+)\)")
PRIVATE = (
    (re.compile(r"\.rc64\b|\.claude\b"), "a path of the workspace"),
    (re.compile(r"(?<![\w./:])/(?:home|Users|root|tmp|var)/[\w.-]+|\b[A-Z]:\\Users\\"),
     "a path of somebody's computer"),
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[a-z]{2,}\b", re.IGNORECASE), "an e-mail address"),
    (re.compile(r"\w\.jsonl\b|\btranscripts?\b", re.IGNORECASE), "a transcript"),
)  # fmt: skip
MADE = re.compile(r"^## How this was made$.*?(?=^## |^\[\^|\Z)", re.M | re.S)
TOOL_NAME = re.compile(r"\b(?:sub|lbl|dat|zp|snd|irq)(?:_[a-z]+)*_[0-9a-f]{4}\b")
FLAT = 0.998
UNSETTLED = re.compile(
    r"\?\?\?|^#+ .*\b(?:open questions?|still open|unknowns?)\b|\bunknown\b|\bunclear\b"
    r"|\b(?:not|never|nobody|cannot be|could not be) (?:yet |been |is |was )*"
    r"(?:known|knows|understood|settled|determined|explained|clear)\b",
    re.I,
)
SUM = re.compile(r"^SHA-256 of `[^`]+` from the unchanged source: `([0-9a-f]{64})`", re.M)
PAGE = re.compile(r"\b[A-Z][A-Z_-]+\.md\b")


@dataclass(frozen=True)
class Problem:
    file: str
    line: int  # 0: the file as a whole
    rule: str
    text: str

    def says(self) -> str:
        return f"{self.file}{f':{self.line}' if self.line else ''}: {self.text} [{self.rule}]"


def files_of(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def _prose(text: str) -> list[str]:
    """A page's lines, fenced code blanked."""
    out, fenced = [], False
    for ln in text.split("\n"):
        if ln.lstrip().startswith("```"):
            fenced = not fenced
            out.append("")
        else:
            out.append("" if fenced else ln)
    return out


def anchors(text: str) -> set[str]:
    got: Counter[str] = Counter()
    out = set()
    for ln in _prose(text):
        if ln.startswith("#"):
            a = anchor(
                re.sub(
                    r"\[\^\d+\]",
                    "",
                    re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", ln.lstrip("#").strip()),
                )
            )
            out.add(f"{a}-{got[a]}" if got[a] else a)
            got[a] += 1
    return out


def links(root: Path) -> list[Problem]:
    """Links to nothing, and pages and resources nothing refers to from the README on."""
    out: list[Problem] = []
    to: dict[str, set[str]] = {}
    heads: dict[str, set[str]] = {}
    pages = [f for f in files_of(root) if f.endswith(".md")]
    for f in pages:
        heads[f] = anchors((root / f).read_text(encoding="utf-8"))
    for f in pages:
        to[f] = set()
        for n, ln in enumerate(_prose((root / f).read_text(encoding="utf-8")), 1):
            for m in LINK.finditer(ln):
                target = unquote(m.group(1))
                if re.match(r"[a-z]+:", target):
                    continue
                path, _, frag = target.partition("#")
                p = (root / f).parent / path if path else root / f
                try:
                    rel = str(p.resolve().relative_to(root.resolve()))
                except ValueError:
                    out.append(Problem(f, n, "link", f"{target} leads out of the release"))
                    continue
                if not p.exists():
                    out.append(Problem(f, n, "link", f"{target} is not there"))
                    continue
                to[f].add(rel)
                if frag and rel in heads and frag not in heads[rel]:
                    out.append(Problem(f, n, "link", f"{target}: no such heading"))
            out += [Problem(f, n, "link", f"names {w}, which is not there")
                    for w in PAGE.findall(ln)
                    if not any((root / d / w).exists() for d in ("", "docs"))]  # fmt: skip
    seen, todo = {"README.md"}, ["README.md"]
    while todo:
        for t in sorted(to.get(todo.pop(), set()) - seen):
            seen.add(t)
            todo.append(t)
    for f in files_of(root):
        if f.startswith(("docs/", "resources/")) and f not in seen:
            out.append(
                Problem(f, 0, "unreferenced", "nothing in the README or the pages refers to it")
            )
    return out


def texts(root: Path) -> list[Problem]:
    """Private paths, and words of the tools outside the section that is about them."""
    out = []
    for f in files_of(root):
        p = root / f
        if p.suffix not in TEXT:
            continue
        text = p.read_text(encoding="utf-8")
        for n, ln in enumerate(text.split("\n"), 1):
            for pat, what in PRIVATE:
                out += [
                    Problem(f, n, "private", f"{m.group(0)!r} is {what}") for m in pat.finditer(ln)
                ]
        if f == "README.md":
            text = MADE.sub(lambda m: "\n" * m.group(0).count("\n"), text)
        for n, ln in enumerate(text.split("\n"), 1):
            if p.suffix == ".asm":
                at = wording.comment_at(ln)
                ln = ln[at:] if at >= 0 else ""
            out += [Problem(f, n, "tool_word", f"{w!r} speaks of the tool, not the program")
                    for w in wording.tool_words(ln)]  # fmt: skip
    return out


def source(root: Path) -> list[Problem]:
    """What the source may not hold: tool names, open remarks, addresses in prose,
    `unprocessed/`."""
    out = []
    for f in files_of(root):
        if f.startswith("unprocessed/"):
            out.append(Problem(f, 0, "unprocessed", "code nobody has worked through"))
        if not f.endswith(".asm"):
            continue
        lines = (root / f).read_text(encoding="utf-8").split("\n")
        first = next((i for i, ln in enumerate(lines) if ln.strip() and not ln.startswith("//")), 0)
        for n, ln in enumerate(lines, 1):
            out += [Problem(f, n, "tool_name", f"{m.group(0)} is a tool's name")
                    for m in TOOL_NAME.finditer(ln)]  # fmt: skip
            if f != "run.asm" and (m := wording.WRONG_BASE.match(ln)):
                out.append(Problem(f, n, "bare_address", f"{m.group(1)} is the port, not a base"))
            if f != "run.asm" and (m := wording.BARE.match(ln)):
                out.append(Problem(f, n, "bare_address", f"{m.group(1)}: name what lies there"))
            at = wording.comment_at(ln)
            if at < 0:
                continue
            said = ln[at:]
            if comments.HYPOTHESIS in said:
                out.append(Problem(f, n, "open", "an open remark"))
            if f == "run.asm":
                continue  # (it is about where things lie in memory)
            out += [Problem(f, n, "address", f"${m.group(1)} in a comment (name the thing instead)")
                    for m in comments.raw_address_matches(said, header=n <= first)]  # fmt: skip
    return out


def unsettled(root: Path) -> list[Problem]:
    """A release has no open questions and no unknowns (RELEASE-LAYOUT.md)."""
    out = []
    for f in files_of(root):
        if not f.endswith((".asm", ".md")) or f == "run.asm":
            continue
        before = ""  # (the line above: a comment is wrapped anywhere)
        for n, ln in enumerate((root / f).read_text(encoding="utf-8").split("\n"), 1):
            if f.endswith(".asm"):
                at = wording.comment_at(ln)
                ln = ln[at:].lstrip("/ ") if at >= 0 else ""
            ln = LINK.sub("]", ln)
            m = UNSETTLED.search(ln)
            if m is None and before and ln:
                both = UNSETTLED.search(f"{before} {ln}")
                m = both if both and both.end() > len(before) + 1 else None
            before = "" if m else ln
            if m:
                out.append(Problem(f, n, "open", f"{m.group(0)!r}: a release leaves nothing open"))
    return out


def named(root: Path, facts: Any, draft: bool = False) -> list[Problem]:
    """Tool names by the program's own facts, in the source and the pages."""
    from rc64.style import tool_names  # noqa: PLC0415

    hits = tool_names.scan(root, facts)
    return [Problem(h.file, h.line, "tool_name", f"{h.name} is a tool's name") for h in hits
            if h.cls == "failure" or h.cls == "not_asked" and not draft]  # fmt: skip


def pictures(root: Path) -> list[Problem]:
    out = []
    for f in files_of(root):
        if not f.endswith(".png"):
            continue
        try:
            _w, _h, rows = png.read((root / f).read_bytes())
        except (ValueError, OSError) as exc:
            out.append(Problem(f, 0, "picture", f"cannot be read: {exc}"))
            continue
        c = Counter(b"".join(bytes(r) for r in rows))
        if not c or c.most_common(1)[0][1] / c.total() >= FLAT:
            out.append(Problem(f, 0, "picture", "shows nothing: one flat color"))
    return out


def directory(root: Path, facts: Any = None, draft: bool = False) -> list[Problem]:
    out = links(root) + texts(root) + source(root) + unsettled(root) + pictures(root)
    if facts is not None:
        out += named(root, facts, draft)
    return list(dict.fromkeys(out))


# ---- the build ----------------------------------------------------------------------------------


def told(root: Path) -> str | None:
    """The checksum the README gives for what `main.asm` assembles to."""
    m = SUM.search((root / "README.md").read_text(encoding="utf-8"))
    return m.group(1) if m else None


def rebuilt(root: Path, program: bytes | None = None) -> list[Problem]:
    """Assemble the release from its own directory and compare: with the checksum in its README,
    with the program the workspace proved (`program`) and with the file that is opened."""
    out: list[Problem] = []
    with tempfile.TemporaryDirectory(prefix="rc64-release-") as tmp:
        try:
            got = runnable.assemble(root, "main.asm", Path(tmp) / "main")
            if program is not None and got != program:
                d = verify.diff(program, got, 1)
                where = f", first at {d[0].address}" if d else ""
                out.append(Problem("main.asm", 0, "build", f"does not give the program{where}"))
            if verify.sha256(got) != told(root):
                out.append(Problem("README.md", 0, "build", "names another checksum than the "
                                   "source gives"))  # fmt: skip
            opened = sorted(root.glob("*.prg"))
            if (root / "run.asm").is_file():
                copy = Path(tmp) / "copy"
                shutil.copytree(root, copy, ignore=shutil.ignore_patterns("*.prg"))
                got = runnable.packed(copy, got, Path(tmp) / "run")
            if opened and got != opened[0].read_bytes():
                out.append(Problem(opened[0].name, 0, "build", "is not what the source gives"))
        except runnable.RunnableError as exc:
            out.append(Problem("main.asm", 0, "build", str(exc)))
    return out


def standing(root: Path, name: str) -> list[Problem]:
    """What differs from the layout every release has, and what git would push or leave behind."""
    out = [Problem(f, 0, "layout", why) for f, why in standard.differs(files_of(root), name)]
    with tempfile.TemporaryDirectory(prefix="rc64-push-") as tmp:
        try:
            out += [Problem(f, 0, "git", why) for f, why in standard.git(root, Path(tmp), name)]
        except (standard.GitError, OSError) as exc:
            out.append(Problem(".gitignore", 0, "git", str(exc)))
    return out

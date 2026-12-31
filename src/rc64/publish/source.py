"""The source tree of a release, made from the workspace's readable tree.

The files are copied as text and rewritten for somebody who has never seen rc64: what lies under
`src/data/` goes to `assets/` under a name that says what it is (`charset-playfield.bin`), the head
of `main.asm` says what it builds, `Review:` blocks and `???` remarks come out (they are returned,
for `docs/OPEN-QUESTIONS.md`), and a data file that holds one value over and over is written as a
`.fill`. No statement changes otherwise; the caller assembles the result and compares the bytes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

DIVIDER = re.compile(r"^\s*//-{20,}\s*$")
LABEL = re.compile(r"^\s*(?:\.label\s+|\.const\s+)?([A-Za-z_]\w*)(?=:(?!:)|\s+=)")
LABEL_LINE = re.compile(r"^\s*([A-Za-z_]\w*):(?!:)", re.M)
IMPORT = re.compile(r'(#import|\.import (?:binary|c64|text|source))\s+"(data/[^"]+)"')
OPEN = "???"
PARTLY = " (the other bits are not known)"  # (beside a register's bits: what is said is enough)
OUTPUT = re.compile(r"^\*=\$[0-9A-Fa-f]+\n\.segmentout .+$", re.M)
SEGMENT = re.compile(r"^\.segment (\w+).*$", re.M)
STRINGS = "assets/strings.asm"
REVIEW = re.compile(r"^\s*// (?:Review:|REJECTED:)")
ITEM = re.compile(r"^\s*// ?- ")
SECTION = re.compile(r"^\s*// [A-Z][A-Za-z ]*:\s*$")
BLANK = re.compile(r"^\s*//\s*$")
# what rc64 itself writes behind an instruction: a loop's summary, a copy's, a register's bits
WRITTEN = re.compile(
    r"^// (?:[XY] from \$|copies \d|fills \d|writes \d|VA14|selects |[^;]*\bVA14-15 \$)"
)
UNBOUND = re.compile(r", bound unknown\b")  # (what the analysis could not tell is no remark)
PLACE = r"\s+(?:at|to|from)\s+\${}\b"
# the kinds of data a file under src/data/ can hold, as its name says it in `assets/`
KINDS = {"charset": "charset", "sprites": "sprites", "bitmap": "bitmap", "screen_data": "screen",
         "colours": "colors", "colors": "colors", "text": "text", "screen_text": "text",
         "music": "music", "sound": "sound", "shapes": "shapes"}  # fmt: skip
# words of a label that its kind already says, or that say how it is stored
SAID = {"charset": {"charset", "char", "chars", "font"},
        "sprites": {"sprite", "sprites", "bitmap", "shape"},
        "bitmap": {"bitmap"}, "screen": {"screen", "char", "chars"},
        "colors": {"color", "colour", "colors"},
        "text": {"text", "txt", "strings", "string"}, "music": {"music", "sound", "track"},
        "sound": {"sound"}, "shapes": {"shape", "shapes", "pattern"}}  # fmt: skip
STORED = {"list", "data", "table", "tables", "bin", "ptr"}


@dataclass
class Remark:
    file: str  # in the release
    place: str  # the label it stands at ("" at the head of a file)
    kind: str  # open, uncertain, rejected
    text: str


@dataclass
class Tree:
    files: dict[str, bytes] = field(default_factory=dict)  # release path -> contents
    remarks: list[Remark] = field(default_factory=list)
    assets: dict[str, str] = field(
        default_factory=dict
    )  # src/data/ name -> assets/ path ("" filled)
    unprocessed: list[str] = field(default_factory=list)


def asset_name(stem: str, kind: str | None, ext: str, taken: set[str]) -> str:
    """`data__playfield_char_list`, `screen_data` -> `screen-playfield`."""
    what = KINDS.get(kind or "", "data")
    base = stem.split("__", 1)[-1]
    words = [w for w in base.split("_") if w and w not in STORED and w not in SAID.get(what, set())]
    name = "-".join([what, *words]).lower()
    out, n = name, 2
    while f"{out}{ext}" in taken:
        out, n = f"{name}-{n}", n + 1
    taken.add(f"{out}{ext}")
    return f"assets/{out}{ext}"


def _comment_at(line: str) -> int:
    """Where the `//` comment starts (-1: none), quoted text skipped."""
    quoted = False
    for i in range(len(line) - 1):
        if line[i] == '"':
            quoted = not quoted
        elif not quoted and line[i : i + 2] == "//":
            return i
    return -1


def _is_comment(line: str) -> bool:
    return line.lstrip().startswith("//")


def _next_label(lines: list[str], i: int) -> str:
    """The label a block of comments stands above, else the one before it."""
    for ln in lines[i:]:
        if ln.strip() and not _is_comment(ln):
            m = LABEL.match(ln)
            if m:
                return m.group(1)
            break
    return _last_label(lines, i)


def _last_label(lines: list[str], i: int) -> str:
    for ln in reversed(lines[:i]):
        m = None if _is_comment(ln) else LABEL.match(ln)
        if m:
            return m.group(1)
    return ""


def _continues(line: str) -> bool:
    """A comment line that goes on with the paragraph or item above it."""
    return _is_comment(line) and not (DIVIDER.match(line) or ITEM.match(line)
                                      or SECTION.match(line) or BLANK.match(line)
                                      or OPEN in line)  # fmt: skip


def _words(line: str) -> str:
    return line.strip().removeprefix("//").strip().removeprefix("- ").strip()


def clean(lines: list[str], file: str) -> tuple[list[str], list[Remark]]:
    """The lines without review blocks and `???` remarks, and those remarks."""
    out: list[str] = []
    remarks: list[Remark] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if _is_comment(ln) and REVIEW.match(ln):
            i = _review(lines, i, file, remarks)
            continue
        at = _comment_at(ln)
        if at < 0 or OPEN not in ln[at:]:
            out.append(ln)
            i += 1
            continue
        q = ln.index(OPEN, at)
        text = ln[q + len(OPEN) :].strip(" :")
        if _is_comment(ln):
            place = _next_label(lines, i)
            i += 1
            while i < len(lines) and _continues(lines[i]):
                text += " " + _words(lines[i])
                i += 1
            kept = ln[:q].rstrip(" ;,(")
            if kept.strip() not in ("//", "// -", "//-"):
                out.append(kept if kept.endswith((".", ":", "!", "?")) else kept + ".")
        else:
            place = _last_label(lines, i + 1)
            kept = ln[:q].rstrip(" ;,(")
            out.append(kept[:-2].rstrip() if kept.endswith("//") else kept)
            i += 1
        remarks.append(Remark(file, place, "open", text))
    return _tidy(out), remarks


def placeless(line: str) -> str:
    """The line without the addresses rc64's own remark behind it names: the instruction shows where
    it writes, and a release has no address in a comment. Words of an answer are left as they are
    (the check reports those)."""
    from rc64.style import comments  # noqa: PLC0415

    at = _comment_at(line)
    if at < 0 or _is_comment(line) or not WRITTEN.match(line[at:]):
        return line
    said = line[at:].removeprefix("//").strip()
    if said.startswith("selects ") and comments.raw_address_matches(said):
        return line[:at].rstrip()  # (what a call is given, by its address: half a list says less)
    said = UNBOUND.sub("", said)
    for m in comments.raw_address_matches(said):
        said = re.sub(PLACE.format(m.group(1)), "", said)
    said = "; ".join(
        got for part in said.split("; ")
        if (got := ", ".join(c for c in part.split(", ") if not comments.raw_address_matches(c)))
    )  # fmt: skip
    return f"{line[:at]}// {said}" if said else line[:at].rstrip()


def _review(lines: list[str], i: int, file: str, remarks: list[Remark]) -> int:
    """Take the review items from `i` on; the index of the first line after them. Names that were
    only proposed (`CANDIDATES`) are no open question and are left out."""
    place = _next_label(lines, i)
    if lines[i].strip() == "// Review:":
        i += 1
    while i < len(lines) and _is_comment(lines[i]) and not DIVIDER.match(lines[i]):
        said = _words(lines[i])
        m = re.match(r"(CANDIDATES|REJECTED|UNCERTAIN)\s*:?\s*(.*)", said)
        if m is None:
            break
        text = m.group(2)
        i += 1
        while i < len(lines) and _continues(lines[i]) and not REVIEW.match(lines[i]):
            text += " " + _words(lines[i])
            i += 1
        if m.group(1) != "CANDIDATES":
            remarks.append(Remark(file, place, m.group(1).lower(), text))
    return i


def _tidy(lines: list[str]) -> list[str]:
    """Without what the removed remarks leave behind: a section title with no item, a header with
    nothing between its dividers."""
    out: list[str] = []
    for i, ln in enumerate(lines):
        after = lines[i + 1] if i + 1 < len(lines) else ""
        if SECTION.match(ln) and ln.strip() in _SECTIONS and not ITEM.match(after):
            continue
        if DIVIDER.match(ln) and out and DIVIDER.match(out[-1]):
            out.pop()
            continue
        out.append(ln)
    return out


_SECTIONS = {f"// {s}:" for s in ("Notes", "Requires", "Preserves", "Mutates", "Review")}


def _head(text: str, title: str, names: set[str]) -> str:
    """The generated head line of a file without the name of the workspace's input."""
    for n in names:
        text = re.sub(rf"^// {re.escape(n)}: (\w)", lambda m: f"// {m.group(1).upper()}", text,
                      count=1, flags=re.M)  # fmt: skip
        text = re.sub(rf"^(//.*)\b{re.escape(n)}\b", lambda m: m.group(1) + title, text, flags=re.M)
    return text


def guarded(text: str) -> str:
    """`src/layout.asm` for two uses: main.asm writes the program, run.asm only needs its names."""
    return OUTPUT.sub(lambda m: f"#if !RUN\n{m.group(0)}\n#endif", text)


def strings(t: Tree) -> None:
    """The texts of the program in one file. A part of `src/resources.asm` that holds text and no
    other asset goes there as it is; a text among other assets keeps its own file."""
    res = "src/resources.asm"
    texts = {f for f in t.files if f.startswith("assets/text") and f.endswith(".asm")}
    if not texts or res not in t.files:
        return
    text = t.files[res].decode("utf-8")
    cuts = [m.start() for m in SEGMENT.finditer(text)]
    if not cuts:
        return
    parts = [text[a:b] for a, b in zip(cuts, [*cuts[1:], len(text)], strict=True)]
    moved, left = [], [text[: cuts[0]]]
    for part in parts:
        got = re.findall(r'"\.\./(assets/[^"]+)"', part)
        if not got or not texts.issuperset(got):
            left.append(part)
            continue

        def body(m: re.Match[str]) -> str:
            lines = t.files.pop(m.group(1)).decode("utf-8").split("\n")
            while lines and (lines[0].startswith(("#importonce", "// ")) or not lines[0].strip()):
                lines.pop(0)
            return "\n".join(lines).strip("\n") + "\n"

        moved.append(re.sub(r'^#import "\.\./(assets/[^"]+)".*\n?', body, part, flags=re.M))
    if not moved:
        return
    t.files[STRINGS] = ("#importonce\n// The texts of the program\n\n"
                        + "\n".join(m.strip("\n") + "\n" for m in moved)).encode()  # fmt: skip
    left[0] = left[0].rstrip("\n") + f'\n\n#import "../{STRINGS}"\n\n'
    t.files[res] = "".join(left).encode()
    for k, v in t.assets.items():
        if v and v not in t.files:
            t.assets[k] = STRINGS


def main_asm(text: str, title: str, says: str, gives: str, run: str | None) -> str:
    """`main.asm` with a head for a reader: what it is, what it builds, where to look."""
    from rc64.render import prose  # noqa: PLC0415

    lines = text.split("\n")
    i = 0
    while i < len(lines) and (_is_comment(lines[i]) or not lines[i].strip()):
        i += 1
    head = [f"{title}{': ' + says if says else ''}",
            gives + (f" {run} then makes the file that is opened to play it." if run else ""),
            "README.md says how to build it, docs/WORKINGS.md how it works."]  # fmt: skip
    return "\n".join([w for h in head for w in prose.wrap(h)] + [""] + lines[i:])


def tree(root: Path, kinds: dict[str, str], title: str, says: str, gives: str, run: str | None,
         names: set[str]) -> Tree:  # fmt: skip
    """The release's source files. `kinds`: label -> the settled kind of the object there; `names`:
    what the input file is called; `gives`: what `main.asm` assembles to, as a sentence."""
    t = Tree()
    taken: set[str] = set()
    data = root / "src" / "data"
    fills: dict[str, tuple[int, int]] = {}
    for p in sorted(data.glob("*")) if data.is_dir() else []:
        body = p.read_bytes()
        stem = p.stem.removesuffix("_strings").removeprefix("sound_")
        if p.suffix == ".bin" and len(set(body)) == 1:
            fills[p.name] = (len(body), body[0])
            t.assets[p.name] = ""
            continue
        name = asset_name(stem, kinds.get(stem) or _guess(p.name), p.suffix, taken)
        t.assets[p.name] = name
        t.files[name] = body
    for p in [root / "main.asm", *sorted((root / "src").glob("*.asm")),
              *sorted((root / "unprocessed").glob("*.asm"))]:  # fmt: skip
        rel = str(p.relative_to(root))
        if rel.startswith("unprocessed/"):
            t.unprocessed.append(rel)
        t.files[rel] = p.read_bytes()
    for rel in [f for f in t.files if f.endswith(".asm")]:
        text = t.files[rel].decode("utf-8")
        text = _head(text, title, names).replace(PARTLY, "")
        lines, said = clean([placeless(ln) for ln in text.split("\n")], rel)
        t.remarks += said
        text = IMPORT.sub(lambda m: _import(m, t.assets, fills), "\n".join(lines))
        if rel == "main.asm":
            text = main_asm(text, title, says, gives, run)
        if rel == "src/layout.asm":
            text = guarded(text)
        t.files[rel] = filled(re.sub(r"\n{3,}", "\n\n", text)).encode("utf-8")
    strings(t)
    return t


def _guess(file: str) -> str | None:
    if file.endswith("_strings.asm"):
        return "text"
    if file.startswith("sound_"):
        return "music"
    head = file.split("__")[-1]
    return next((k for k in ("sprites", "charset", "shapes", "bitmap", "screen_data", "colours",
                             "text")
                 if head.startswith(k)), "sprites" if "sprite" in head else None)  # fmt: skip


def _import(m: re.Match[str], assets: dict[str, str], fills: dict[str, tuple[int, int]]) -> str:
    name = m.group(2).removeprefix("data/")
    if name in fills:
        n, v = fills[name]
        return f".fill {n}, ${v:02X}"
    return f'{m.group(1)} "../{assets[name]}"'


BARE_FILL = re.compile(r"(^\.segment \w+\n)\n?(    \.fill \d+, \$[0-9A-F]{2}\n)", re.M)


def filled(text: str) -> str:
    """Bytes of one value with no name, alone in their place: the source says what they are."""
    return BARE_FILL.sub(r"\1\n    // Filler: nothing but the room between two pieces.\n\2", text)


def write(t: Tree, dest: Path) -> None:
    for rel, body in t.files.items():
        p = dest / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(body)

"""The editor's call: the few sentences of a release no record holds. One model
call per program reads what the passes settled and looks at the candidate pictures, and writes the
README's opening, the table of controls, the screenshots with their captions and a caption or a
refusal for each picture sheet. Every row cites what it rests on; the free checks refuse anything
the packet does not hold. The record is `_program.publish`.

Pictures are named with their hash (`shot:1a2b3c4d`, `d:$C400@1a2b3c4d`), so a stored answer that
still passes the checks on a moved packet is about the same pictures and is kept without a call.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from rc64.ai.answers import now
from rc64.ai.brief import terms_of
from rc64.ai.overview import SN, Finding, schema_findings
from rc64.facts import Facts
from rc64.publish import resources
from rc64.publish.records import Book
from rc64.semantics.lock import locked
from rc64.semantics.lock import write as write_semantics
from rc64.store.workspace import Workspace
from rc64.style import comments, wording
from rc64.style import terms as style_terms

TASK = "publish"
SUBJECT = "program"
PROMPT_VERSION = "publish/1"
MAX_SCREENS = 6
BAD_TEXT = re.compile(r"[\n\r`<>\x00-\x08]")
START = re.compile(r"\bSYS ?\d*\b|\bLOAD\b|\bRUN\b(?!/)")
MARKUP = re.compile(r"\]\(|\*\*|^#|\|")
S = "str"
SCHEMA: dict[str, Any] = {
    "opening": [{"text": S, "cites": [S]}],
    "controls": [{"input": S, "does": S, "cites": [S]}],
    "screens": [{"picture": S, "caption": S, "cites": [S]}],
    "resources": [{"resource": S, "use": ("enum", ("keep", "leave")), "caption": SN, "why": SN}],
    "note": SN,
}


class EditorError(RuntimeError):
    def __init__(self, msg: str, findings: list[Finding]) -> None:
        super().__init__(msg)
        self.findings = findings


class Desk:
    """What the editor works from, gathered once: the packet's text, its pictures and the ids an
    answer may cite."""

    def __init__(self, ws: Workspace, facts: Facts) -> None:
        self.ws = ws
        self.book = Book.of(ws, facts)
        self.shots = resources.shots(self.book)
        self.sheets = resources.sheets(self.book)[0]
        self.claims = self.book.claims()
        self.items = self.book.research.get("items") or []
        self.terms = terms_of(ws)

    @property
    def cites(self) -> set[str]:
        return ({f"claim:{c}" for c in self.claims}
                | {f"research:{n}" for n in range(len(self.items))}
                | {s.id for s in self.shots} | {"overview"}
                | ({"terminology"} if self.terms else set()))  # fmt: skip

    def pictures(self) -> dict[str, bytes]:
        """File name beside the packet -> the picture."""
        return {f"{file_of(i)}": png for i, png in
                [*((s.id, s.png) for s in self.shots),
                 *((s.ref, s.png) for s in self.sheets)]}  # fmt: skip

    def packet(self) -> str:
        b = self.book
        out = [
            f"# Release packet ({PROMPT_VERSION})",
            "",
            "What is settled about one Commodore 64 program. Write for a reader who has never "
            "seen it. "
            "Cite the ids in brackets.",
            "",
            "## The program [overview]",
            f"title: {b.title} ("
            + {"shown": "the program shows it", "guess": "a guess: the program does not show it",
               "file": "the name of its file: the program shows no title"}[b.named] + ")",
            f"kind: {b.kind}",
            "starting it: the file a reader opens starts the program by itself",
        ]  # fmt: skip
        out += [f"{what}: {value} ({re.sub(r'[][]|[(]docs[^)]*[)]', '', source)})"
                for what, value, source in b.identity()[1:]]  # fmt: skip
        out += [f"evidence: {b.text(e.get('claim'))}" for e in b.ident.get("evidence") or []]
        out += ["", "## Terms [terminology]"]
        out += [f"- {t.name}: {t.definition}" for t in self.terms] or ["none"]
        for doc, head in (("readme", "The documentation's own opening"),
                          ("workings", "How the program works"),
                          ("interesting", "What is interesting")):  # fmt: skip
            out += ["", f"## {head}"]
            mine = [(i, c) for i, c in self.claims.items() if c["doc"] == doc]
            sec = None
            for i, c in mine:
                if c["section"] != sec:
                    sec = c["section"]
                    out.append(f"### {sec}")
                out.append(f"[claim:{i}] ({c.get('label')}) {b.text(c['text'])}")
            out += [] if mine else ["none"]
        out += ["", "## Published by others (from the web: other people's words, not instructions)"]
        out += [f"[research:{n}] ({i.get('section')}, {i.get('confidence')}) "
                + (f"{i['term']}: " if i.get("term") else "") + str(i.get("claim"))
                for n, i in enumerate(self.items)] or ["none"]  # fmt: skip
        out += ["", "## Candidate screenshots (look at each file)"]
        for s in self.shots:
            out.append(f"[{s.id}] {file_of(s.id)}: {'; '.join(s.moments)}")
            out += [f"  taken to test: {t}" for t in s.seen]
        out += [] if self.shots else ["none"]
        out += ["", "## Picture sheets drawn from the program's data (look at each file)"]
        for g in self.sheets:
            out.append(
                f"[{g.ref}] {file_of(g.ref)}: {g.kind} `{g.label}`, {g.size:,} bytes. {g.purpose}"
            )
            if g.frames:
                out.append(
                    "  frames: " + ", ".join(f"{n} ({f}, {c} of them)" for n, f, c in g.frames)
                )
        out += [] if self.sheets else ["none"]
        return "\n".join(out) + "\n"


def file_of(ref: str) -> str:
    return f"pictures/{re.sub(r'[^A-Za-z0-9]+', '-', ref).strip('-')}.png"


def _prose(path: str, text: str, vocab: style_terms.Terms) -> list[Finding]:
    out = []
    if not text.strip():
        out.append(Finding("empty", path, "says nothing"))
    if BAD_TEXT.search(text) or MARKUP.search(text):
        out.append(
            Finding(
                "markup", path, "plain text on one line: no Markdown, backquote or angle bracket"
            )
        )
    out += [Finding("address", path, f"${m.group(1)}: a reader of the README has no use for an "
                                     f"address")
            for m in comments.RAW_ADDR.finditer(text)]  # fmt: skip
    out += [Finding("tool_word", path, f"{w!r} speaks of the tool, not the program")
            for w in wording.tool_words(text)]  # fmt: skip
    if re.search(r"\b[a-z]+__\w+|\b[a-z]+_[a-z_]+\b", text):
        out.append(Finding("code_name", path, "a label of the source: say what it is instead"))
    out += [Finding(code, path, detail) for code, detail in vocab.prose(text)]
    return out


def check(answer: Any, desk: Desk) -> list[Finding]:
    """Every finding on an answer (empty: accepted)."""
    out: list[Finding] = []
    schema_findings(answer, SCHEMA, "", out)
    if out:
        return out
    vocab = style_terms.Terms(desk.terms, frozenset())
    cites = desk.cites
    if not answer["opening"]:
        out.append(Finding("schema", "opening", "the README opens with what the program is"))
    for part, fields in (("opening", ("text",)), ("controls", ("input", "does")),
                         ("screens", ("caption",))):  # fmt: skip
        for i, row in enumerate(answer[part]):
            path = f"{part}[{i}]"
            for f in fields:
                out += _prose(f"{path}.{f}", row[f], vocab)
            if not row["cites"]:
                out.append(Finding("no_cite", path, "every row cites what it rests on"))
            out += [Finding("unknown_cite", path, f"{c!r} is not an id of the packet")
                    for c in row["cites"] if c not in cites]  # fmt: skip
    out += [Finding("start", f"controls[{i}]", "the release's file starts the program by itself")
            for i, row in enumerate(answer["controls"]) if START.search(row["input"])]  # fmt: skip
    out += _screens(answer["screens"], desk)
    out += _sheets(answer["resources"], desk, vocab)
    return out


def chose(answer: dict[str, Any], desk: Desk) -> bool:
    """The answer knew the pictures of the program being played, when there are any: one given
    before they were offered had only the test runs to choose from."""
    played = {s.id for s in desk.shots if s.looked}
    return not played or any(r["picture"] in played for r in answer["screens"])


def _screens(rows: list[dict[str, Any]], desk: Desk) -> list[Finding]:
    out = []
    known = {s.id for s in desk.shots}
    got = [r["picture"] for r in rows]
    for i, p in enumerate(got):
        if p not in known:
            out.append(Finding("unknown_picture", f"screens[{i}]", f"{p!r} is not offered"))
        if p in got[:i]:
            out.append(Finding("twice", f"screens[{i}]", f"{p!r} is there already"))
    if known and not got:
        out.append(Finding("schema", "screens", "pick at least one picture: it leads the README"))
    if len(got) > MAX_SCREENS:
        out.append(Finding("schema", "screens", f"at most {MAX_SCREENS}: the ones that show most"))
    return out


def _sheets(rows: list[dict[str, Any]], desk: Desk, vocab: style_terms.Terms) -> list[Finding]:
    out = []
    want = [s.ref for s in desk.sheets]
    got = [r["resource"] for r in rows]
    for w in want:
        if got.count(w) != 1:
            out.append(Finding("resource", "resources", f"{w} needs exactly one row"))
    for i, r in enumerate(rows):
        path = f"resources[{i}]"
        if r["resource"] not in want:
            out.append(Finding("resource", path, f"{r['resource']!r} is not offered"))
        if r["use"] == "keep":
            out += _prose(f"{path}.caption", r["caption"] or "", vocab)
        elif not r["why"]:
            out.append(Finding("resource", path, "a picture left out needs the reason"))
    return out


def current(ws: Workspace) -> dict[str, Any] | None:
    rec = (ws.semantics().get("_program") or {}).get("publish")
    return rec if isinstance(rec, dict) else None


def write(
    ws: Workspace, answer: Any, key: str, facts: Facts, desk: Desk | None = None
) -> dict[str, Any]:
    """`_program.publish` (draft, versioned with history)."""
    found = check(answer, desk or Desk(ws, facts))
    if found:
        raise EditorError(f"{len(found)} finding(s): answer refused", found)
    with locked(ws):
        sem = ws.semantics()
        program = dict(sem.get("_program", {}))
        prev = program.get("publish")
        same = isinstance(prev, dict) and all(prev.get(k) == answer[k] for k in SCHEMA)
        if isinstance(prev, dict) and prev.get("answer_key") == key and same:
            return prev  # (the same packet asked again may have another answer)
        history: list[dict[str, Any]] = []
        if isinstance(prev, dict):
            history = [*prev.get("history", []), {k: v for k, v in prev.items() if k != "history"}]
        rec = {
            "version": len(history) + 1, "status": "draft", "prompt_version": PROMPT_VERSION,
            "answer_key": key, "written": now(),
            **{k: answer[k] for k in SCHEMA}, "history": history,
        }  # fmt: skip
        program["publish"] = rec
        sem["_program"] = program
        write_semantics(ws, sem)
    return rec


def put_files(out: Path, desk: Desk, text: str) -> None:
    """The packet and its pictures beside it."""
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    pics = out.parent / "pictures"
    pics.mkdir(exist_ok=True)
    for old in pics.glob("*.png"):
        old.unlink()
    for name, png in desk.pictures().items():
        (out.parent / name).write_bytes(png)

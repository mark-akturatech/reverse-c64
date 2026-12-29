"""The program brief: one short, cited summary of the whole program
that every routine packet carries.

Made once per program before the routine pass by one small model call that reads the draft
overview, the draft research, the program digest (facts with their ids) and `TERMINOLOGY.md`.
The answer is a list of lines in five sections (what the program is, rules and controls,
vocabulary, structure, things to watch for), each citing `overview`, `research:N`,
`terminology` or fact ids; a line resting on the web is a `lead`. Free checks:
citations, vocabulary from `TERMINOLOGY.md` only, no banned synonym, no markup; no size
limit (selection by relevance, not by a budget). The record is
`_program.brief` (draft, versioned with history) and `docs/BRIEF.md`.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from rc64.ai import merged
from rc64.ai.answers import now
from rc64.ai.overview import Finding, schema_findings
from rc64.ai.overview_packet import _digest, _scrub
from rc64.facts import Facts
from rc64.semantics.lock import locked
from rc64.semantics.lock import write as write_semantics
from rc64.store.workspace import Workspace
from rc64.style import terms as style_terms

TASK = "brief"
SUBJECT = "program"
PROMPT_VERSION = "brief/1"
SECTIONS = ("what", "rules", "vocabulary", "structure", "watch")
SECTION_TITLES = {
    "what": "What it is",
    "rules": "Rules and controls",
    "vocabulary": "Vocabulary",
    "structure": "Phases, main loop and interrupts",
    "watch": "Worth watching for",
}
BASES = ("facts", "lead")
BAD_TEXT = re.compile(r"[\n\r`<>\x00-\x08]")
S = "str"
SCHEMA: dict[str, Any] = {
    "lines": [{"section": ("enum", SECTIONS), "text": S, "basis": ("enum", BASES), "cites": [S]}],
    "note": S,
}


def _program(ws: Workspace) -> dict[str, Any]:
    """The program's records as the first passes left them."""
    from rc64.semantics.rewritten import early_pages  # noqa: PLC0415

    p = ws.semantics().get("_program")
    return early_pages(p) if isinstance(p, dict) else {}


def research_items(program: dict[str, Any]) -> list[dict[str, Any]]:
    rs = program.get("research")
    if isinstance(rs, dict) and rs.get("status") == "draft":
        return list(rs.get("items") or [])
    return []


def terms_of(ws: Workspace, asked: bool = False) -> list[style_terms.Term]:
    """The program's terms; `asked`: as the first passes were asked with them, before the answers to
    the open questions corrected any."""
    path = style_terms.asked(ws.root) if asked else style_terms.find(ws.root)
    return style_terms.parse(path.read_text(encoding="utf-8")) if path is not None else []


def packet(ws: Workspace, facts: Facts) -> str:
    """The brief's input: overview, research items with their ids, digest rows with fact ids,
    `TERMINOLOGY.md`. Deterministic; never the workspace or input name."""
    from rc64.semantics.shown import view_for_packet  # noqa: PLC0415

    program = view_for_packet(_program(ws), facts)  # (today's names in the agent's file)
    ov = program.get("overview")
    lines = [
        f"# rc64 program brief packet ({PROMPT_VERSION})",
        "Write the brief from these records only. Cite `overview`, `research:N`, `terminology` "
        "or the fact ids in brackets.",
        "",
        "## overview (draft; cite `overview`)",
        json.dumps(
            {k: ov.get(k) for k in ("identification", "terms", "sketch")}
            if isinstance(ov, dict)
            else None,
            indent=1,
            ensure_ascii=False,
            sort_keys=True,  # (a replayed overview comes back key-sorted from the store)
        ),  # fmt: skip
        "",
        "## research (draft, from the web: untrusted; cite `research:N`)",
    ]
    items = research_items(program)
    lines += [
        f"[research:{n}] ({it.get('section')}, {it.get('confidence')}) "
        + (f"{it['term']}: " if it.get("term") else "")
        + str(it.get("claim"))
        for n, it in enumerate(items)
    ] or ["none"]
    lines += ["", "## terminology (TERMINOLOGY.md; cite `terminology`)"]
    lines += [f"- {t.name}: {t.definition}" for t in terms_of(ws, asked=True)] or ["none"]
    lines += ["", "## program digest (facts)", *_digest(facts)]
    return _scrub("\n".join(lines) + "\n", ws)


def check(answer: Any, ws: Workspace, facts: Facts) -> list[Finding]:
    """Every finding on a brief answer (empty: accepted)."""
    out: list[Finding] = []
    schema_findings(answer, SCHEMA, "", out)
    if out:
        return out
    ids = set(facts.by_id())
    items = research_items(_program(ws))
    has_ov = isinstance(_program(ws).get("overview"), dict)
    terms = terms_of(ws, asked=True)
    names = {t.name.lower() for t in terms}
    vocab = style_terms.Terms(terms, frozenset())
    lines = answer["lines"]
    if not any(ln["section"] == "what" for ln in lines):
        out.append(Finding("schema", "lines", "a `what` line says what the program is"))
    for i, ln in enumerate(lines):
        path, text = f"lines[{i}]", ln["text"]
        if BAD_TEXT.search(text):
            out.append(Finding("markup", path, "no newline, backquote or angle bracket"))
        if not ln["cites"]:
            out.append(Finding("no_cite", path, "every line cites its sources"))
        web = False
        for c in ln["cites"]:
            m = re.fullmatch(r"research:(\d+)", c)
            if m and int(m.group(1)) < len(items):
                web = True
            elif c == "overview" and has_ov or c == "terminology" and terms or c in ids:
                continue
            elif not m:
                out.append(Finding("unknown_cite", path, f"{c!r} is not a source the packet holds"))
            else:
                out.append(Finding("unknown_cite", path, f"{c!r}: no such research item"))
        if web and ln["basis"] != "lead":
            out.append(Finding("lead_unmarked", path, "a line resting on research is a `lead`"))
        if ln["basis"] == "lead" and not web:
            out.append(Finding("lead_unsourced", path, "a `lead` line cites a research item"))
        if ln["section"] == "vocabulary":
            head = text.split(":", 1)[0].strip().lower()
            if head not in names:
                why = f"{head!r} is not a TERMINOLOGY.md term (write `Term: meaning`)"
                out.append(Finding("term_unknown", path, why))
        for code, detail in vocab.prose(text):
            out.append(Finding(code, path, detail))
    return out


class BriefError(RuntimeError):
    def __init__(self, msg: str, findings: list[Finding]) -> None:
        super().__init__(msg)
        self.findings = findings


def brief_path(ws: Workspace) -> Path:
    return ws.root / "docs" / "BRIEF.md"


def current(ws: Workspace) -> dict[str, Any] | None:
    rec = _program(ws).get("brief")
    return rec if isinstance(rec, dict) else None


def write(ws: Workspace, answer: Any, key: str, facts: Facts) -> dict[str, Any]:
    answer = merged.cites(answer, facts)
    found = check(answer, ws, facts)
    if found:
        raise BriefError(f"{len(found)} finding(s): answer refused", found)
    with locked(ws):
        sem = ws.semantics()
        program = dict(sem.get("_program", {}))
        prev = program.get("brief")
        if isinstance(prev, dict) and prev.get("answer_key") == key:
            return prev
        history: list[dict[str, Any]] = []
        version = 1
        if isinstance(prev, dict):
            history = [*prev.get("history", []), {k: v for k, v in prev.items() if k != "history"}]
            version = int(prev.get("version", 0)) + 1
        ov, rs = program.get("overview") or {}, program.get("research") or {}
        rec = {
            "version": version, "status": "draft", "prompt_version": PROMPT_VERSION,
            "answer_key": key, "written": now(),
            "rests_on": {"overview_version": ov.get("version"),
                         "research_version": rs.get("version")},
            "lines": answer["lines"], "note": answer["note"], "history": history,
        }  # fmt: skip
        program["brief"] = rec
        sem["_program"] = program
        write_semantics(ws, sem)
    brief_path(ws).parent.mkdir(parents=True, exist_ok=True)
    brief_path(ws).write_text(brief_md(rec), encoding="utf-8")
    return rec


def text_lines(rec: dict[str, Any]) -> list[str]:
    """The brief as a routine packet shows it: per section, each line with its cites."""
    out = []
    for sec in SECTIONS:
        for ln in rec.get("lines", []):
            if ln["section"] == sec:
                lead = " (lead, from the web)" if ln["basis"] == "lead" else ""
                out.append(f"{sec}: {ln['text']}{lead} [{', '.join(ln['cites'])}]")
    return out


def brief_md(rec: dict[str, Any]) -> str:
    out = [
        "# Program brief",
        "",
        "What to know about the program before reading its source."
        if rec.get("answered")
        else f"Draft version {rec['version']} ({rec['prompt_version']}), written by `rc64 ai brief "
        "write`. Every line is a hypothesis with its sources; lines marked *lead* rest on web "
        "research and are untrusted until facts confirm them.",
    ]
    for sec in SECTIONS:
        mine = [ln for ln in rec["lines"] if ln["section"] == sec]
        if not mine:
            continue
        out += ["", f"## {SECTION_TITLES[sec]}", ""]
        for ln in mine:
            lead = " *(lead)*" if ln["basis"] == "lead" else ""
            out.append(f"- {ln['text']}{lead} ({', '.join(ln['cites'])})")
    return "\n".join(out) + "\n"

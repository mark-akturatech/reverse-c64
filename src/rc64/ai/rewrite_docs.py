"""The final rewrite's last context: the prose pages.

The packet holds every claim, bug, section heading and open question of WORKINGS.md,
INTERESTING.md, BUGS.md and docs/README.md under an id, with each test's result, and what the
module contexts changed (names, purposes, headers). The answer corrects a text, or takes a claim
or question away with null. Claim ids and their VICE tests stay. What a text said before stands
beside it (`was`), so the pages' own packets do not move (`semantics/rewritten.py`).
"""

from __future__ import annotations

import copy
import json
from typing import Any

from rc64.ai import answers, docs_packet, docs_write, rewrite_packet
from rc64.ai.overview import Finding, schema_findings
from rc64.ai.rewrite_select import DOCS, Scene, addr_key
from rc64.ai.rewrite_write import RewriteError, program
from rc64.facts import Facts
from rc64.semantics import rewritten, tables
from rc64.semantics.lock import locked
from rc64.semantics.lock import write as write_semantics
from rc64.semantics.shown import names_of, shown
from rc64.store.workspace import Workspace
from rc64.style import wording

PROMPT_VERSION = rewrite_packet.PROMPT_VERSION
S, SN = "str", "str?"
FIELDS = ("text", "title", "intro", "what", "why", "question")
SCHEMA: dict[str, Any] = {
    "context": S,
    "edits": [{"subject": S, "field": ("enum", FIELDS), "value": SN, "why": S, "cites": [S]}],
}
WITHDRAWN = "withdrawn"


def places(sem: dict[str, Any]) -> dict[str, tuple[dict[str, Any], tuple[str, ...]]]:
    """Id -> (the record a text sits in, the fields it has), over every written page."""
    out: dict[str, tuple[dict[str, Any], tuple[str, ...]]] = {}
    for doc in docs_packet.DOCS:
        rec = docs_write.current(sem, doc)
        if rec is None:
            continue
        for i, sec in enumerate(rec.get("sections") or []):
            out[f"section:{doc}:{i}"] = (sec, ("title", "intro"))
            for c in sec.get("claims") or []:
                out[str(c["id"])] = (c, ("text",))
        for b in rec.get("bugs") or []:
            out[str(b["id"])] = (b, ("title", "what", "why"))
        for i, q in enumerate(rec.get("open_questions") or []):
            out[f"question:{doc}:{i}"] = (q, ("question",))
    return out


def change_lines(final: dict[str, Any], base: dict[str, Any]) -> list[str]:
    """What the module contexts changed: names, purposes and headers, before and after."""
    out = []
    for k in sorted((k for k in final if k[:2] in ("r:", "v:", "d:", "u:", "c:")), key=addr_key):
        rec, was = final[k], base.get(k) or {}
        if rewritten.overlay(rec) is None:
            continue
        rows = [f"  {f} was: {was.get(f) or '-'}\n  {f} now: {rec.get(f) or '-'}"
                for f in ("label", "purpose", "header") if rec.get(f) != was.get(f)]  # fmt: skip
        rows += [f"  also named `{w['label']}` in {', '.join(w['routines'])}: {w['purpose']}"
                 for w in rec.get("web") or [] if w not in (was.get("web") or [])]  # fmt: skip
        if rows:
            out += [f"### {k} {rec.get('label')}", *rows]
    return out


def build(s: Scene, final: Facts) -> str:
    """`s`: the program without the rewrite; `final`: the facts with it."""
    from rc64.ai.overview_packet import _scrub  # noqa: PLC0415

    base = rewritten.base(final.semantics)
    names = names_of(final)
    lines = [
        f"# rc64 rewrite packet ({PROMPT_VERSION})",
        "The pages of the finished program, after its source was rewritten: make them agree with "
        "the source and with each other.",
        "",
        *rewrite_packet.program_lines(Scene.of(s.ws, final)),
        "",
        f"# context `{DOCS}`",
        "",
        "## what the rewrite of the source changed (cite the subject)",
        *(change_lines(shown(final), base) or ["nothing"]),
    ]
    for doc in docs_packet.DOCS:
        rec = docs_write.current(base, doc)
        if rec is None:
            continue
        lines += ["", f"## page {docs_packet.FILES[doc]}"]
        for i, sec in enumerate(rec.get("sections") or []):
            lines.append(f"[section:{doc}:{i}] title: {names.text(sec['title'])}")
            if sec.get("intro"):
                lines.append(f"  intro: {names.text(sec['intro'])}")
            for c in sec.get("claims") or []:
                lines += [f"[{c['id']}] text: {names.text(c['text'])}", *_basis(c)]
        for b in rec.get("bugs") or []:
            lines.append(f"[{b['id']}] ({b['verdict']}) title: {names.text(b['title'])}")
            lines += [f"  {f}: {names.text(b[f])}" for f in ("what", "why")] + _basis(b)
        for i, q in enumerate(rec.get("open_questions") or []):
            lines.append(f"[question:{doc}:{i}] question: {names.text(q['question'])} "
                         f"(cites {', '.join(q.get('cites') or [])})")  # fmt: skip
    return _scrub("\n".join(lines) + "\n", s.ws)


def _basis(c: dict[str, Any]) -> list[str]:
    res = c.get("result") or {}
    out = [f"  rests on {', '.join(c.get('cites') or []) or '-'}; {c.get('label') or '-'}"]
    if c.get("test") is not None:
        out.append(f"  test {json.dumps(c['test'], sort_keys=True)}: "
                   f"{res.get('verdict') or 'not run'} ({res.get('reason') or '-'})")  # fmt: skip
    return out


def check(answer: Any, final: Facts) -> list[Finding]:
    out: list[Finding] = []
    schema_findings(answer, SCHEMA, "", out)
    if out:
        return out
    if answer["context"] != DOCS:
        return [Finding("wrong_subject", "context", f"the answer is for {answer['context']}")]
    base = rewritten.base(final.semantics)
    at, ids, names = places(base), set(final.by_id()), names_of(final)
    seen: set[tuple[str, str]] = set()
    for i, e in enumerate(answer["edits"]):
        p, k, f = f"edits[{i}]", e["subject"], e["field"]
        if k not in at or f not in at[k][1]:
            out.append(Finding("outside", p, f"{k} {f}: no such text on the pages"))
            continue
        if (k, f) in seen:
            out.append(Finding("twice", p, f"{k} {f}: edited twice"))
        seen.add((k, f))
        if e["value"] is None and k.startswith("section:") and f == "title":
            out.append(Finding("no_value", p, "a section keeps a title"))
        if not e["cites"]:
            out.append(Finding("no_cite", p, "cite the subject, line or claim that says so"))
        for c in e["cites"]:
            if c not in ids and c not in at and c not in final.semantics \
                    and c not in ("overview", "architecture", "terminology") \
                    and not c.startswith("kb:"):  # fmt: skip
                out.append(Finding("unknown_cite", p, f"{c!r} is not an id of the packet"))
        for w in wording.tool_words(e["value"] or ""):
            out.append(Finding("wording", p, f"{w!r} speaks of the tool, not the program"))
        for w in names.stale(e["value"] or "", roles=True):
            out.append(Finding("stale_name", p, f"{w}: nothing has this name"))
    return out


def write(ws: Workspace, answer: dict[str, Any], key: str) -> dict[str, Any]:
    final = tables.load(ws)
    found = check(answer, final)
    if found:
        raise RewriteError(f"{len(found)} finding(s): answer refused", found)
    with locked(ws):
        sem = ws.semantics()
        prog = dict(sem.get("_program") or {})
        docs = rewritten._claims_back(copy.deepcopy(prog.get("docs") or {}))
        at = places({"_program": {"docs": docs}})
        for e in answer["edits"]:
            rec, _fields = at[e["subject"]]
            f = e["field"] if e["value"] is not None or e["field"] == "intro" else WITHDRAWN
            v = e["value"] if f != WITHDRAWN else True
            rec.setdefault("was", {})[f] = rec.get(f)
            rec[f] = v
        prog["docs"] = docs
        rw = dict(program(sem))
        out = {"key": key, "written": answers.now(), "prompt_version": PROMPT_VERSION,
               "file_header": None, "keep": [], "checks": [],
               "changed": sorted({e["subject"] for e in answer["edits"]})}  # fmt: skip
        rw["contexts"] = {**(rw.get("contexts") or {}), DOCS: out}
        prog["rewrite"] = rw
        sem["_program"] = prog
        write_semantics(ws, sem)
    now = tables.joined(final.with_semantics(ws.semantics()))
    for doc in docs_packet.DOCS:
        docs_write.render(ws, now, doc)
    return out

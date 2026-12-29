"""The routine answer: its schema and the free checks run before any write or second call.

An answer names and comments one routine: `label`, `purpose`, `header` (purpose line, then
`Requires:`, `Preserves:`, `Mutates:`, `Notes:`), inline `comments` and `blocks` keyed by
instruction, `code_labels` inside it, names for `cells` that have none, `evidence` and
`open_questions` citing ids, optional `proposals` for `rc64 propose` and `findings` for the log.
Every name and text goes through `rc64 set`'s validators in one pass (`setter.check_many`), the
header through the house-style ABI rules, and the claims through `routine_claims`.
"""

from __future__ import annotations

import json
import re
from typing import Any

from rc64.ai import deny, library, routine_claims, routine_kbcheck, routine_kbcite
from rc64.ai.overview import Finding, schema_findings
from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.semantics import setter
from rc64.semantics.naming import Refused
from rc64.store.workspace import Workspace
from rc64.style import comments as style_comments
from rc64.style import report
from rc64.style import terms as style_terms

S, SN = "str", "str?"
CITES = [S]
FINDING_KINDS = ("game_variable", "technique", "oddity", "cut_content", "bug", "callee_draft")
SCHEMA: dict[str, Any] = {
    "routine": S,
    "label": S,
    "purpose": S,
    "header": S,
    "comments": [{"at": S, "text": S}],
    "blocks": [{"at": S, "text": S}],
    "code_labels": [{"at": S, "name": S}],
    "cells": [{"cell": S, "name": S}],
    "evidence": [{"claim": S, "cites": CITES}],
    "open_questions": [{"question": S, "cites": CITES}],
    "proposals": [
        {
            "command": S,
            "words": [S],
            "options": [{"name": S, "value": S}],
            "evidence": CITES,
            "why": S,
        }
    ],  # fmt: skip
    "findings": [{"kind": ("enum", FINDING_KINDS), "text": S, "cites": CITES}],
}
REFUSED_STYLE = {"requires_missing", "exit_unstated"}
PROPOSAL_OPTS = ("role", "kind", "stride", "end", "at", "size", "terminator", "grammar", "reason")


def cite_kind(c: str, ids: set[str], unknown_ids: set[str], leads: int) -> str | None:
    """`fact`, `other` (a valid non-fact citation) or None (unknown)."""
    if c in ids:
        return "fact"
    if c in unknown_ids or c == "overview" or (c.startswith("kb:") and len(c) > 3):
        return "other"
    m = re.fullmatch(r"research:(\d+)", c)
    if m and int(m.group(1)) < leads:
        return "other"
    return None


def edits(answer: dict[str, Any], rid: str) -> list[tuple[setter.Edit, str]]:
    """The `rc64 set` writes an answer stands for, each with the answer path it comes from
    (cells are separate: a cell already named is skipped, not refused)."""
    out: list[tuple[setter.Edit, str]] = [
        (("label", rid, answer["label"], None), "label"),
        (("purpose", rid, answer["purpose"], None), "purpose"),
        (("header", rid, answer["header"], None), "header"),
    ]
    for i, c in enumerate(answer["comments"]):
        out.append((("comment", rid, c["text"], c["at"]), f"comments[{i}]"))
    for i, c in enumerate(answer["blocks"]):
        out.append((("block", rid, c["text"], c["at"]), f"blocks[{i}]"))
    for i, c in enumerate(answer["code_labels"]):
        out.append((("label", f"l:{c['at']}", c["name"], None), f"code_labels[{i}]"))
    return out


def cell_key(cell: str) -> str:
    c = cell.removeprefix("v:")
    return f"v:{hx(parse_hex(c))}"


def cell_names(answer: dict[str, Any]) -> dict[str, str]:
    """`v:$XXXX` -> the name the answer gives the cell."""
    out = {}
    for c in answer["cells"]:
        try:
            out[cell_key(c["cell"])] = str(c["name"])
        except ValueError:
            continue
    return out


def unnamed_cells(facts: Facts, answer: dict[str, Any]) -> tuple[list[setter.Edit], list[str]]:
    """Cell names to write (only cells with no semantics label yet) and the skipped ones."""
    sem = facts.semantics
    write: list[setter.Edit] = []
    skipped: list[str] = []
    for c in answer["cells"]:
        try:
            key = cell_key(c["cell"])
        except ValueError:
            write.append(("label", c["cell"], c["name"], None))  # refused as unknown_id
            continue
        have = (sem.get(key) or {}).get("label")
        if have and have != c["name"]:
            skipped.append(f"{key} keeps {have} (not {c['name']})")
        elif not have:
            write.append(("label", key, c["name"], None))
    return write, skipped


def _citations(a: dict[str, Any], facts: Facts, ws: Workspace, out: list[Finding]) -> None:
    ids = set(facts.by_id())
    unknown_ids = {str(u.get("id")) for u in ws.read_unknowns() if u.get("id")}
    rs = (facts.semantics.get("_program") or {}).get("research")
    leads = len(rs.get("items", [])) if isinstance(rs, dict) else 0
    fact_cited = False
    groups = [("evidence", a["evidence"]), ("open_questions", a["open_questions"]),
              ("findings", a["findings"])]  # fmt: skip
    libs = library.lead_ids(ws, facts, a["routine"])
    for name, items in groups:
        for i, it in enumerate(items):
            if name == "evidence" and not it["cites"]:
                out.append(Finding("no_cite", f"{name}[{i}]", "every claim cites at least one id"))
            if any(c.startswith("lib:") for c in it["cites"]) and not ids & set(it["cites"]):
                out.append(Finding("library_only_cite", f"{name}[{i}]", "a library lead is a "
                                   "hypothesis from another program: cite this routine's facts "
                                   "that confirm it beside it"))  # fmt: skip
            for c in it["cites"]:
                k = ("other" if c in libs else None) if c.startswith("lib:") else cite_kind(
                    c, ids, unknown_ids, leads)  # fmt: skip
                if k is None:
                    out.append(
                        Finding(
                            "unknown_cite",
                            f"{name}[{i}]",
                            f"{c!r} is not a fact id, an unknowns id, overview, research:N, "
                            "kb:... or one of this routine's library leads",
                        )
                    )
                fact_cited |= k == "fact" and name == "evidence"
    if not fact_cited:
        out.append(Finding("no_fact_cite", "evidence", "the evidence cites no fact id"))
    for i, p in enumerate(a["proposals"]):
        for c in p["evidence"]:
            if c not in ids:
                out.append(Finding("unknown_cite", f"proposals[{i}]", f"{c!r} is not a fact id"))


def callee_of_finding(f: dict[str, Any], facts: Facts, rid: str) -> str | None:
    """The callee a `callee_draft` finding is about: the one routine id it cites that the
    routine calls (None when it cites none, or several)."""
    from rc64.ai import routine_queue  # noqa: PLC0415

    recs = {r.id: r.data for r in facts.of("routine")}
    mine = set(routine_queue.callees(recs[rid], set(recs))) - {rid}
    got = [c for c in dict.fromkeys(f["cites"]) if c in mine]
    return got[0] if len(got) == 1 else None


def _callee_findings(a: dict[str, Any], facts: Facts, rid: str, out: list[Finding]) -> None:
    for i, f in enumerate(a["findings"]):
        if f["kind"] == "callee_draft" and callee_of_finding(f, facts, rid) is None:
            why = ("a callee_draft finding cites exactly one routine this routine calls "
                   "(r:$XXXX) and the facts that show its draft is wrong")  # fmt: skip
            out.append(Finding("callee_draft_target", f"findings[{i}]", why))


def _proposals(a: dict[str, Any], facts: Facts, ws: Workspace, out: list[Finding]) -> None:
    """Each proposal parses, cites evidence and passes the filing pre-check (`rc64 propose`'s
    guards on facts on disk): a refusal there would only surface at the next `rc64 analyze`."""
    from rc64.proposals import commands, filing  # noqa: PLC0415

    filed = list(ws.semantics().get("_proposals", []))
    known = facts.by_id() if a["proposals"] else {}
    for i, p in enumerate(a["proposals"]):
        opts = {o["name"]: o["value"] for o in p["options"]}
        bad = [k for k in opts if k not in PROPOSAL_OPTS]
        if bad:
            out.append(Finding("bad_proposal", f"proposals[{i}]", f"unknown option {bad[0]!r}"))
            continue
        try:
            body = commands.build(
                p["command"], list(p["words"]), {k: opts.get(k) for k in PROPOSAL_OPTS}
            )
        except commands.BadCommand as exc:
            out.append(Finding("bad_proposal", f"proposals[{i}]", str(exc)))
            continue
        if not p["evidence"]:
            out.append(Finding("no_cite", f"proposals[{i}]", "a proposal cites its evidence"))
            continue
        if body["command"] == "retract" or not all(c in known for c in p["evidence"]):
            continue  # unknown citations are reported by the citation check
        trial = {"id": f"p:check{i}", **body, "evidence": list(p["evidence"])}
        trial["checked"] = list(p["evidence"])
        v = filing.precheck(trial, facts, filed)
        if v.outcome == "refused":
            why = commands.REASONS.get(v.reason or "", ("", ""))[1] if v.reason else ""
            out.append(
                Finding(
                    "proposal_refused",
                    f"proposals[{i}]",
                    f"rc64 propose would refuse it: {v.reason}"
                    + (f" ({v.detail})" if v.detail else "")
                    + (f": {why}" if why else ""),
                )
            )


def _style(a: dict[str, Any], facts: Facts, ws: Workspace, rid: str, out: list[Finding]) -> None:
    for code, detail in report.header_findings(facts, rid, a["header"]):
        if code in REFUSED_STYLE:
            out.append(Finding(code, "header", detail))
    head_purpose = style_comments.purpose(a["header"].splitlines())
    if " ".join(head_purpose.split()) != " ".join(a["purpose"].split()):
        out.append(
            Finding(
                "purpose_mismatch",
                "header",
                "the header's first lines must be the purpose, word for word",
            )
        )
    terms = style_terms.load(style_terms.find(ws.root))
    names = [("label", a["label"])] + [(f"code_labels[{i}]", c["name"])
                                       for i, c in enumerate(a["code_labels"])]  # fmt: skip
    names += [(f"cells[{i}]", c["name"]) for i, c in enumerate(a["cells"])]
    for path, n in names:
        for code, detail in terms.label(n):
            if code == "banned_synonym":
                out.append(Finding(code, path, detail))
    texts = [("purpose", a["purpose"]), ("header", a["header"])]
    texts += [(f"comments[{i}]", c["text"]) for i, c in enumerate(a["comments"])]
    texts += [(f"blocks[{i}]", c["text"]) for i, c in enumerate(a["blocks"])]
    for path, t in texts:
        for code, detail in terms.prose(t):
            out.append(Finding(code, path, detail))


def _validators(
    a: dict[str, Any], facts: Facts, ws: Workspace, rid: str, out: list[Finding]
) -> None:
    pairs = edits(a, rid)
    cells, _skipped = unnamed_cells(facts, a)
    pairs += [(e, f"cells[{e[1]}]") for e in cells]
    for i, exc in setter.check_many(ws, [e for e, _ in pairs], facts):
        out.append(Finding(exc.code, pairs[i][1], exc.detail))


def _kb() -> Any:
    """The knowledge base (None without one)."""
    from rc64.kb.store import KB, KBError  # noqa: PLC0415
    from rc64.style.terms import _kb_dir  # noqa: PLC0415

    root = _kb_dir()
    try:
        return KB(root) if root is not None else None
    except KBError:
        return None


def routine_digest(facts: Facts, rid: str) -> Any:
    """The KB digest of the routine (None without a knowledge base): from the records alone, so
    it is made once per facts (a packet, its key and its checks ask for it several times)."""
    k = f"kb_digest:{rid}"
    if k not in facts.memo:
        facts.memo[k] = _routine_digest(facts, rid)
    return facts.memo[k]


def _routine_digest(facts: Facts, rid: str) -> Any:
    from rc64.ai.kbctx import digest  # noqa: PLC0415
    from rc64.kb.store import KB, KBError  # noqa: PLC0415
    from rc64.style.terms import _kb_dir  # noqa: PLC0415

    root = _kb_dir()
    if root is None:
        return None
    try:
        return digest.digest(facts, KB(root), rid)
    except (KBError, OSError):
        return None


def normalised(answer: dict[str, Any]) -> dict[str, Any]:
    """The answer with its header's `Sets:` read as `Mutates:` and its sections in the house
    order (answers recorded before the rename; the wording is untouched)."""
    head = answer.get("header")
    if not isinstance(head, str):
        return answer
    return {**answer, "header": style_comments.normalise_header(head)}


def check(answer: Any, facts: Facts, ws: Workspace, rid: str) -> list[Finding]:
    """Every finding on `answer` for routine `rid` (empty: accepted)."""
    out: list[Finding] = []
    schema_findings(answer, SCHEMA, "", out)
    if out:
        return out
    if re.search(r"(?m)^\s*Review\s*:", str(answer.get("header") or "")):
        out.append(Finding("review_section", "header", "`Review:` is written by rc64 from the "
                           "review items, never by an answer"))  # fmt: skip
    a: dict[str, Any] = normalised(answer)
    if a["routine"] != rid:
        return [Finding("wrong_routine", "routine", f"the answer is for {a['routine']}, not {rid}")]
    _citations(a, facts, ws, out)
    _callee_findings(a, facts, rid, out)
    _proposals(a, facts, ws, out)
    try:
        _validators(a, facts, ws, rid, out)
    except Refused as exc:  # facts stale: nothing can be checked
        return [Finding(exc.code, "answer", exc.detail)]
    _style(a, facts, ws, rid, out)
    for code, path, detail in routine_claims.check(facts, rid, a):
        out.append(Finding(code, path, detail))
    dg = routine_digest(facts, rid)
    for code, path, detail in routine_kbcheck.check(facts, rid, a, dg) if dg else []:
        out.append(Finding(code, path, detail))
    kb = _kb()
    for code, path, detail in routine_kbcite.check(facts, rid, a, kb) if kb else []:
        out.append(Finding(code, path, detail))
    pats = deny.load(ws.root)
    for u in deny.urls_in(a) if pats else []:
        p = deny.denied(u, pats)
        if p is not None:
            out.append(Finding("denied_source", "answer", f"{u} is under the denied {p}"))
    return out


def _instructions(facts: Facts, rid: str) -> int:
    d = next(r.data for r in facts.of("routine") if r.id == rid)
    blocks = {b.data["start"]: b.data for b in facts.of("block")}
    return sum(len(blocks.get(b, {}).get("ins", [])) for b in d["blocks"])


# ---- the claim-verifier's verdict ---------------------------------------------------------------

VERDICT: dict[str, Any] = {
    "verdict": ("enum", ("agree", "disagree")),
    "conflicts": [{"field": S, "claim": S, "cites": CITES, "why": S}],
    "note": S,
}


def check_verdict(v: Any, facts: Facts) -> list[Finding]:
    out: list[Finding] = []
    schema_findings(v, VERDICT, "", out)
    if out:
        return out
    ids = set(facts.by_id())
    for i, c in enumerate(v["conflicts"]):
        if not c["cites"]:
            out.append(Finding("no_cite", f"conflicts[{i}]", "a conflict cites the fact"))
        for x in c["cites"]:
            if x not in ids and not (x.startswith("kb:") and len(x) > 3):
                out.append(Finding("unknown_cite", f"conflicts[{i}]",
                                   f"{x!r} is not a fact id or a kb: entry"))  # fmt: skip
    if v["verdict"] == "disagree" and not v["conflicts"]:
        out.append(Finding("schema", "conflicts", "a disagree verdict lists its conflicts"))
    return out


def read(text: str) -> tuple[Any, str | None]:
    try:
        return json.loads(text), None
    except json.JSONDecodeError as exc:
        return text, f"not JSON: {exc.msg} at line {exc.lineno}"

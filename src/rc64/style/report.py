"""House-style findings over a workspace's semantics: label names, routine
headers against the computed ABI, comments and terminology. Reports; refuses nothing (the
write path refuses through `semantics.naming` and `semantics.lint`, which use the same rules).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any

from rc64.analyze.util import parse_hex
from rc64.facts import Facts
from rc64.style import comments, headers, names
from rc64.style.terms import Terms


@dataclass(frozen=True)
class Finding:
    rule: str
    key: str
    detail: str


def name_kind(facts: Facts, key: str, sem: dict[str, Any] | None = None) -> str:
    """The kind of name a semantics key takes, by the facts and what `sem` (today's
    records, or the ones being written) says a byte range is."""
    if key.startswith(("r:", "c:")):
        return "code"
    if key.startswith("l:"):
        a = parse_hex(key[2:])
        return "code" if a in facts.ins() else "operand"
    rec = facts.by_id().get(key)
    if rec is not None and rec.type == "object":
        if rec.data.get("class") == "code" or rec.data["start"] in {
            b.data["start"] for b in facts.of("block")
        }:
            return "code"
        said = (facts.semantics if sem is None else sem).get(key) or {}
        if (said.get("asset") or {}).get("kind") == "code":
            return "code"  # (bytes an answer read as an instruction)
    return "variable"


def first_uses(facts: Facts, routine: dict[str, Any]) -> dict[str, str]:
    blocks = {b.data["start"]: b for b in facts.of("block")}
    entry = blocks.get(routine["entry"])
    if entry is None:
        return {}
    ins = facts.ins()
    return headers.first_uses([ins[parse_hex(a)] for a in entry.data["ins"] if parse_hex(a) in ins])


def header_findings(facts: Facts, key: str, text: str) -> list[tuple[str, str]]:
    """A routine header (or purpose) against the facts' ABI for `key`."""
    by = facts.by_id()
    r = by.get(key)
    routine = r.data if r is not None and r.type == "routine" else None
    summary = None
    if routine is not None:
        s = by.get(f"summary:{routine['entry']}")
        summary = s.data if s is not None else None
    uses = first_uses(facts, routine) if routine is not None else None
    return headers.check(text, routine, summary, uses)


def workspace(facts: Facts, terms: Terms) -> list[Finding]:
    from rc64.semantics.system_cells import system_cells  # noqa: PLC0415

    out: list[Finding] = []
    ins = facts.ins()
    labels = facts.labels()
    for key, rec in sorted(facts.semantics.items()):
        if key.startswith("_") or not isinstance(rec, dict):
            continue
        label = rec.get("label")
        # (a cell the KB names keeps the KB's name: no house rule is about it)
        system = key.startswith("v:") and system_cells(facts).get(parse_hex(key[2:])) == label
        if isinstance(label, str) and not system:
            for rule, detail in names.findings(label, name_kind(facts, key)):
                out.append(Finding(rule, key, f"{label}: {detail}"))
            for rule, detail in terms.label(label):
                out.append(Finding(rule, key, f"{label}: {detail}"))
        text = rec.get("header") or rec.get("purpose")
        if key.startswith("r:") and isinstance(text, str):
            for rule, detail in header_findings(facts, key, text):
                out.append(Finding(rule, key, detail))
        for field in ("header", "purpose", "section_header", "summary"):
            t = rec.get(field)
            if isinstance(t, str):
                for rule, detail in comments.raw_addresses(t, header=True) + terms.prose(t):
                    out.append(Finding(rule, key, f"{field}: {detail}"))
        for at, t in sorted((rec.get("comments") or {}).items()):
            if not isinstance(t, str):
                continue
            d = ins.get(parse_hex(at))
            used = (
                {labels[a].lower() for a in (d.get("op"), parse_hex(at)) if a in labels}
                if d
                else set()
            )
            found = comments.inline(t, d["mn"] if d else None, used) + terms.prose(t)
            for rule, detail in found:
                out.append(Finding(rule, f"{key} {at}", detail))
    out += stale_findings(facts)
    for name in sorted(facts.semantics.get("_constants") or {}):
        for rule, detail in names.findings(name, "constant") + terms.label(name):
            out.append(Finding(rule, "_constants", f"{name}: {detail}"))
    return out


def stale_findings(facts: Facts) -> list[Finding]:
    """`stale_name`: a tool-shaped name in stored prose that names nothing now and maps to
    nothing through the address it encodes (`semantics/shown.py`); shown as written until a
    pass or a person rewrites it."""
    from rc64.semantics.shown import names_of  # noqa: PLC0415

    n = names_of(facts)
    out: list[Finding] = []

    def walk(v: Any, where: str) -> None:
        if isinstance(v, str):
            for w in n.stale(v, roles=True):
                out.append(Finding("stale_name", where, f"{w}: names nothing now"))
        elif isinstance(v, dict):
            for k, x in v.items():
                if k not in ("label", "tool_name", "key", "answer_key", "cites", "evidence", "ai",
                             "name_history"):  # fmt: skip
                    walk(x, where)
        elif isinstance(v, list):
            for x in v:
                walk(x, where)

    for key, rec in sorted(facts.semantics.items()):
        walk(_without_questions(rec) if key == "_program" else rec, key)
    return out


def _without_questions(program: dict[str, Any]) -> dict[str, Any]:
    """The program's record without the words of answered questions: a question keeps the words it
    was asked in, so a name that has changed since is no fault of its answer."""
    given = program.get("answers")
    if not isinstance(given, dict) or not isinstance(given.get("questions"), dict):
        return program
    rows = {k: {f: v for f, v in q.items() if f != "question"}
            for k, q in given["questions"].items()}  # fmt: skip
    return {**program, "answers": {**given, "questions": rows}}


def counts(found: list[Finding]) -> Counter[str]:
    return Counter(f.rule for f in found)


GROUPS = {
    "naming": {
        "bad_casing", "unknown_prefix", "missing_prefix", "double_prefix", "code_prefix",
        "smc_prefix", "suffix_needs_prefix",
    },
    "terminology": {"banned_synonym", "unknown_word"},
    "headers": {
        "no_purpose", "section_order", "section_item", "requires_missing",
        "preserves_contradicted", "mutates_contradicted", "exit_unstated", "header_address",
        "abi_in_notes", "inline_too_long",
    },
}  # fmt: skip


def group_of(rule: str) -> str:
    return next((g for g, rules in GROUPS.items() if rule in rules), "comments")

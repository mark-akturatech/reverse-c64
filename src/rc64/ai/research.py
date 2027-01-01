"""The research answer: its schema and the free checks run before any second model call.

An answer says what was searched for (`basis`, `subject`, `queries`), whether the pages found
describe the program of the brief (`match`), the `sources` and the `items`: short claims in the
model's own words, each in a section, with source ids and a confidence. Web text is untrusted:
every text field is shape-checked (no newline, backquote or markup; size limits), quotes are
short, and a match that is ambiguous or names another program carries no items.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from rc64.ai.overview import SN, Finding, S, schema_findings
from rc64.ai.research_packet import NUMBER, SECTIONS, allowed_words, words

BASES = ("identified", "guess")
MATCHES = ("confirmed", "ambiguous", "mismatch", "not_found")
SOURCE_KINDS = (
    "manual", "wiki", "database", "interview", "postmortem", "review", "magazine", "fan",
    "cheats", "forum", "archive", "other",
)  # fmt: skip
CONFIDENCE = ("high", "medium", "low")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ADDRESS = re.compile(r"^\$[0-9A-Fa-f]{4}$")
TERM_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9 '\-]*$")
BAD_TEXT = re.compile(r"[\n\r`<>\x00-\x08]")
# size limits: characters per field, quote words, list lengths, the whole answer
# a verbatim web quote stays short (copyright); no other size limit
QUOTE_WORDS = 25

POKE = {"address": S, "value": SN, "effect": S}
SCHEMA: dict[str, Any] = {
    "basis": ("enum", BASES),
    "subject": {"title": S, "author": SN, "publisher": SN, "year": SN},
    "match": {"status": ("enum", MATCHES), "note": S, "candidates": [S]},
    "queries": [S],
    "sources": [{"id": S, "url": S, "title": S, "kind": ("enum", SOURCE_KINDS), "accessed": S}],
    "items": [
        {
            "section": ("enum", SECTIONS),
            "claim": S,
            "quote": SN,
            "term": SN,
            "poke": ("obj?", POKE),
            "sources": [S],
            "confidence": ("enum", CONFIDENCE),
            "disagreement": SN,
        }
    ],
    "searched": S,
    "note": S,
}


def _texts(a: dict[str, Any]) -> list[tuple[str, str, str | None]]:
    """(path, text, limit name) of every text field of the answer."""
    out: list[tuple[str, str, str | None]] = [("note", a["note"], "note")]
    out.append(("match.note", a["match"]["note"], "match_note"))
    out += [
        (f"match.candidates[{i}]", c, "source_title")
        for i, c in enumerate(a["match"]["candidates"])
    ]
    for f in ("title", "author", "publisher", "year"):
        if a["subject"][f] is not None:
            out.append((f"subject.{f}", a["subject"][f], "source_title"))
    out += [(f"queries[{i}]", q, "query") for i, q in enumerate(a["queries"])]
    for i, s in enumerate(a["sources"]):
        out += [(f"sources[{i}].url", s["url"], "url"), (f"sources[{i}].title", s["title"],
                 "source_title"), (f"sources[{i}].id", s["id"], "term")]  # fmt: skip
    for i, it in enumerate(a["items"]):
        p = f"items[{i}]"
        out.append((f"{p}.claim", it["claim"], "claim"))
        for f, lim in (("quote", "quote"), ("term", "term"), ("disagreement", "disagreement")):
            if it[f] is not None:
                out.append((f"{p}.{f}", it[f], lim))
        if it["poke"] is not None:
            out.append((f"{p}.poke.effect", it["poke"]["effect"], "effect"))
            if it["poke"]["value"] is not None:
                out.append((f"{p}.poke.value", it["poke"]["value"], "value"))
    return out


def _shape(a: dict[str, Any], out: list[Finding]) -> None:
    for path, text, _lim in _texts(a):
        if BAD_TEXT.search(text):
            out.append(Finding("bad_text", path, "no newline, backquote, < or > in any text"))
    for i, it in enumerate(a["items"]):
        if it["quote"] is not None and len(it["quote"].split()) > QUOTE_WORDS:
            out.append(Finding("too_long", f"items[{i}].quote", f"at most {QUOTE_WORDS} words"))


def _sources(a: dict[str, Any], out: list[Finding]) -> None:
    ids: dict[str, int] = {}
    for i, s in enumerate(a["sources"]):
        if s["id"] in ids:
            out.append(Finding("schema", f"sources[{i}].id", f"{s['id']!r} twice"))
        ids.setdefault(s["id"], i)
        u = urlparse(s["url"])
        if u.scheme not in ("http", "https") or not u.netloc:
            out.append(
                Finding("bad_url", f"sources[{i}].url", f"{s['url']!r}: http(s) with a host")
            )
        if not DATE.match(s["accessed"]):
            out.append(Finding("schema", f"sources[{i}].accessed", "a date YYYY-MM-DD"))
    used: set[str] = set()
    for i, it in enumerate(a["items"]):
        if not it["sources"]:
            out.append(Finding("no_source", f"items[{i}]", "every item names a source"))
        for sid in it["sources"]:
            used.add(sid)
            if sid not in ids:
                out.append(Finding("unknown_source", f"items[{i}]", f"{sid!r} is not a source id"))
    for sid, i in ids.items():
        if sid not in used:
            out.append(Finding("unused_source", f"sources[{i}]", f"{sid!r} is cited by no item"))


def _items(a: dict[str, Any], out: list[Finding]) -> None:
    for i, it in enumerate(a["items"]):
        p = f"items[{i}]"
        if it["section"] == "terms" and it["term"] is None:
            out.append(Finding("schema", f"{p}.term", "a `terms` item names its term"))
        if it["term"] is not None and not TERM_NAME.match(it["term"].strip()):
            out.append(Finding("schema", f"{p}.term", "letters, digits, spaces, - and '"))
        if it["poke"] is not None and not ADDRESS.match(it["poke"]["address"].strip()):
            out.append(Finding("schema", f"{p}.poke.address", "an address $XXXX"))
        if a["basis"] == "guess" and it["confidence"] == "high":
            out.append(Finding("guess_confident", p, "research on a guess is never high"))
    m, n = a["match"]["status"], len(a["items"])
    if m in ("ambiguous", "mismatch") and n:
        out.append(
            Finding("latched", "items",
                    f"the match is {m}: record no items about a program that may be another")
        )  # fmt: skip
    if (m == "not_found" and n) or (m == "confirmed" and not n):
        out.append(Finding("match_items", "match", f"a {m} match with {n} items"))


def _against_overview(a: dict[str, Any], ov: dict[str, Any] | None, out: list[Finding]) -> None:
    ident = (ov or {}).get("identification") or {}
    status = ident.get("status")
    if status not in BASES:
        out.append(
            Finding("not_identified", "basis",
                    f"the overview is {status or 'missing'}: no research")
        )  # fmt: skip
        return
    if a["basis"] != status:
        out.append(Finding("not_identified", "basis", f"the overview's status is {status}"))
    names = [ident.get("title")] + list(ident.get("alternatives") or [])
    want = {" ".join(sorted(words(str(n)))) for n in names if n}
    if " ".join(sorted(words(a["subject"]["title"]))) not in want:
        out.append(
            Finding("wrong_subject", "subject.title",
                    f"{a['subject']['title']!r} is not the overview's title or an alternative")
        )  # fmt: skip
    allowed = allowed_words(ident)
    for i, q in enumerate(a["queries"]):
        bad = sorted(w for w in words(q) - allowed if not NUMBER.match(w))
        if bad:
            out.append(
                Finding("query_word", f"queries[{i}]",
                        f"{', '.join(bad)}: only the program's own words and generic ones")
            )  # fmt: skip


MORE = ("scores", "music", "archive")  # asked later than the rest, each with its own record


def check(answer: Any, ov: dict[str, Any] | None, deny: list[str] | None = None) -> list[Finding]:
    """Every finding on `answer` against the workspace's overview record (empty: accepted).
    `deny`: the workspace's denied host patterns (`rc64.ai.deny`)."""
    out: list[Finding] = []
    more = answer if isinstance(answer, dict) else {}
    rows, tune, page = (more.get(k) for k in MORE)
    if isinstance(answer, dict):  # (an answer from before they were asked for has none)
        answer = {k: v for k, v in answer.items() if k not in MORE}
    schema_findings(answer, SCHEMA, "", out)
    if out:
        return out
    if rows is not None:
        from rc64.ai import scores  # noqa: PLC0415

        out += scores.check(rows, ov, answer["match"]["status"])
    if tune is not None:
        from rc64.ai import music  # noqa: PLC0415

        out += music.check(tune, ov, answer["match"]["status"])
    if page is not None:
        from rc64.ai import archive  # noqa: PLC0415

        out += archive.check(page, ov, answer["match"]["status"])
    if deny:
        from rc64.ai import deny as deny_mod  # noqa: PLC0415

        for i, s in enumerate(answer["sources"]):
            hit = deny_mod.denied(s["url"], deny)
            if hit is not None:
                out.append(Finding("denied_source", f"sources[{i}].url", f"under the denied {hit}"))
    if not DATE.match(answer["searched"]):
        out.append(Finding("schema", "searched", "a date YYYY-MM-DD"))
    _against_overview(answer, ov, out)
    _shape(answer, out)
    _sources(answer, out)
    _items(answer, out)
    return out

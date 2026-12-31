"""What an answer to open questions has to hold.

The answer file: `{"answers": [...]}`; one answer ends one or more questions with everything it
changes. `check` gives every finding on a file's answers together with those given before: a
settled one needs a proof, a guess what was tried and the words "most likely", and no place may
stay as open as it was. The edits of the source take the deep rewrite's checks. No model calls,
nothing written.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from rc64.ai import deep, deny, docs, look, research_packet, rewrite
from rc64.ai.answers import Store
from rc64.ai.overview import Finding, schema_findings
from rc64.ai.questions import GUESS, LIKELY, SETTLED, Item, Place, hedged, standard
from rc64.ai.rewrite_select import Scene
from rc64.semantics.shown import names_of

S, SN, LIST = "str", "str?", ["str"]
CODE, RUN, SOURCE = "code", "run", "source"
HOW = ("enum", (CODE, RUN, SOURCE))
SCHEMA: dict[str, Any] = {
    "questions": LIST,
    "end": ("enum", (SETTLED, GUESS)),
    "answer": S,
    "why": SN,
    "proof": [{"kind": HOW, "cites": LIST, "look": SN, "url": SN, "shows": S}],
    "tried": [{"how": HOW, "what": S, "look": SN}],
    "no_look": SN,
    "edits": [{"subject": S, "field": ("enum", rewrite.FIELDS), "at": SN, "value": SN}],
    "texts": [{"at": S, "value": SN}],
    "terms": [{"term": S, "definition": S, "not": LIST}],
    "stands": [{"place": S, "why": S}],
    "queries": LIST,
}
EMPTY: dict[str, Any] = {"why": None, "proof": [], "tried": [], "no_look": None, "edits": [],
                         "texts": [], "terms": [], "stands": [], "queries": []}  # fmt: skip
PARTS: dict[str, dict[str, Any]] = {"proof": {"cites": [], "look": None, "url": None},
                                    "tried": {"look": None}, "edits": {"at": None},
                                    "terms": {"not": []}}  # fmt: skip
SEEN = re.compile(
    r"\b(?:screens?|sprites?|colou?rs?|pictures?|shapes?|shows?|shown|visible|displays?|drawn|"
    r"looks? like|appears?|sounds?|hears?|heard|tunes?|music|noise|voices?|animat\w+|"
    r"flash\w*|blink\w*)\b",
    re.IGNORECASE,
)


def whole(a: Any) -> Any:
    """An answer with the parts left out put in, empty."""
    if not isinstance(a, dict):
        return a
    out = {**EMPTY, **a}
    for part, more in PARTS.items():
        if isinstance(out[part], list):
            out[part] = [{**more, **x} if isinstance(x, dict) else x for x in out[part]]
    return out


def answers_of(file: Any) -> tuple[list[dict[str, Any]], list[Finding]]:
    """The file's answers in full, or what is wrong with its shape."""
    got = file.get("answers") if isinstance(file, dict) and set(file) == {"answers"} else None
    if not isinstance(got, list) or not got:
        return [], [Finding("schema", "answer", 'an object with one list: {"answers": [...]}')]
    out: list[Finding] = []
    rows = [whole(a) for a in got]
    for i, a in enumerate(rows):
        schema_findings(a, SCHEMA, f"answers[{i}]", out)
    return ([], out) if out else (rows, [])


# ---- one answer ---------------------------------------------------------------------------------


def seen(it: Item) -> bool:
    """A question about something one sees or hears."""
    return it.asked and it.on_code and bool(SEEN.search(it.text))


def _look_first(a: dict[str, Any], p: str) -> list[Finding]:
    ran = any(x["look"] for x in [*a["proof"], *a["tried"]])
    if ran or a["no_look"]:
        return []
    return [
        Finding(
            "look_first",
            p,
            "this is about something seen or heard: run the program and "
            "look (rc64 ai look), or say in `no_look` why looking cannot tell",
        )
    ]


def _proof(s: Scene, a: dict[str, Any], p: str, looks: dict[str, Any]) -> list[Finding]:
    out = []
    ids = s.facts.by_id()
    pats = deny.load(s.ws.root)
    for i, x in enumerate(a["proof"]):
        q = f"{p}.proof[{i}]"
        if x["kind"] == CODE and not rewrite.fact_cited(s, x["cites"]):
            out.append(Finding("no_cite", q, "cite the lines (ins:$XXXX) or facts that show it"))
        if x["kind"] == RUN and not x["look"]:
            out.append(Finding("no_look", q, "name the look (`look`) that shows it"))
        if x["kind"] == SOURCE and not x["url"] and not any(
                c.startswith("research:") for c in x["cites"]):  # fmt: skip
            out.append(Finding("no_source", q, "give the page's url, or cite its research:N"))
        if x["url"] and (hit := deny.denied(x["url"], pats)) is not None:
            out.append(Finding("denied_source", q, f"under the denied {hit}"))
        n = len((((s.records.get("_program") or {}).get("research") or {}).get("items")) or [])
        for c in x["cites"]:
            web = re.fullmatch(r"research:(\d+)", c)
            if web and int(web.group(1)) < n:
                continue
            if c not in ids and c not in s.facts.semantics and c not in s.home \
                    and c not in rewrite.SOURCES and not c.startswith("kb:"):  # fmt: skip
                out.append(Finding("unknown_cite", q, f"{c!r} is no fact id or subject"))
    for x in [*a["proof"], *a["tried"]]:
        if x["look"] and x["look"] not in looks:
            out.append(
                Finding(
                    "unknown_look",
                    p,
                    f"{x['look']!r}: no such look of this program was "
                    "run on vice (rc64 ai look --list)",
                )
            )
    return out


def _end(a: dict[str, Any], mine: list[Item], p: str) -> list[Finding]:
    out = []
    if a["end"] == SETTLED:
        kinds = {x["kind"] for x in a["proof"]}
        if not kinds:
            out.append(
                Finding(
                    "no_proof",
                    p,
                    "settled needs a proof: a line of the code, a look or "
                    "a published source; else it is a best_guess",
                )
            )
        if kinds == {SOURCE} and any(i.on_code for i in mine):
            out.append(Finding("source_only", p, "a source does not settle what the code does: "
                               "check it against the code, or make it a best_guess"))  # fmt: skip
        if LIKELY.search(a["answer"]):
            out.append(Finding("not_settled", p, '"most likely" is a best_guess'))
    else:
        if not a["why"]:
            out.append(Finding("no_why", p, "say in `why` why this answer is the likeliest"))
        if not LIKELY.search(a["answer"]):
            out.append(Finding("not_worded", p, 'a best guess says "most likely"'))
        if not a["tried"]:
            out.append(Finding("not_tried", p, "say in `tried` what was read, run and searched"))
        if any(i.on_code for i in mine):
            if not any(x["how"] == CODE for x in a["tried"]):
                out.append(Finding("not_tried", p, "read the code first (`tried` with how: code)"))
            if not a["no_look"] and not any(x["look"] for x in a["tried"]):
                out.append(Finding("not_tried", p, "a guess needs a look in `tried`, or `no_look` "
                                   "with the reason why running cannot tell"))  # fmt: skip
    for x in hedged(a["answer"]):
        out.append(Finding("still_open", p, f"{x!r} leaves it open: say what it is, or what is "
                           "most likely"))  # fmt: skip
    return out


def _queries(s: Scene, a: dict[str, Any], p: str) -> list[Finding]:
    from rc64.semantics.rewritten import early_pages  # noqa: PLC0415

    ov = early_pages(s.records.get("_program") or {}).get("overview") or {}
    return bad_queries(ov.get("identification") or {}, a["queries"], p)


def bad_queries(ident: dict[str, Any], queries: list[str], p: str) -> list[Finding]:
    """The research pass's rule: only the program's own words and generic ones go out."""
    ok = research_packet.allowed_words(ident)
    out = []
    for q in queries:
        bad = sorted(
            w for w in research_packet.words(q) - ok if not research_packet.NUMBER.match(w)
        )
        if bad:
            out.append(Finding("query_word", p, f"{', '.join(bad)}: only the program's own words "
                               "and generic ones"))  # fmt: skip
    return out


# ---- what the answers change --------------------------------------------------------------------


def cites_of(a: dict[str, Any], subject: str) -> list[str]:
    got = [c for x in a["proof"] for c in x["cites"] if not c.startswith("research:")]
    return list(dict.fromkeys(got)) or [subject]


def edits_by_file(s: Scene, given: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """File -> its edits, in the rewrites' format."""
    out: dict[str, dict[str, Any]] = {}
    for a in given:
        for e in a["edits"]:
            ctx = s.home.get(e["subject"], "")
            one = out.setdefault(ctx, {"context": ctx, "edits": [], "uses": [], "moves": [],
                                       "tables": [], "file_header": None, "keep": [],
                                       "settled": []})  # fmt: skip
            one["edits"].append({**e, "why": a["answer"], "cites": cites_of(a, e["subject"])})
    return out


def _edits(s: Scene, given: list[dict[str, Any]]) -> list[Finding]:
    out: list[Finding] = []
    by = edits_by_file(s, given)
    for e in by.pop("", {"edits": []})["edits"]:
        out.append(Finding("outside", e["subject"], "no subject of the program's source"))
    for ctx, one in by.items():
        rows = [f for f in rewrite._edit_findings(s, ctx, one) if f.code != "dropped"]
        rows += deep.guards(s, one)
        for f in rows:
            m = re.match(r"edits\[(\d+)\]", f.path)
            e = one["edits"][int(m.group(1))] if m else None
            at = f"{e['subject']} {e['field']} {e['at'] or ''}".strip() if e else f.path
            out.append(Finding(f.code, at, f.detail))
    return out


def _once(given: list[dict[str, Any]]) -> list[Finding]:
    """A place is changed by one answer: which of two stands must not hang on their order."""
    out = []
    by: dict[tuple[str, ...], str] = {}
    for a in given:
        q = a["questions"][0]
        rows: list[tuple[str, ...]] = [
            (e["subject"], e["field"], e["at"] or "") for e in a["edits"]]  # fmt: skip
        rows += [(x["at"],) for x in a["texts"]] + [("term", x["term"].lower()) for x in a["terms"]]
        for k in rows:
            if k in by:
                out.append(Finding("twice", " ".join(k).strip(), f"the answers to {by[k]} and {q} "
                                   "both change it: put the whole new text in one of them and "
                                   "record both again"))  # fmt: skip
            by.setdefault(k, q)
    return out


def _flat(text: Any) -> str:
    return " ".join(str(text or "").split())


def new_texts(given: list[dict[str, Any]]) -> dict[tuple[str, str], Any]:
    """(subject or `program`, place's `at`) -> the text an answer puts there (None: taken away)."""
    out: dict[tuple[str, str], Any] = {}
    for a in given:
        for e in a["edits"]:
            at = f"{e['field']}:{e['at']}" if e["field"] in rewrite.KEYED else e["field"]
            out[(e["subject"], "name" if at == "label" else at)] = e["value"]
        for x in a["texts"]:
            out[("program", x["at"])] = x["value"]
    return out


def _text_of(p: Place, new: dict[tuple[str, str], Any]) -> tuple[bool, Any]:
    """Whether an answer changes the place, and what stands there then."""
    keys = [(p.subject, p.at), ("program", p.at), ("program", f"{p.subject} {p.at}")]
    return next(((True, new[k]) for k in keys if k in new), (False, None))


def left_open(s: Scene, items: dict[str, Item], given: list[dict[str, Any]]) -> list[Finding]:
    """The places that would stay as open as they were."""
    names = names_of(s.facts)
    new = new_texts(given)
    out = []
    for a in given:
        stands = {x["place"] for x in a["stands"]}
        for p in [p for q in a["questions"] if q in items for p in items[q].places]:
            changed, text = _text_of(p, new)
            if p.at == "name":
                rec = s.records.get(p.subject) or {}
                if not changed and not (rec.get("label") or standard(s.facts, p.subject)):
                    out.append(Finding("no_name", p.subject, "a label edit: it has only a tool's "
                                       "name"))  # fmt: skip
                continue
            blank = p.at.startswith("overview:identification.")
            if not blank and p.kind not in ("text", "page", "finding"):
                continue
            if p.id in stands:
                continue
            if not changed or (text and _flat(names.text(p.text)) in _flat(names.text(str(text)))):
                out.append(Finding("left_open", p.line(), f"{names.text(p.text)[:140]!r} still "
                                   "stands there: change it, or say in `stands` (place "
                                   f"{p.id}) why it is right"))  # fmt: skip
    return out


def _said(s: Scene, given: list[dict[str, Any]], known_at: Callable[[str], Any]) -> list[Finding]:
    """The words of the new texts: no new doubt, no word of the tool, an address that exists."""
    out: list[Finding] = []
    names = names_of(s.facts)
    rows: list[tuple[str, str]] = []
    for a in given:
        rows += [(f"terms {t['term']}", t["definition"]) for t in a["terms"]]
        rows.append((f"answer to {a['questions'][0]}", a["answer"]))
        for x in a["texts"]:
            was = known_at(x["at"])
            if was is None:
                out.append(Finding("unknown_place", x["at"], "no text has this address: take it "
                                   "from the packet's square brackets"))  # fmt: skip
                continue
            if x["value"]:
                rows.append((x["at"], x["value"]))
                out += _doubt(names, x["at"], x["value"], was)
        for e in a["edits"]:
            if e["value"] and e["field"] in ("purpose", "header", "comment", "block"):
                rec = s.records.get(e["subject"]) or {}
                f = e["field"]
                was = (rec.get(rewrite.KEYED[f]) or {}).get(e["at"]) if f in rewrite.KEYED \
                    else rec.get(f)  # fmt: skip
                out += _doubt(names, f"{e['subject']} {f}", e["value"], was)
    return out + [f for f in docs.prose(rows, s.ws, s.facts) if f.code != "stale_name"]


def _doubt(names: Any, at: str, text: str, was: Any) -> list[Finding]:
    old = {_flat(names.text(x)) for x in hedged(str(was or ""))}
    return [Finding("new_doubt", at, f"{x!r} leaves something open: every question has an end now")
            for x in hedged(text) if _flat(names.text(x)) not in old]  # fmt: skip


def check(s: Scene, items: list[Item], new: list[dict[str, Any]], before: list[dict[str, Any]],
          store: Store, known_at: Callable[[str], Any]) -> list[Finding]:  # fmt: skip
    """Every free finding on `new` answers beside those given `before` (questions of theirs answered
    again are taken out of them by the caller)."""
    out: list[Finding] = []
    by = {i.id: i for i in items}
    looks = look.known(s.ws, store)
    seen_ids: set[str] = set()
    for a in new:
        p = f"answer to {a['questions'][0]}" if a["questions"] else "answer"
        if not a["questions"]:
            out.append(Finding("schema", p, "name the questions it answers"))
            continue
        for q in a["questions"]:
            if q not in by:
                out.append(Finding("unknown_question", p, f"{q!r} is no question of the packet"))
            if q in seen_ids:
                out.append(Finding("twice", p, f"{q} is answered twice"))
            seen_ids.add(q)
        mine = [by[q] for q in a["questions"] if q in by]
        out += _end(a, mine, p) + _proof(s, a, p, looks) + _queries(s, a, p)
        if any(seen(i) for i in mine):
            out += _look_first(a, p)
        ids = {x.id for i in mine for x in i.places}
        for x in a["stands"]:
            if x["place"] not in ids:
                out.append(Finding("unknown_place", p, f"{x['place']!r} is no place of these "
                                   "questions"))  # fmt: skip
    if out:
        return out
    every = [*before, *new]
    return [*_once(every), *_edits(s, every), *_said(s, new, known_at), *left_open(s, by, new)]

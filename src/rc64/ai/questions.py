"""Every question a program's records leave open, each once.

`collect` reads the program as it stands below the answers (`Scene.records`): the questions of each
subject's current answer, the overview's, architecture's, pokes' and bug hunt's, blank parts of the
identification, the tools' unknowns a reader would ask about, and each sentence of a shown text with
`???` or a hedge. The same question asked in several places is one `Item` with its `Place`s; what a
later record answers itself is `closed`. No model calls, nothing written.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from rc64.ai import bug_packet, bugs, docs_packet, findings
from rc64.ai.rewrite_select import Scene, addr_key
from rc64.semantics import layers, tables
from rc64.semantics.shown import names_of

SETTLED, GUESS = "settled", "best_guess"
LIKELY = re.compile(r"\bmost likely\b", re.IGNORECASE)
HEDGE = re.compile(
    r"\?\?\?|\b(?:probably|presumably|possibly|perhaps|apparently|maybe|seems?|seemed|appears? to|"
    r"looks? like|look as if|may be|may have|might|could be|(?<!most )likely|"
    r"not (?:yet |been )?(?:known|clear|settled|confirmed|identified|certain|sure|understood)|"
    r"unknown|unclear|unsure|uncertain|unsettled|unconfirmed|unidentified|undetermined|"
    r"(?:was|were) not (?:seen|shown|checked|found|read here)|suggests?)\b",
    re.IGNORECASE,
)
SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
TEXTS = ("header", "purpose", "section_header")
EARLY = ("overview", "architecture", "brief")  # the early readings the answers bring up to date
# the tools' unknowns that are about the program; the others are limits of the tools
OF_PROGRAM = ("raster_line", "unreferenced_island", "register_value", "boot_run_needed")
STOP = frozenset(
    (
        "the",
        "a",
        "an",
        "is",
        "are",
        "was",
        "were",
        "be",
        "do",
        "does",
        "did",
        "of",
        "to",
        "in",
        "on",
        "at",
        "it",
        "its",
        "this",
        "that",
        "these",
        "those",
        "and",
        "or",
        "for",
        "by",
        "with",
        "as",
        "from",
        "here",
        "there",
        "really",
        "exactly",
    )
)
NEGATIONS = frozenset(("not", "never", "no", "none", "without"))
SKIP = frozenset(
    (
        "history",
        "cites",
        "answer_key",
        "prompt_version",
        "written",
        "status",
        "written_for",
        "rests_on",
        "kb",
        "kb_layer",
        "routines",
        "routine",
        "handler",
        "handlers",
        "machine",
        "renames",
        "resolved",
        "resolve",
        "section",
        "basis",
        "version",
        "kind",
        "open_questions",
        "alternatives",
        "value",
        "not",
        "name",
        "cite",
        "conflicts",
        "answered",
    )
)


@dataclass
class Place:
    id: str
    kind: str  # question, text, page, finding, unknown
    subject: str  # a key, or `program`
    at: str  # the field, `field:$XXXX`, or the page's path
    text: str
    cites: list[str] = field(default_factory=list)

    def line(self) -> str:
        return f"{self.subject} {self.at}".strip()


@dataclass
class Item:
    id: str
    text: str
    places: list[Place]

    @property
    def asked(self) -> bool:
        """A question somebody asked (else a sentence that leaves something open)."""
        return any(p.kind in ("question", "unknown") for p in self.places)

    @property
    def on_code(self) -> bool:
        """About a place in the program, not about its history or its makers."""
        return any("$" in p.subject or p.kind == "unknown"
                   or any("$" in c for c in p.cites) for p in self.places)  # fmt: skip


def _id(kind: str, *parts: str) -> str:
    return f"{kind}:" + hashlib.sha256("\0".join(parts).encode()).hexdigest()[:8]


def key_of(subject: str) -> str:
    """A pass's name for a subject as the records' key."""
    return subject.replace("cell:", "v:").replace("data:", "d:")


def sentences(text: str) -> list[str]:
    return [x.strip(" -\t") for x in SENTENCE.split(text) if x.strip(" -\t")]


def hedged(text: str) -> list[str]:
    """The sentences of `text` that leave something open ("most likely" is an answer)."""
    return [x for x in sentences(text) if HEDGE.search(x)]


# ---- where questions stand ----------------------------------------------------------------------


def record_texts(rec: dict[str, Any]) -> Iterator[tuple[str, str]]:
    """(place, text) of each text of a record a reader sees."""
    for f in TEXTS:
        if isinstance(rec.get(f), str):
            yield f, rec[f]
    for f, held in (("comment", "comments"), ("block", "blocks")):
        for a, t in sorted((rec.get(held) or {}).items()):
            yield f"{f}:{a}", str(t)
    for i, w in enumerate(rec.get("web") or []):
        if w.get("purpose"):
            yield f"use:{i}", str(w["purpose"])


def page_texts(x: Any, path: str) -> Iterator[tuple[str, str]]:
    """(path, text) of each text of an early page's record: `sketch.phases[1].claim`."""
    if isinstance(x, dict):
        for k in sorted(x):
            if k not in SKIP:
                yield from page_texts(x[k], f"{path}.{k}" if path else k)
    elif isinstance(x, list):
        for i, v in enumerate(x):
            yield from page_texts(v, f"{path}[{i}]")
    elif isinstance(x, str) and x:
        yield path, x


def _asked(s: Scene) -> Iterator[Place]:
    for q in docs_packet.open_questions(s.ws, s.records, every=True):
        kind = str(q["kind"])
        if kind.endswith("_question") or kind == "unsettled_name":
            subj, text = str(q["subject"]), str(q["question"])
            yield Place(
                bug_packet.question_id(subj, text),
                "question",
                key_of(subj),
                "name" if kind == "unsettled_name" else "",
                text,
                list(q["cites"]),
            )


def _pages(s: Scene) -> Iterator[Place]:
    prog = s.records.get("_program") or {}
    for page in EARLY:
        rec = prog.get(page)
        if not isinstance(rec, dict):
            continue
        for path, t in page_texts(rec, ""):
            for x in hedged(t):
                yield Place(_id("hedge", page, path, x), "page", "program", f"{page}:{path}", x)
    ov = prog.get("overview") or {}
    arch = prog.get("architecture") or {}
    for page, rows in (("overview", (ov.get("sketch") or {}).get("open_questions")),
                       ("architecture", arch.get("open_questions")),
                       ("pokes", (prog.get("pokes") or {}).get("open_questions"))):  # fmt: skip
        for q in rows or []:
            yield Place(
                bug_packet.question_id(page, q["question"]),
                "question",
                "program",
                f"{page}:open_questions",
                str(q["question"]),
                list(q.get("cites") or []),
            )
    ident = ov.get("identification") or {}
    for f in ("title", "author", "publisher", "year"):
        if ident and not ident.get(f):
            yield Place(_id("question", "overview", f), "question", "program",
                        f"overview:identification.{f}", f"What is the program's {f}?")  # fmt: skip


def _others(s: Scene) -> Iterator[Place]:
    for rid, rec in sorted(bugs.records(s.records).items()):
        for q in rec.get("open_questions") or []:
            yield Place(bug_packet.question_id(rid, q["question"]), "question", rid, "",
                        str(q["question"]), list(q.get("cites") or []))  # fmt: skip
    for c, r in sorted(tables.contexts(s.records).items()):
        for f, t in sorted((r.get("file_header") or {}).items()):
            for x in hedged(str(t)):
                yield Place(_id("hedge", "file", c, f, x), "page", "program", f"file:{c}.{f}", x)
    for r in findings.current(s.ws.root, tables.apart(s.facts), today=False):
        if r.get("bug") or r.get("hunt"):
            continue
        for x in hedged(r["text"]):
            yield Place(_id("hedge", r["id"], x), "finding", key_of(r["subject"]), r["id"], x,
                        list(r["cites"]))  # fmt: skip
    for u in s.ws.read_unknowns():
        if u.get("kind") in OF_PROGRAM:
            yield Place(
                _id("question", str(u["id"])),
                "unknown",
                "program",
                str(u.get("where") or ""),
                str(u.get("why") or u["kind"]),
                [str(u["id"])],
            )


def _texts(s: Scene) -> Iterator[Place]:
    joined = {tables.key(t): t for t in tables.of(s.records)}
    held = {k: r for k, r in s.records.items() if k[1:2] == ":" and isinstance(r, dict)}
    for k in sorted({*held, *joined}, key=addr_key):
        if k not in s.home or not s.shown(k):
            continue
        for at, t in record_texts(joined.get(k) or held[k]):
            for x in hedged(t):
                yield Place(_id("hedge", k, at, x), "text", k, at, x)


def places(s: Scene) -> list[Place]:
    out: dict[str, Place] = {}
    for p in [*_pages(s), *_asked(s), *_others(s), *_texts(s)]:
        out.setdefault(p.id, p)
    return list(out.values())


# ---- one question, several places ---------------------------------------------------------------


def words(text: str) -> frozenset[str]:
    """What the question asks, as words: the first sentence with a question mark, else the first."""
    said = sentences(text)
    head = next((x for x in said if x.endswith("?")), said[0] if said else "")
    got = re.findall(r"\$?[a-z0-9_]+", head.lower())
    return frozenset(w for w in got if w not in STOP)


def same(a: frozenset[str], b: frozenset[str]) -> bool:
    """One's words hold all of the other's and few more, with the same numbers and negation."""
    small, big = sorted((a, b), key=len)
    if len(small) < 3 or not small <= big or len(small) < 0.75 * len(big):
        return False
    return not any(w in NEGATIONS or re.search(r"\d", w) for w in big - small)


def collect(s: Scene) -> list[Item]:
    """The questions, those of the whole program first, then by address."""
    names = names_of(s.facts)
    items: list[Item] = []
    keys: list[tuple[bool, frozenset[str]]] = []
    for p in places(s):
        text = names.text(p.text)
        asks = p.kind in ("question", "unknown")
        w = words(text)
        n = next(
            (
                i
                for i, (q, k) in enumerate(keys)
                if q == asks and (items[i].text == text or (asks and same(k, w)))
            ),
            None,
        )
        if n is None:
            items.append(Item(p.id, text, [p]))
            keys.append((asks, w))
        else:
            items[n].places.append(p)
    return sorted(items, key=lambda i: (addr_key(i.places[0].subject)
                                        if "$" in i.places[0].subject else (-1, ""),
                                        not i.asked))  # fmt: skip


# ---- what a record answers already --------------------------------------------------------------


def closed(s: Scene, items: list[Item]) -> dict[str, dict[str, Any]]:
    """Item id -> the answer a later record gives to that very question, with its cites."""
    hunt = {q["question"]: (rid, q) for rid, rec in bugs.records(s.records).items()
            for q in rec.get("settled") or []}  # fmt: skip
    pokes = {str(p["id"]): (p.get("test") or {}).get("verdict") for p in
             ((s.records.get("_program") or {}).get("pokes") or {}).get("pokes") or []}  # fmt: skip
    ids = s.facts.by_id()
    out = {}
    for it in items:
        got = next((g for p in it.places if (g := _closes(s, p, hunt, pokes, ids))), None)
        if got is not None:
            out[it.id] = {"end": SETTLED, "how": "record", **got}
    return out


def standard(facts: Any, subject: str) -> str | None:
    """The name the C64's own documents give the place (`D6510`, `CINV`): no answer has to."""
    lab = facts.by_id().get(f"label:{subject[2:]}")
    return str(lab.data["name"]) if lab is not None and lab.data.get("tier") == "kb" else None


def _closes(s: Scene, p: Place, hunt: dict[str, Any], pokes: dict[str, Any],
            ids: dict[str, Any]) -> dict[str, Any] | None:  # fmt: skip
    if p.id in hunt:
        rid, q = hunt[p.id]
        if any(c in ids and not c.startswith(("r:", "d:", "u:", "c:")) for c in q["cites"]):
            return {"answer": q["answer"], "cites": q["cites"], "record": f"bugs:{rid}"}
    rec = s.records.get(p.subject) or {}
    if p.at == "name" and rec.get("label") and rec.get("purpose"):
        return {"answer": f"{rec['label']}: {rec['purpose']}", "cites": [p.subject],
                "record": p.subject}  # fmt: skip
    if p.at == "name" and (std := standard(s.facts, p.subject)):
        return {"answer": f"It keeps its standard name, {std}.", "cites": [p.subject],
                "record": p.subject}  # fmt: skip
    if p.at.startswith("pokes:"):
        named = [i for i in pokes if re.search(rf"\b{re.escape(i)}\b", p.text)]
        if named and all(pokes[i] == "confirmed" for i in named):
            return {"answer": f"The tests of {', '.join(named)} have been confirmed since.",
                    "cites": [f"poke:{i}" for i in named], "record": "pokes"}  # fmt: skip
    if p.kind == "unknown" and "unreferenced_island" in p.cites[0]:
        k = next((f"{x}:{p.at}" for x in "cdur" if (s.records.get(f"{x}:{p.at}") or {}).get(
            "purpose")), None)  # fmt: skip
        if k is not None and not hedged(str(s.records[k]["purpose"])):
            return {"answer": s.records[k]["purpose"], "cites": [k], "record": k}
    return None


# ---- the answers there are ----------------------------------------------------------------------


def answered(sem: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Item id -> its answer, as written (`_program.answers.questions`)."""
    got = ((sem.get("_program") or {}).get(layers.ANSWERS) or {}).get("questions")
    return got if isinstance(got, dict) else {}


def written(sem: dict[str, Any]) -> bool:
    """The questions of the program have been answered: nothing after it may leave one open."""
    return layers.answered(sem)


def ended_places(sem: dict[str, Any]) -> set[str]:
    """Every place id whose question has an end."""
    return {p for q in answered(sem).values() for p in q["places"]}


def answer_lines(sem: dict[str, Any], only: str | None = None) -> list[str]:
    """The answers as a later packet shows them (`only`: those of one subject)."""
    rows = []
    for q in answered(sem).values():
        if only is not None and only not in q["subjects"]:
            continue
        end = 'a best guess: say "most likely"' if q["end"] == GUESS else "settled"
        cites = ", ".join(q.get("cites") or []) or "-"
        rows.append(f"- {', '.join(q['subjects'])}: {q['question']} ANSWER ({end}): "
                    f"{q['answer']} [{cites}]")  # fmt: skip
    return rows


ANSWER_HEAD = ("## questions and their answers (every question of the program has one; leave none "
               "open, and word a best guess with \"most likely\")")  # fmt: skip


def refuse_open(sem: dict[str, Any], rows: Any, path: str) -> list[Any]:
    """Findings on an answer of a later pass that leaves a question open."""
    from rc64.ai.overview import Finding  # noqa: PLC0415

    if not rows or not written(sem):
        return []
    return [Finding("open_question", path, "every question of this program has an answer: use it, "
                    "or say what is most likely and leave this list empty")]  # fmt: skip

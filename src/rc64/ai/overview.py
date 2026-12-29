"""The overview answer: its schema and the free checks run before any second model call.

An answer is `{identification, terms, sketch}`. Every claim cites fact ids; identification rests
on the program's own decoded strings and profile pictures; terms come from the program's words
and round-trip through the `TERMINOLOGY.md` parser `rc64 style` uses. Each problem is a finding
with a code and the path it is at; an answer with any finding is refused.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from rc64.ai.overview_packet import alternate
from rc64.facts import Facts
from rc64.style import terms as style_terms

STATUSES = ("identified", "guess", "unidentified")
KINDS = ("game", "demo", "intro", "utility", "loader", "music", "tool", "other")
TEXT_PREFIX = "text_value:"
PICTURE_PREFIX = "run_picture:"
SEED_MARKER = "<!-- rc64 ai overview: seeded"
TERM_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9 '\-]*$")

S, SN = "str", "str?"
CITES = ["str"]
CLAIM = {"claim": S, "cites": CITES}
SCHEMA: dict[str, Any] = {
    "identification": {
        "status": ("enum", STATUSES),
        "title": SN,
        "author": SN,
        "publisher": SN,
        "year": SN,
        "kind": ("enum?", KINDS),
        "evidence": [CLAIM],
        "alternatives": [S],
        "note": S,
    },
    "terms": [{"term": S, "definition": S, "not": [S], "cites": CITES}],
    "sketch": {
        "summary": S,
        "main_loop": ("obj?", CLAIM),
        "phases": [{"name": S, "claim": S, "cites": CITES}],
        "irq_map": [{"handler": S, "phases": [S], "claim": S, "cites": CITES}],
        "subsystems": [{"name": S, "claim": S, "routines": [S], "cites": CITES}],
        "open_questions": [{"question": S, "cites": CITES}],
    },
}


@dataclass(frozen=True)
class Finding:
    code: str
    path: str
    detail: str

    def text(self) -> str:
        return f"{self.code} at {self.path}: {self.detail}"


# ---- schema ------------------------------------------------------------------------------------


def schema_findings(  # noqa: PLR0911, PLR0912
    v: Any, spec: Any, path: str, out: list[Finding]
) -> None:
    """Append a `schema` finding for every place `v` breaks `spec` (also used by research)."""
    if spec == S:
        if not isinstance(v, str) or not v.strip():
            out.append(Finding("schema", path, "a non-empty string"))
        return
    if spec == SN:
        if v is not None and (not isinstance(v, str) or not v.strip()):
            out.append(Finding("schema", path, "a non-empty string or null"))
        return
    if spec == "int?":
        if v is not None and (not isinstance(v, int) or isinstance(v, bool)):
            out.append(Finding("schema", path, "a whole number or null"))
        return
    if isinstance(spec, tuple):
        tag, arg = spec
        if tag in ("enum", "enum?"):
            if v is None and tag == "enum?":
                return
            if v not in arg:
                out.append(Finding("schema", path, f"one of {', '.join(arg)}"))
            return
        if tag == "obj?":
            if v is not None:
                schema_findings(v, arg, path, out)
            return
    if isinstance(spec, list):
        if not isinstance(v, list):
            out.append(Finding("schema", path, "a list"))
            return
        for i, x in enumerate(v):
            schema_findings(x, spec[0], f"{path}[{i}]", out)
        return
    if isinstance(spec, dict):
        if not isinstance(v, dict):
            out.append(Finding("schema", path or "answer", "an object"))
            return
        for k in v:
            if k not in spec:
                out.append(Finding("schema", _join(path, k), "a field the schema does not define"))
        for k, sub in spec.items():
            if k not in v:
                out.append(Finding("schema", _join(path, k), "missing"))
            else:
                schema_findings(v[k], sub, _join(path, k), out)


def _join(path: str, k: str) -> str:
    return f"{path}.{k}" if path else k


# ---- words -------------------------------------------------------------------------------------


def words(text: str) -> set[str]:
    return {w.lower() for w in re.findall(r"[A-Za-z]+", text)}


def _has(found: set[str], w: str) -> bool:
    return (
        w in found
        or f"{w}s" in found
        or f"{w}es" in found
        or (w.endswith("s") and w[:-1] in found)
        or (w.endswith("es") and w[:-2] in found)
    )


def contains(text_words: set[str], phrase: str) -> bool:
    want = words(phrase)
    return bool(want) and all(_has(text_words, w) for w in want)


def string_words(facts: Facts) -> dict[str, set[str]]:
    """The words of each text_value fact (its strings, and their ASCII reading of escapes)."""
    out: dict[str, set[str]] = {}
    for tv in facts.of("text_value"):
        got: set[str] = set()
        for s in tv.data.get("strings", []):
            t = s.get("text") or ""
            got |= words(t)
            alt = alternate(t)
            if alt:
                got |= words(alt)
        out[tv.id] = got
    return out


# ---- TERMINOLOGY.md ----------------------------------------------------------------------------


def _sentence(text: str) -> str:
    t = " ".join(text.split())
    return t if t.endswith((".", "!", "?")) else t + "."


def terminology_md(answer: dict[str, Any], version: int) -> str:
    """The seeded `TERMINOLOGY.md` (archon-c64's format plus `Not:` banned synonyms)."""
    ident = answer["identification"]
    title = ident.get("title") if ident.get("status") != "unidentified" else None
    head = f"# {title} Terminology" if title else "# Terminology"
    lines = [
        head,
        "",
        f"{SEED_MARKER} from the program's own words (version {version}, draft). The architect "
        "skill owns changes: another skill proposes a term as "
        "`new_term: <word>: <definition>`. -->",
        "",
        "The following terms are used in every label and comment. Each comes from the program's "
        "own text or screens; a banned synonym (`Not:`) is never used.",
        "",
    ]
    for t in answer["terms"]:
        item = f"- `{t['term'].strip()}`: {_sentence(t['definition'])}"
        if t["not"]:
            item += " Not: " + ", ".join(x.strip() for x in t["not"]) + "."
        lines.append(item)
    return "\n".join(lines) + "\n"


# ---- the checks ---------------------------------------------------------------------------------


def _claims(answer: dict[str, Any]) -> list[tuple[str, list[str], bool]]:
    """(path, cites, needs a citation) for every claim in the answer."""
    out: list[tuple[str, list[str], bool]] = []
    for i, e in enumerate(answer["identification"]["evidence"]):
        out.append((f"identification.evidence[{i}]", e["cites"], True))
    for i, t in enumerate(answer["terms"]):
        out.append((f"terms[{i}]", t["cites"], True))
    sk = answer["sketch"]
    if sk["main_loop"] is not None:
        out.append(("sketch.main_loop", sk["main_loop"]["cites"], True))
    for part in ("phases", "irq_map", "subsystems"):
        for i, x in enumerate(sk[part]):
            out.append((f"sketch.{part}[{i}]", x["cites"], True))
    for i, q in enumerate(sk["open_questions"]):
        out.append((f"sketch.open_questions[{i}]", q["cites"], False))
    return out


def _identification(  # noqa: PLR0912
    ident: dict[str, Any], texts: dict[str, set[str]], out: list[Finding]
) -> None:
    status, title = ident["status"], ident["title"]
    path = "identification"
    cites = [c for e in ident["evidence"] for c in e["cites"]]
    own = [c for c in cites if c.startswith((TEXT_PREFIX, PICTURE_PREFIX))]
    if status == "unidentified":
        if title is not None:
            out.append(Finding("title_unidentified", path, "an unidentified program has no title"))
        return
    if title is None:
        out.append(Finding("schema", f"{path}.title", f"a {status} needs a title"))
        return
    if not ident["evidence"]:
        out.append(Finding("no_text_evidence", path, f"a {status} needs evidence"))
        return
    if status != "identified":
        return
    if ident["alternatives"]:
        out.append(
            Finding("two_way_identified", path,
                    "another candidate is listed: record a guess, not an identification")
        )  # fmt: skip
    if not own:
        out.append(
            Finding("no_text_evidence", path,
                    "identified needs a cited decoded string or profile picture")
        )  # fmt: skip
        return
    shown = any(contains(texts.get(c, set()), title) for c in own if c.startswith(TEXT_PREFIX))
    if not shown and not any(c.startswith(PICTURE_PREFIX) for c in own):
        out.append(
            Finding("title_not_shown", path,
                    f"no cited string contains {title!r} and no picture is cited")
        )  # fmt: skip


def _terms(answer: dict[str, Any], texts: dict[str, set[str]], out: list[Finding]) -> None:
    names: dict[str, int] = {}
    for i, t in enumerate(answer["terms"]):
        path, name = f"terms[{i}]", t["term"].strip()
        if not TERM_NAME.match(name):
            out.append(Finding("bad_term", path, f"{name!r}: letters, digits, spaces, - and '"))
        if re.search(r"\bnot:", t["definition"], re.IGNORECASE) or "`" in t["definition"]:
            out.append(Finding("bad_term", path, "the definition holds `Not:` or a backquote"))
        if name.lower() in names:
            out.append(
                Finding("duplicate_term", path, f"{name!r} is also terms[{names[name.lower()]}]")
            )
        names.setdefault(name.lower(), i)
        text_cites = [c for c in t["cites"] if c.startswith(TEXT_PREFIX)]
        pics = [c for c in t["cites"] if c.startswith(PICTURE_PREFIX)]
        if not text_cites and not pics:
            out.append(Finding("term_no_source", path, "cite the string or picture it comes from"))
        elif (
            text_cites
            and not pics
            and not any(contains(texts.get(c, set()), name) for c in text_cites)
        ):
            out.append(Finding("term_not_in_text", path, f"no cited string says {name!r}"))
    for i, t in enumerate(answer["terms"]):
        for b in t["not"]:
            low = b.strip().lower()
            if low in names:
                out.append(Finding("banned_is_term", f"terms[{i}].not", f"{b!r} is a term"))
            if low in style_terms.ABBREVIATIONS:
                out.append(
                    Finding("banned_abbreviation", f"terms[{i}].not",
                            f"{b!r} is a house abbreviation")
                )  # fmt: skip
            if not re.fullmatch(r"[A-Za-z][A-Za-z '\-]*", b.strip()):
                out.append(Finding("bad_term", f"terms[{i}].not", f"{b!r} is not a word"))


def _roundtrip(answer: dict[str, Any], out: list[Finding]) -> None:
    parsed = style_terms.parse(terminology_md(answer, 1))
    got = [(t.name, sorted(x.lower() for x in t.banned)) for t in parsed]
    want = [
        (t["term"].strip(), sorted(x.strip().lower() for x in t["not"])) for t in answer["terms"]
    ]
    if got != want:
        out.append(
            Finding("terms_roundtrip", "terms",
                    f"TERMINOLOGY.md parses back to {got}, not {want}")
        )  # fmt: skip


def _sketch(sk: dict[str, Any], facts: Facts, out: list[Finding]) -> None:
    phases: dict[str, int] = {}
    for i, p in enumerate(sk["phases"]):
        n = p["name"].strip().lower()
        if n in phases:
            out.append(Finding("duplicate_phase", f"sketch.phases[{i}]", f"{p['name']!r} twice"))
        phases.setdefault(n, i)
    handlers = {r.id for r in facts.of("irq_handler")}
    routines = {r.id for r in facts.of("routine")}
    for i, m in enumerate(sk["irq_map"]):
        path = f"sketch.irq_map[{i}]"
        if m["handler"] not in handlers:
            out.append(
                Finding("not_a_handler", path,
                        f"{m['handler']!r} is not an irq_handler fact "
                        f"(one of {', '.join(sorted(handlers)) or 'none'})")
            )  # fmt: skip
        for ph in m["phases"]:
            if ph.strip().lower() not in phases:
                out.append(Finding("unknown_phase", path, f"{ph!r} is not a sketch phase"))
    for i, s in enumerate(sk["subsystems"]):
        for r in s["routines"]:
            if r not in routines:
                out.append(
                    Finding("not_a_routine", f"sketch.subsystems[{i}]", f"{r!r} is not a routine")
                )  # fmt: skip


def check(answer: Any, facts: Facts) -> list[Finding]:
    """Every finding on `answer` against the workspace's facts (empty: accepted)."""
    out: list[Finding] = []
    schema_findings(answer, SCHEMA, "", out)
    if out:
        return out
    ids = set(facts.by_id())
    for path, cites, needed in _claims(answer):
        if needed and not cites:
            out.append(Finding("no_cite", path, "every claim cites at least one fact id"))
        for c in cites:
            if c not in ids:
                out.append(Finding("unknown_cite", path, f"{c!r} is not a fact id"))
    texts = string_words(facts)
    _identification(answer["identification"], texts, out)
    _terms(answer, texts, out)
    if not any(f.code == "bad_term" for f in out):
        _roundtrip(answer, out)
    _sketch(answer["sketch"], facts, out)
    return out

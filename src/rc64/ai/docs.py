"""The doc-writer's answer: its schema and the free checks run before any write.

An answer is `{sections, bugs, open_questions}`. A section is a title, an optional intro and
claims; a claim is text, a kind (`behaviour`: what the program does when it runs, which a VICE
run can show; `structure`: how the code is laid out), its cites, and for a behaviour claim a
test (`claim_tests`) or the reason none can be written (`untested`). A claim may name a table
to print (`shows`: its address and byte count; rc64 prints the original bytes). The bugs doc
answers every bug finding of its packet in `bugs` (kept with a test or a reason, or dismissed
with the reason). Each fault is a finding; an answer with any finding is refused.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from rc64.ai import claim_tests, docs_code, docs_packet, findings, questions
from rc64.ai.overview import Finding, schema_findings
from rc64.analyze.util import parse_hex
from rc64.facts import Facts
from rc64.store.workspace import Workspace

S, SN = "str", "str?"
CLAIM: dict[str, Any] = {"text": S, "kind": ("enum", ("behaviour", "structure")), "cites": [S]}
OPTIONAL_CLAIM = ("test", "untested", "shows", "code")
BUG: dict[str, Any] = {
    "finding": SN, "verdict": ("enum", ("kept", "dismissed")), "title": S,
    "visible": ("enum?", ("yes", "no")), "what": S, "why": S, "where": [S], "cites": [S],
}  # fmt: skip
SCHEMA: dict[str, Any] = {
    "sections": [{"title": S, "intro": SN, "claims": [dict]}],
    "bugs": [dict],
    "open_questions": [{"question": S, "cites": [S]}],
}
TOOL_NAME = re.compile(r"\b(?:sub|lbl|dat|zp|u|unused|snd|irq)_[0-9a-fA-F]{2,4}\b")
TOOL_ID = re.compile(r"\b(?:r|v|d|l|u|ins|xref|cell_profile|cell|data|finding|poke|claim)"
                     r":\$?[0-9A-Za-z]")  # fmt: skip
TOOL_WORDS = re.compile(
    r"\b(?:packets?|rc64|findings|(?:an?|the|this|that|each) finding|fact ids?|"
    r"answer store|semantics|the computed ABI|cites?|the overview|the brief|tool names?)\b",
    re.I,
)
# what somebody had in mind: no code shows it
MIND = re.compile(
    r"\b(?:developers?|authors?|programmers?|coders?|designers?|he|she)\s+(?:\w+ly\s+)?"
    r"(?:thought|believed|wanted|felt|knew|intended|hoped|decided|planned|preferred|cared|liked)\b",
    re.I,
)
BAD_TEXT = re.compile(r"[\r\x00-\x08]|\n\s*#")
SHOWS_MAX = 256


def _strip(x: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    return {k: v for k, v in x.items() if k not in keys}


def schema(answer: Any, doc: str) -> list[Finding]:
    out: list[Finding] = []
    if not isinstance(answer, dict):
        return [Finding("schema", "answer", "an object")]
    top = copy.deepcopy(answer)
    if doc == "readme":  # (what the pages leave open and another line of them answers)
        rows = top.pop("settled", [])
        if not isinstance(rows, list):
            return [Finding("schema", "settled", "a list")]
        for i, row in enumerate(rows):
            schema_findings(row, {"open": S, "by": S, "text": SN}, f"settled[{i}]", out)
    claims, bugs = [], []
    for si, sec in enumerate(top.get("sections") or [] if isinstance(top.get("sections"), list)
                             else []):  # fmt: skip
        if isinstance(sec, dict) and isinstance(sec.get("claims"), list):
            claims += [(f"sections[{si}].claims[{ci}]", c) for ci, c in enumerate(sec["claims"])]
            sec["claims"] = []
    if isinstance(top.get("bugs"), list):
        bugs = [(f"bugs[{i}]", b) for i, b in enumerate(top["bugs"])]
        top["bugs"] = []
    schema_findings(top, {**SCHEMA, "sections": [{"title": S, "intro": SN, "claims": [S]}],
                          "bugs": [S]}, "", out)  # fmt: skip
    for path, c in claims:
        if not isinstance(c, dict):
            out.append(Finding("schema", path, "an object"))
            continue
        schema_findings(_strip(c, OPTIONAL_CLAIM), CLAIM, path, out)
    for path, b in bugs:
        if not isinstance(b, dict):
            out.append(Finding("schema", path, "an object"))
            continue
        schema_findings(_strip(b, ("test", "untested")), BUG, path, out)
    if bugs and doc != "bugs":
        out.append(Finding("schema", "bugs", "only the bugs doc answers bugs (leave it empty)"))
    return out


def claims_of(answer: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """(path, claim) for every claim and every bug (a bug is checked as a behaviour claim)."""
    out = []
    for si, sec in enumerate(answer.get("sections") or []):
        for ci, c in enumerate(sec.get("claims") or []):
            out.append((f"sections[{si}].claims[{ci}]", c))
    for i, b in enumerate(answer.get("bugs") or []):
        out.append(
            (
                f"bugs[{i}]",
                {
                    **b,
                    "text": f"{b['title']}. {b['what']} {b['why']}",
                    "kind": "behaviour" if b["verdict"] == "kept" else "structure",
                },
            )
        )
    return out


class Sources:
    """What a doc's cites may name."""

    def __init__(self, ws: Workspace, facts: Facts, doc: str) -> None:
        sem = facts.semantics
        prog = docs_packet.program(sem)
        self.ids = set(facts.by_id())
        self.keys = {k for k, v in sem.items() if not k.startswith("_") and isinstance(v, dict)}
        self.unknowns = {str(u.get("id")) for u in ws.read_unknowns() if u.get("id")}
        self.rows = findings.current(ws.root, facts)
        self.findings = {r["id"]: r for r in self.rows}
        rs = prog.get("research")
        self.leads = len(rs.get("items") or []) if isinstance(rs, dict) else 0
        pk = prog.get("pokes")
        self.pokes = {str(p.get("id")) for p in (pk.get("pokes") or [] if isinstance(pk, dict)
                                                 else [])}  # fmt: skip
        named = ("overview", "architecture", "brief")
        self.named = {n for n in named if isinstance(prog.get(n), dict)}
        self.terms = bool(_terms(ws))
        self.claims = set()
        if doc == "readme":
            for d in (prog.get("docs") or {}).values():
                if isinstance(d, dict):
                    self.claims |= {c["id"] for c in written(d)}
        self.scripts = docs_packet.scripts(ws)
        self.bug_ids = [r["id"] for r in self.rows if r["kind"] == "bug"]

    def ok(self, c: str) -> bool:
        if c in self.ids or c in self.keys or c in self.unknowns or c in self.named:
            return True
        if c == "terminology":
            return self.terms
        if c.startswith("kb:") and len(c) > 3:
            return True
        m = re.fullmatch(r"(research|finding|poke|claim):(.+)", c)
        if m is None:
            return False
        k, v = m.groups()
        if k == "research":
            return v.isdigit() and int(v) < self.leads
        if k == "finding":
            return c in self.findings
        if k == "poke":
            return v in self.pokes
        return v in self.claims


def _terms(ws: Workspace) -> list[Any]:
    from rc64.ai.brief import terms_of  # noqa: PLC0415

    return terms_of(ws)


def written(rec: dict[str, Any]) -> list[dict[str, Any]]:
    """Every claim and kept bug a written doc record shows."""
    out = [c for s in rec.get("sections") or [] for c in s.get("claims") or []]
    return out + [b for b in rec.get("bugs") or [] if b.get("verdict") == "kept"]


def texts(answer: dict[str, Any]) -> list[tuple[str, str]]:
    out = []
    for si, sec in enumerate(answer.get("sections") or []):
        out.append((f"sections[{si}].title", sec["title"]))
        if sec.get("intro"):
            out.append((f"sections[{si}].intro", sec["intro"]))
        for ci, c in enumerate(sec.get("claims") or []):
            out.append((f"sections[{si}].claims[{ci}].text", c["text"]))
            if c.get("untested"):
                out.append((f"sections[{si}].claims[{ci}].untested", str(c["untested"])))
    for i, b in enumerate(answer.get("bugs") or []):
        for k in ("title", "what", "why"):
            out.append((f"bugs[{i}].{k}", b[k]))
    for i, q in enumerate(answer.get("open_questions") or []):
        out.append((f"open_questions[{i}].question", q["question"]))
    for i, q in enumerate(answer.get("settled") or []):
        if q.get("text"):
            out.append((f"settled[{i}].text", q["text"]))
    return out


def _shows(c: dict[str, Any], facts: Facts, path: str, out: list[Finding]) -> None:
    sh = c.get("shows")
    if sh is None:
        return
    try:
        a, n = parse_hex(str(sh["addr"])), int(sh["count"])
    except (KeyError, TypeError, ValueError):
        out.append(Finding("schema", f"{path}.shows", '`{addr: "$XXXX", count: N}`'))
        return
    if not 1 <= n <= SHOWS_MAX:
        out.append(Finding("schema", f"{path}.shows", f"count from 1 to {SHOWS_MAX}"))
    elif not all(facts.image.loaded(a + i) for i in range(n)):
        out.append(Finding("not_loaded", f"{path}.shows", f"${a:04X}+{n} is not all in the "
                           "program's image"))  # fmt: skip


def _excerpts(answer: dict[str, Any], ws: Workspace, facts: Facts, doc: str) -> list[Finding]:
    """The lines of source the claims ask for can be shown, and the page about what is interesting
    tells its tricks with them."""
    files = docs_code.source(ws.root)
    asked = [(path, c) for path, c in claims_of(answer) if c.get("code") is not None]
    out = [Finding("code", f"{path}.code", why) for path, c in asked
           if (why := docs_code.problem(c, facts, files))]  # fmt: skip
    least = docs_code.LEAST if len(facts.of("routine")) >= docs_code.SMALL else 0
    if doc == "interesting" and len(asked) < least:
        out.append(Finding("no_code", "sections", f"{len(asked)} of the tricks show their code: at "
                           f"least {least} do (`code`), the best ones first"))  # fmt: skip
    return out


def _settled(rows: list[dict[str, Any]], sem: dict[str, Any]) -> list[Finding]:
    """An open question or claim is closed only by a claim a VICE run confirmed or the code
    itself shows."""
    out = []
    asked, claims = docs_packet.page_questions(sem), {}
    for rec in (docs_packet.program(sem).get("docs") or {}).values():
        claims.update({f"claim:{c['id']}": c for c in written(rec) if not c.get("dropped")})
    for i, row in enumerate(rows):
        path, by = f"settled[{i}]", claims.get(row["by"])
        if row["open"] not in asked and row["open"] not in claims or row["open"] == row["by"]:
            out.append(Finding("unknown_cite", path, f"{row['open']!r} is no question or claim of "
                               "the pages"))  # fmt: skip
        if by is None:
            out.append(Finding("unknown_cite", path, f"{row['by']!r} is no claim of the pages"))
        elif by.get("label") == "Conclusion":
            out.append(Finding("not_shown", path, f"{row['by']} is itself only a conclusion: it "
                               "settles nothing"))  # fmt: skip
        if row["open"].startswith("claim:") and not str(row.get("text") or "").strip():
            out.append(Finding("schema", path, "give the claim's whole text again with the "
                               "answer in it (`text`)"))  # fmt: skip
    return out


def _minds(answer: dict[str, Any]) -> list[Finding]:
    """Claims that say what the developer had in mind with no published words to show it."""
    return [Finding("mind", path, f"{m.group(0)!r}: say what the code does; a motive needs the "
                    "developer's published words (`research:N`)")
            for path, c in claims_of(answer) if (m := MIND.search(c["text"]))
            and not any(x.startswith("research:") for x in c["cites"])]  # fmt: skip


def prose(rows: list[tuple[str, str]], ws: Workspace, facts: Facts) -> list[Finding]:
    """What is wrong with the words of an answer (path, text): tool names, ids and words, names
    that name nothing now, words the house style bans."""
    from rc64.semantics.shown import names_of  # noqa: PLC0415
    from rc64.style import terms as style_terms  # noqa: PLC0415

    out: list[Finding] = []
    names = names_of(facts)
    vocab = style_terms.Terms(_terms(ws), frozenset())
    for path, t in rows:
        if BAD_TEXT.search(t):
            out.append(Finding("markup", path, "no headings or control characters in text"))
        for m in TOOL_NAME.finditer(t):
            out.append(Finding("tool_name", path, f"{m.group(0)!r}: write what it is, or its "
                               "address"))  # fmt: skip
        for m in TOOL_ID.finditer(t):
            out.append(Finding("tool_id", path, f"{m.group(0)!r}: ids belong in cites; write "
                               "the name or the address"))  # fmt: skip
        for m in TOOL_WORDS.finditer(t):
            out.append(Finding("tool_word", path, f"{m.group(0)!r}: the docs are for a reader "
                               "of the program, not of the reverse"))  # fmt: skip
        for w in names.stale(t):
            out.append(Finding("stale_name", path, f"{w!r} names nothing now"))
        for code, detail in vocab.prose(t):
            out.append(Finding(code, path, detail))
    return out


def check(answer: Any, ws: Workspace, facts: Facts, doc: str) -> list[Finding]:  # noqa: PLR0912
    """Every finding on a doc answer (empty: accepted)."""
    out = schema(answer, doc)
    if out:
        return out
    src = Sources(ws, facts, doc)
    for path, c in claims_of(answer):
        if not c["cites"]:
            out.append(Finding("no_cite", path, "every claim cites its sources"))
        for x in c["cites"]:
            if not src.ok(x):
                out.append(Finding("unknown_cite", path, f"{x!r} is not an id the packet holds"))
        test, why = c.get("test"), str(c.get("untested") or "").strip()
        if c["kind"] == "behaviour" and test is None and not why:
            out.append(Finding("untested", path, "a behaviour claim has a test or the reason "
                               "no test can show it (`untested`)"))  # fmt: skip
        if test is not None:
            out += [
                Finding("test", f"{path}.test", p) for p in claim_tests.problems(test, src.scripts)
            ]
        _shows(c, facts, path, out)
        if doc == "readme" and not any(x.startswith(("claim:", "overview")) for x in c["cites"]):
            out.append(Finding("readme_cite", path, "a readme line cites the claims it sums up"))
    for i, q in enumerate(answer["open_questions"]):
        for x in q["cites"]:
            if not src.ok(x):
                out.append(Finding("unknown_cite", f"open_questions[{i}]",
                                   f"{x!r} is not an id the packet holds"))  # fmt: skip
    out += questions.refuse_open(facts.semantics, answer["open_questions"], "open_questions")
    out += prose(texts(answer), ws, facts)
    if doc == "interesting" and not (
        answer["sections"] and answer["sections"][0]["title"] == docs_packet.DEVELOPER
        and answer["sections"][0]["claims"]
    ):  # fmt: skip
        out.append(Finding("developer", "sections[0]", f"the page opens with the section "
                           f"{docs_packet.DEVELOPER!r}"))  # fmt: skip
    out += _excerpts(answer, ws, facts, doc)
    if doc == "interesting":
        out += _minds(answer)
    if doc == "readme":
        out += _settled(answer.get("settled") or [], facts.semantics)
    if doc == "bugs":
        got = {b["finding"] for b in answer["bugs"] if b.get("finding")}
        for fid in src.bug_ids:
            if fid not in got:
                out.append(
                    Finding(
                        "bug_left_out",
                        "bugs",
                        f"{fid} ({src.findings[fid]['name']}: "
                        f"{src.findings[fid]['text'][:80]}) is not answered",
                    )
                )
        for i, b in enumerate(answer["bugs"]):
            if b.get("finding") and b["finding"] not in src.findings:
                out.append(Finding("unknown_cite", f"bugs[{i}].finding", f"{b['finding']!r} "
                                   "is not a bug finding of the packet"))  # fmt: skip
            if b["verdict"] == "kept" and not b["where"]:
                out.append(Finding("schema", f"bugs[{i}].where", "a kept bug says where"))
            if b["verdict"] == "kept" and b.get("visible") is None:
                out.append(Finding("schema", f"bugs[{i}].visible", "would a player see it"))
    elif not any(sec["claims"] for sec in answer["sections"]):
        out.append(Finding("schema", "sections", "a doc holds claims"))
    return out

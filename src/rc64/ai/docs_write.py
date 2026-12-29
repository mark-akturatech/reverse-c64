"""The written docs: `_program.docs` and the files.

`write` stores a checked doc answer as `_program.docs[doc]` (versioned, with history), each
claim and kept bug with a stable id, and writes the doc's file. `apply_results` takes the claim
tests' verdicts (`claim_tests.result`) into the record: rc64, not the model, labels each claim:
`Observed` (a confirmed natural test, or an observed record cited), `Observed, forced`
(confirmed only with overrides), `Code` (every cite a derived fact) or `Conclusion`. A claim
refuted in its first answer on a packet sets the fix round (`fix`: the next packet carries the
runs); one refuted again is dropped from the body and listed under "Still open" with its run.

Files are rendered from the record with today's names (`semantics.shown`), so a later rename
regenerates them with no model call. Addresses are the original program's, said once per page.
No tool name or rc64 id is printed: cites are shown as addresses and names.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from rc64.ai import bug_packet, claim_tests, docs_packet, findings, questions
from rc64.ai.answers import now
from rc64.analyze.util import parse_hex
from rc64.facts import Facts
from rc64.semantics import rewritten
from rc64.semantics.lock import locked
from rc64.semantics.lock import write as write_semantics
from rc64.store.workspace import Workspace
from rc64.style import wording

DRAFTS = ("r:", "v:", "d:", "l:", "u:")
ADDRESS = re.compile(r"\$([0-9A-Fa-f]{4})")
ORIGINAL = "All addresses are the original program's."


class DocsError(RuntimeError):
    def __init__(self, msg: str, found: list[Any]) -> None:
        super().__init__(msg)
        self.findings = found


def docs_dir(ws: Workspace) -> Path:
    return ws.root / "docs"


def path_of(ws: Workspace, doc: str) -> Path:
    return docs_dir(ws) / docs_packet.FILES[doc]


def cid(doc: str, text: str) -> str:
    return f"{doc}-{hashlib.sha256(text.encode()).hexdigest()[:8]}"


def current(sem: dict[str, Any], doc: str) -> dict[str, Any] | None:
    rec = (docs_packet.program(sem).get("docs") or {}).get(doc)
    return rec if isinstance(rec, dict) else None


def _with_ids(doc: str, answer: dict[str, Any], prev: dict[str, Any] | None) -> dict[str, Any]:
    """The answer's claims and bugs with ids, each keeping the test result its earlier record
    held for the same test (a carried or rewritten answer keeps its stored runs)."""
    old: dict[str, dict[str, Any]] = {}
    for c in _all(prev or {}):
        if c.get("test") is not None and c.get("result"):
            old[claim_tests.dumps(c["test"])] = c["result"]
    out = json.loads(json.dumps(answer))
    for c in _all(out):
        c["id"] = cid(doc, c.get("text") or c.get("title") or "")
        if c.get("test") is not None and claim_tests.dumps(c["test"]) in old:
            c["result"] = old[claim_tests.dumps(c["test"])]
    return dict(out)


def _all(rec: dict[str, Any]) -> list[dict[str, Any]]:
    return [c for s in rec.get("sections") or [] for c in s.get("claims") or []] + list(
        rec.get("bugs") or []
    )


def _said(rec: dict[str, Any]) -> list[str]:
    """What a page's claims say and how each is tested, to tell a carried answer from a new one."""
    return sorted(json.dumps([c["id"], c.get("test")], sort_keys=True) for c in _all(rec))


def write(ws: Workspace, facts: Facts, doc: str, answer: dict[str, Any], key: str,
          base_key: str) -> dict[str, Any]:  # fmt: skip
    """Store the checked answer as the doc's record and write its file."""
    from rc64.ai import docs  # noqa: PLC0415

    found = docs.check(answer, ws, facts, doc)
    if found:
        raise DocsError(f"{len(found)} finding(s): answer refused", found)
    with locked(ws):
        sem = ws.semantics()
        prog = dict(sem.get("_program") or {})
        all_docs = dict(prog.get("docs") or {})
        prev = all_docs.get(doc) if isinstance(all_docs.get(doc), dict) else None
        if prev is not None and prev.get("answer_key") == key:
            rec = dict(prev)  # (labelled again: the rules or the facts may have moved)
        else:
            history: list[dict[str, Any]] = []
            if prev is not None:
                history = [
                    *prev.get("history", []),
                    {k: prev.get(k) for k in ("version", "answer_key", "written")},
                ]
            body = _with_ids(doc, answer, prev)
            # (the answer the record holds, carried to a new packet: a fix round it had is spent)
            again = prev is not None and _said(prev) == _said(body)
            round_ = 2 if key != base_key else prev.get("round") if prev and again else 1
            rec = {
                "version": int((prev or {}).get("version", 0)) + 1, "status": "draft",
                **rewritten.on_final(facts), "prompt_version": docs_packet.PROMPT_VERSION,
                "answer_key": key,
                "base_key": base_key, "round": round_, "written": now(),
                "sections": body.get("sections") or [], "bugs": body.get("bugs") or [],
                "open_questions": body.get("open_questions") or [],
                **({"settled": body["settled"]} if body.get("settled") else {}),
                "fix": (prev or {}).get("fix"), "history": history,
            }  # fmt: skip
        _label_all(rec, facts)
        all_docs[doc] = rec
        prog["docs"] = all_docs
        sem["_program"] = prog
        write_semantics(ws, sem)
    now_facts = facts.with_semantics(ws.semantics())
    for d in docs_packet.DOCS if doc == "readme" else (doc,):  # (it closes the pages' questions)
        render(ws, now_facts, d)
    return rec


# ---- labels ------------------------------------------------------------------------------


def label(c: dict[str, Any], facts: Facts, rec: dict[str, Any] | None = None) -> str:
    res = c.get("result") or {}
    if res.get("verdict") == "confirmed":
        return "Observed, forced" if res.get("forced") else "Observed"
    by = facts.by_id()
    cites = [x for x in c.get("cites") or [] if not x.startswith("kb:")]
    if rec is not None and any(x.startswith("claim:") for x in cites):
        return _weakest(cites, rec)
    if any(x in by and by[x].authority == "observed" for x in cites):
        return "Observed"
    # (a routine, variable or data id names what the claim is about; the evidence is the rest)
    facts_cited = [x for x in cites if not x.startswith(DRAFTS)]
    if facts_cited and all(x in by and by[x].authority == "derived" for x in facts_cited):
        return "Code"
    return "Conclusion"


RANK = {"Observed": 3, "Observed, forced": 2, "Code": 1, "Conclusion": 0}


def _weakest(cites: list[str], docs_rec: dict[str, Any]) -> str:
    """A readme line's label: the weakest label of the claims it sums up."""
    got = [docs_rec[x.removeprefix("claim:")] for x in cites if x.startswith("claim:")
           and x.removeprefix("claim:") in docs_rec]  # fmt: skip
    return min(got, key=lambda v: RANK.get(v, 0)) if got else "Conclusion"


def _label_all(rec: dict[str, Any], facts: Facts) -> None:
    claims = {}
    for d in (docs_packet.program(facts.semantics).get("docs") or {}).values():
        if isinstance(d, dict):
            claims.update({c["id"]: c.get("label", "Conclusion") for c in _all(d)})
    for c in _all(rec):
        c["label"] = label(c, facts, claims)


def apply_results(ws: Workspace, facts: Facts, doc: str,
                  results: dict[str, dict[str, Any]]) -> dict[str, Any]:  # fmt: skip
    """Take test verdicts (claim id -> result) into the doc's record; set the fix round or drop
    claims refuted again; write the file."""
    with locked(ws):
        sem = ws.semantics()
        prog = dict(sem.get("_program") or {})
        all_docs = dict(prog.get("docs") or {})
        rec = dict(all_docs[doc])
        refuted = []
        for c in _all(rec):
            if c["id"] in results:
                c["result"] = results[c["id"]]
            res = c.get("result") or {}
            c.pop("dropped", None)
            if res.get("verdict") == "refuted" or res.get("empty"):
                if rec.get("round") == 2 and not res.get("empty"):
                    c["dropped"] = True
                refuted.append({"claim": c.get("text") or c.get("title"), "test": c["test"],
                                "verdict": res.get("reason"), "run": res.get("run"),
                                **{k: res[k] for k in ("watched",) if k in res}})  # fmt: skip
        if rec.get("round") == 1:
            rec["fix"] = {"base_key": rec["base_key"], "refuted": refuted} if refuted else None
        _label_all(rec, facts)
        all_docs[doc] = rec
        prog["docs"] = all_docs
        sem["_program"] = prog
        write_semantics(ws, sem)
    render(ws, facts.with_semantics(ws.semantics()), doc)
    return rec


# ---- rendering --------------------------------------------------------------------------------


class Shown:
    """Cites and prose as a reader sees them: today's names and original addresses."""

    def __init__(self, ws: Workspace, facts: Facts) -> None:
        from rc64.semantics.shown import names_of  # noqa: PLC0415

        self.ws, self.facts = ws, facts
        self.sem = facts.semantics
        self.names = names_of(facts)
        self.rows = {r["id"]: r for r in findings.current(ws.root, facts)}
        rs = docs_packet.program(self.sem).get("research") or {}
        self.research = rs.get("items") or [] if isinstance(rs, dict) else []

    def text(self, s: str) -> str:
        return self.names.text(s)

    def thing(self, key: str) -> str:
        rec = self.sem.get(key)
        addr = "$" + key.rsplit("$", 1)[-1][:4] if "$" in key else key
        if isinstance(rec, dict) and rec.get("label"):
            return f"`{rec['label']}` (`{addr}`)"
        return f"`{addr}`"

    def cites(self, cites: list[str]) -> str:
        """The places a claim rests on: names and addresses, the KB topics, research sources."""
        things: list[str] = []
        for c in cites:
            if c.startswith("finding:") and c in self.rows:
                things += [self.cite(x) for x in self.rows[c]["cites"]]
            else:
                things.append(self.cite(c))
        return ", ".join(dict.fromkeys(t for t in things if t))

    def cite(self, c: str) -> str:
        if c.startswith(DRAFTS):
            return self.thing(c)
        if c.startswith("cell_profile:"):
            return self.thing("v:" + c.split(":", 1)[1])
        if c.startswith("kb:topic:"):
            return f"the {c.removeprefix('kb:topic:').replace('-', ' ')} technique"
        if c.startswith("research:"):
            n = int(c.split(":", 1)[1])
            it = self.research[n] if n < len(self.research) else {}
            src = (it.get("sources") or [None])[0] if isinstance(it, dict) else None
            return f"published research ({src})" if src else "published research"
        if c.startswith("poke:"):
            return f"the cheat {c.removeprefix('poke:')} (CHEATS.md)"
        if c.startswith(("probe_result:", "run_picture:", "trace_")):
            return "a VICE run"
        if c in ("overview", "architecture", "brief", "terminology") or c.startswith(
                ("claim:", "unknown.")):  # fmt: skip
            return ""
        m = ADDRESS.search(c)
        return f"`${m.group(1).upper()}`" if m else ""


def _test_words(test: dict[str, Any]) -> str:
    ex = test["expect"]
    over = claim_tests.overrides(test)
    setup = (" with " + ", ".join(f"`{o['cell']}` set to `{o['value']}`" for o in over)
             if over else "")  # fmt: skip
    k = ex["kind"]
    want = {
        "value": f"`{ex.get('cell')}` holds `{ex.get('value')}`",
        "changes": f"`{ex.get('cell')}` changes ({ex.get('direction') or 'any'})",
        "steady": f"`{ex.get('cell')}` never changes",
        "reach": f"`{ex.get('addr')}` runs", "avoid": f"`{ex.get('addr')}` never runs",
        "write": f"`{ex.get('cell')}` is written by "
                 + ", ".join(f"`{s}`" for s in ex.get("sites") or []),
        "at": f"`{ex.get('cell')}` holds `{ex.get('value')}` when `{ex.get('addr')}` first runs",
        "jam": "the CPU jams" + (f" at `{ex['addr']}`" if ex.get("addr") else ""),
    }[k]  # fmt: skip
    state = " and ".join(f"`{g['cell']}` = `{g['value']}`" for g in test.get("given") or [])
    return (f"the `{test['script']}` input for {test['frames']} frames{setup}, expecting {want}"
            + (f" while {state}" if state else ""))  # fmt: skip


def evidence(c: dict[str, Any], sh: Shown) -> str:
    """The footnote of a claim: its label, its test and verdict, what it rests on."""
    lab = c.get("label") or "Conclusion"
    res = c.get("result") or {}
    where = sh.cites(c.get("cites") or [])
    parts = [f"**{lab}**."]
    if c.get("test") is not None:
        t = _test_words(c["test"])
        if str(res.get("reason") or "").startswith(claim_tests.NOT_RUN):
            parts.append(f"Not tested: no run on VICE could be finished ({t}).")
        elif res:
            parts.append(f"Tested on VICE with {t}: {res.get('verdict')} "
                         f"({sh.text(str(res.get('reason')))}).")  # fmt: skip
        else:
            parts.append(f"Test on VICE not run yet: {t}.")
    elif c.get("untested"):
        parts.append(f"No VICE test: {sh.text(str(c['untested'])).rstrip('.')}.")
    if where:
        parts.append(("From the code at " if lab == "Code" else "Rests on ") + where + ".")
    if c.get("answered"):
        a = c["answered"]
        parts.append(f"The last part is from {docs_packet.FILES[a['doc']]} ({a['label']}): "
                     f"{sh.text(a['what']).rstrip('.')}.")  # fmt: skip
    return " ".join(parts)


def shows_block(c: dict[str, Any], facts: Facts) -> list[str]:
    sh = c.get("shows")
    if not isinstance(sh, dict):
        return []
    a, n = parse_hex(str(sh["addr"])), int(sh["count"])
    rows = []
    for i in range(0, n, 16):
        bs = " ".join(f"{facts.image.byte(a + j):02X}" for j in range(i, min(n, i + 16)))
        rows.append(f"${a + i:04X}: {bs}")
    return ["", "```", *rows, "```"]


def _title(sem: dict[str, Any]) -> str:
    ov = docs_packet.program(sem).get("overview") or {}
    ident = ov.get("identification") or {} if isinstance(ov, dict) else {}
    return str(ident.get("title") or "the program")


def pages_open(sem: dict[str, Any], sh: Shown) -> list[str]:
    """What the other pages leave open, for the readme: each question no page answers, up to
    its question mark, and the page that has it whole."""
    out = []
    for d in docs_packet.DOCS[:-1]:
        rec = current(sem, d)
        for q in (closed(sem, d, rec).get("open_questions") or []) if rec else []:
            text = sh.text(str(q["question"]))
            m = re.match(r".*?\?(?=\s|$)", text, re.S) or re.match(r".*?\.(?=\s|$)", text, re.S)
            page = docs_packet.FILES[d]
            out.append(f"- {m.group(0) if m else text} ([{page}]({page}))")
    return out


NOTHING = "Nothing open."


def still_open(rec: dict[str, Any], sh: Shown, ws: Workspace) -> list[str]:
    """Open questions of the answer, refuted claims and the AI passes' open questions about
    what the page cites."""
    if questions.written(sh.sem):
        return []  # (every question has an answer, and an untested claim says so in its note)
    out = ["", "## Still open", ""]
    rows = []
    for q in [q for q in rec.get("open_questions") or [] if not q.get("withdrawn")]:
        rows.append(f"- {sh.text(q['question'])}")
    for c in [c for c in _all(rec) if not c.get("withdrawn")]:
        res = c.get("result") or {}
        if c.get("verdict") == "dismissed" or (
            c.get("verdict") == "kept" and res.get("verdict") == "unconfirmed"
        ):
            continue  # (the page lists it already: not a bug, or a suspected one)
        if c.get("dropped") or res.get("verdict") == "refuted":
            what = sh.text(c.get("text") or c.get("title") or "")
            rows.append(f"- Refuted on VICE, left out: {what} ({sh.text(str(res.get('reason')))})")
        elif res.get("verdict") == "unconfirmed":
            what = sh.text(c.get("text") or c.get("title") or "")
            rows.append(f"- Not confirmed on VICE: {what} ({sh.text(str(res.get('reason')))})")
    if rec is current(sh.sem, "readme"):
        rows += pages_open(sh.sem, sh)
    # (the analysts' questions about single routines stay with their routines, where a comment
    # still asks one: counted here)
    cited = {x for c in _all(rec) for x in c.get("cites") or [] if x.startswith(DRAFTS)}
    n = sum(1 for k in cited if "???" in json.dumps(
        [(sh.sem.get(k) or {}).get(f) for f in ("header", "comments", "blocks")]))  # fmt: skip
    tail = ([f"The comments of {n} routine(s) this page draws on hold open questions, marked "
             "`???`."] if n else [])  # fmt: skip
    rows = list(dict.fromkeys(rows))
    return out + (rows + ([""] if rows and tail else []) + tail or [NOTHING])


def closed(sem: dict[str, Any], doc: str, rec: dict[str, Any]) -> dict[str, Any]:
    """The page as shown: a question another page answers is gone, and a claim that left it open
    says the answer and where it was tested (the record keeps what was written)."""
    rows = (current(sem, "readme") or {}).get("settled") or []
    if not rows or doc == "readme":
        return rec
    where = {f"claim:{c['id']}": (d, c) for d in docs_packet.DOCS[:-1]
             for c in _all(current(sem, d) or {})}  # fmt: skip
    by = {r["open"]: (r, *where[r["by"]]) for r in rows if r["by"] in where}
    out = json.loads(json.dumps(rec))
    out["open_questions"] = [q for q in out.get("open_questions") or []
                             if bug_packet.question_id(doc, q["question"]) not in by]  # fmt: skip
    for c in _all(out):
        got = by.get(f"claim:{c['id']}")
        if got and got[0].get("text") and "text" in c:
            c["text"] = got[0]["text"]
            c["answered"] = {"doc": got[1], "label": got[2].get("label"),
                             "what": got[2].get("title") or got[2].get("text")}  # fmt: skip
    return dict(out)


def render(ws: Workspace, facts: Facts, doc: str) -> Path | None:
    rec = current(facts.semantics, doc)
    if rec is None:
        return None
    rec = closed(facts.semantics, doc, rec)
    from rc64.ai import docs_md  # noqa: PLC0415

    sh = Shown(ws, facts)
    text = wording.page(docs_md.page(ws, facts, doc, rec, sh))
    p = path_of(ws, doc)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p

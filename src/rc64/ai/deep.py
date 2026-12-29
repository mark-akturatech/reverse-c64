"""The deep rewrite's answers: one per file of the finished program,
all from one session that has read the whole of it. The format, the free checks, the overlay and
the byte gate are the final rewrite's (`rewrite`, `rewrite_write`); this module holds what differs.

- The answers stand on the final rewrite's result: `scene` is the program with it, tables joined.
  An edit of a joined table is a new version of the table (`absorb`).
- Nothing on a list has to be answered; the final rewrite settled what it could.
- `guards`: a confirmed name, a `???` or words at a place a finding rests on go only with a line of
  the code cited, and no finding of the house style may be new.
- `changes`: every change with what stood before and why, for the owner.

No model calls.
"""

from __future__ import annotations

from typing import Any

from rc64.ai import answers, deep_packet, rewrite, rewrite_tables, rewrite_write
from rc64.ai.overview import Finding, schema_findings
from rc64.ai.rewrite_select import Scene, addr_key, settle
from rc64.facts import Facts
from rc64.semantics import layers, rewritten, tables
from rc64.semantics.shown import names_of
from rc64.store.workspace import Workspace
from rc64.style import report, terms, wording

OF_TABLE = ("label", "purpose", "header", "kind")
TAKEN = ("header", "comment", "block")


class NotReady(RuntimeError):
    """The workspace has no finished final rewrite to stand on."""


def scene(ws: Workspace, facts: Facts | None = None) -> Scene:
    """The program as the final rewrite left it."""
    f = tables.apart(facts if facts is not None else Facts.load(ws))
    layer = layers.deep_layer(f.semantics)
    sem = rewritten.below(f.semantics, layer)
    done = ((sem.get("_program") or {}).get("rewrite") or {}).get("contexts") or {}
    if not done:
        raise NotReady("the final rewrite has not been written: run /re-rewrite first")
    s = Scene.of(ws, tables.joined(rewritten.relabel(f, sem)))
    s.layer, s.records = layer, sem
    return s


def contexts(sem: dict[str, Any]) -> dict[str, dict[str, Any]]:
    got = ((sem.get("_program") or {}).get(layers.deep_layer(sem)) or {}).get("contexts")
    return got if isinstance(got, dict) else {}


# ---- the answer's shape -------------------------------------------------------------------------


def absorb(s: Scene, answer: dict[str, Any]) -> tuple[dict[str, Any], list[Finding]]:
    """The answer with every edit and move of a joined table as the table's new version."""
    held = {tables.key(t): t for t in tables.of(s.records)}
    mine = [tables.span(t) for t in answer["tables"]]
    new: dict[str, dict[str, Any]] = {}
    out: list[Finding] = []

    def table(p: str, e: dict[str, Any]) -> dict[str, Any] | None:
        k = e["subject"]
        t = held[k]
        a, b = tables.span(t)
        if any(x < b and a < y for x, y in mine):
            out.append(Finding("in_table", p, f"{k} is in a table of this answer: say it there"))
            return None
        got = new.setdefault(k, {**t, "cites": []})
        got["why"] = e["why"]
        got["cites"] = [*got["cites"], *(c for c in e["cites"] if c not in got["cites"])]
        return got

    edits, moves = [], []
    for i, e in enumerate(answer["edits"]):
        if e["subject"] not in held:
            edits.append(e)
            continue
        p = f"edits[{i}]"
        if e["field"] not in OF_TABLE or (e["value"] is None and e["field"] != "header"):
            out.append(Finding("table_field", p, f"a table takes {', '.join(OF_TABLE)}; its rows "
                               "and bounds go in `tables`"))  # fmt: skip
        elif (t := table(p, e)) is not None:
            t[e["field"]] = e["value"] or ""
    for i, m in enumerate(answer["moves"]):
        if m["subject"] not in held:
            moves.append(m)
        elif (t := table(f"moves[{i}]", m)) is not None:
            t["module"] = m["to"]
    return {**answer, "edits": edits, "moves": moves,
            "tables": [*answer["tables"], *new.values()]}, out  # fmt: skip


def _kept(s: Scene, ctx: str, answer: dict[str, Any]) -> list[Finding]:
    st = settle(s, ctx) if answer["keep"] else {}
    return [Finding("outside", f"keep[{i}]", f"{x['subject']} has a name already")
            for i, x in enumerate(answer["keep"])
            if not any(r == "tool_name" for r, _ in st.get(x["subject"], []))]  # fmt: skip


# ---- what may not be lost -----------------------------------------------------------------------


def _items(text: Any) -> int:
    return sum(1 for ln in str(text or "").splitlines() if ln.lstrip().startswith("- "))


def guards(s: Scene, answer: dict[str, Any]) -> list[Finding]:
    """Confirmed names, and the words where a finding of an earlier pass stands."""
    sure = deep_packet.confirmed(s)
    at: dict[str, list[str]] = {}
    for f in deep_packet.found(s):
        for k in (f["subject"], *f["cites"]):
            at.setdefault(k, []).append(f["text"])
    out = []
    for i, e in enumerate(answer["edits"]):
        if rewrite.fact_cited(s, e["cites"]):
            continue
        p, k, f, v = f"edits[{i}]", e["subject"], e["field"], e["value"]
        rec = s.facts.semantics.get(k) or {}
        if f == "label" and k in sure and v != rec.get("label"):
            out.append(Finding("confirmed_lost", p, f"{k} {rec.get('label')} is confirmed "
                               f"({sure[k]}): cite the line that says otherwise"))  # fmt: skip
        if f not in TAKEN:
            continue
        was = (rec.get(rewrite.KEYED[f]) or {}).get(e["at"]) if f in rewrite.KEYED else rec.get(f)
        place = f"ins:{e['at']}" if f in rewrite.KEYED else k
        if was and place in at and (v is None or _items(v) < _items(was)):
            out.append(Finding("finding_lost", p, "a finding rests on this place "
                               f"({at[place][0][:120]}): cite the line that shows its words may "
                               "go, or keep them"))  # fmt: skip
    return out


def _style(s: Scene, facts: Facts) -> list[Finding]:
    """House-style findings the answer brings: those the program had already are not its fault."""
    words = terms.load(terms.find(s.ws.root))
    had = {(f.key, f.rule) for f in report.workspace(s.facts, words)}
    return [Finding("style", f.key, f"{f.rule}: {f.detail}")
            for f in report.workspace(facts, words) if (f.key, f.rule) not in had]  # fmt: skip


def gate(s: Scene, c: rewrite.Candidate) -> list[Finding]:
    """The house style and the byte gate on the program the answer makes."""
    try:
        facts = tables.joined(rewritten.relabel(tables.apart(s.facts), c.sem))
        found = _style(s, facts)
    except (ValueError, KeyError) as exc:
        return [Finding("byte_gate", "edits", f"the source cannot be written: {exc}")]
    return found or rewrite_write.gate(s, c)


def check(answer: Any, s: Scene, ctx: str, prove: bool = True) -> list[Finding]:
    """Every finding on an answer for one file; the byte gate last."""
    out: list[Finding] = []
    answer = rewrite.whole(answer)
    schema_findings(answer, rewrite.SCHEMA, "", out)
    out = out or rewrite_tables.shape(answer)
    if out:
        return out
    if answer["context"] != ctx:
        return [Finding("wrong_subject", "context", f"the answer is for {answer['context']}")]
    out += rewrite._cites(s, answer) + rewrite._edit_findings(s, ctx, answer)
    out += _kept(s, ctx, answer) + guards(s, answer)
    out += rewrite._use_findings(s, ctx, answer) + rewrite._move_findings(s, ctx, answer)
    for w in wording.tool_words(" ".join((answer["file_header"] or {}).values())):
        out.append(Finding("wording", "file_header", f"{w!r} speaks of the tool"))
    done, bad = absorb(s, answer)
    out += bad
    sem = s.ws.semantics()
    if done["tables"]:
        out += rewrite_tables.check(s, ctx, done, sem)
    if any(f.code == "outside" for f in out):
        return out
    c = rewrite.candidate(s, ctx, done, sem)
    out += c.found
    return out or (gate(s, c) if prove else [])


def write(s: Scene, ctx: str, answer: dict[str, Any], key: str,
          store: answers.Store) -> dict[str, Any]:  # fmt: skip
    """Check the answer and write it, the byte gate first."""
    found = check(answer, s, ctx, prove=False)
    if found:
        raise rewrite_write.RewriteError(f"{len(found)} finding(s): answer refused", found)
    answer = rewrite.whole(answer)
    done, _bad = absorb(s, answer)
    log = [{"subject": e.get("subject") or e.get("cell"), "part": part, "field": e.get("field"),
            "at": e.get("at"), "why": e["why"]}
           for part in ("edits", "uses", "moves") for e in answer[part]]  # fmt: skip
    return rewrite_write.commit(s, ctx, done, key, store, gate, {"log": log})


# ---- the change list ----------------------------------------------------------------------------


def _said(x: Any) -> str:
    return str(x) if x else "(nothing)"


def _quote(tag: str, text: Any) -> list[str]:
    return [f"  {tag}:", *(f"    {ln}" for ln in _said(text).splitlines())]


def changes(ws: Workspace) -> list[str]:
    """What the deep rewrite changed, for the owner: names first, then moves, tables and words,
    each with what stood before and why."""
    final = tables.load(ws)
    sem = ws.semantics()
    layer = layers.deep_layer(sem)
    old = rewritten.below(sem, layer)
    done = contexts(sem)
    if not done:
        return []
    names = names_of(final)
    log = [r for c in done.values() for r in c.get("log") or []]
    why = {(r["subject"], r["field"], r["at"]): r["why"] for r in log}
    keys = sorted((k for k, r in sem.items() if rewritten.layer_of(r, layer)), key=addr_key)
    was_tab = {tables.key(t): t for t in tables.of(old)}
    now_tab = {tables.key(t): t for c in done.values() for t in c.get("tables") or []}
    named: list[str] = []
    moved: list[str] = []
    words: list[str] = []
    gone: list[str] = []
    for k in keys:
        a, b = old.get(k) or {}, sem[k]
        if a.get("label") != b.get("label"):
            named.append(f"- {k} {_said(a.get('label'))} -> {_said(b.get('label'))}: "
                         f"{why.get((k, 'label', None), '-')}")  # fmt: skip
        for w in [w for w in b.get("web") or [] if w not in (a.get("web") or [])]:
            named.append(f"- {k} {b.get('label')} also {w.get('label')}: {w.get('purpose')}")
        if a.get("module") != b.get("module"):
            reason = next((r["why"] for r in log if (r["subject"], r["part"]) == (k, "moves")), "-")
            moved.append(f"- {k} {b.get('label')} to {b.get('module')}: {reason}")
        for f in ("purpose", "header", "comment", "block"):
            pairs = [(None, a.get(f), b.get(f))]
            if f in rewrite.KEYED:
                x, y = a.get(rewrite.KEYED[f]) or {}, b.get(rewrite.KEYED[f]) or {}
                pairs = [(at, x.get(at), y.get(at)) for at in sorted({*x, *y})]
            for at, x, y in pairs:
                if x == y:
                    continue
                where = f" at {at}" if at else ""
                rows = [f"- {k} {b.get('label')} {f}{where}: {why.get((k, f, at), '-')}"]
                rows += _quote("was", names.text(str(x)) if x else x) + _quote("now", y)
                (words if y else gone).extend(rows)
    tabs = []
    for k, t in sorted(now_tab.items()):
        x = was_tab.get(k) or {}
        tabs.append(f"- {k} {_said(x.get('label'))} -> {t['label']} ({t['start']} to {t['end']}): "
                    f"{t['why']}")  # fmt: skip
        if x.get("header") != t["header"]:
            tabs += [*_quote("was", x.get("header")), *_quote("now", t["header"])]
    heads = [f"- {c}: {h['title']}. {h['purpose']}" for c, r in done.items()
             if (h := r.get("file_header"))]  # fmt: skip
    out = ["# What the deep rewrite changed", ""]
    parts = (("Names", named), ("Tables", tabs), ("Moved to another file", moved),
             ("Taken away", gone), ("Rewritten", words), ("File headers", heads))  # fmt: skip
    for title, rows in parts:
        out += [f"## {title} ({sum(1 for r in rows if r.startswith('- '))})", "",
                *(rows or ["none"]), ""]  # fmt: skip
    return out

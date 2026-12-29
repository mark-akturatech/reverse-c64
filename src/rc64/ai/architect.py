"""The architect's answer: schema, free checks and the write.

One answer per program: the code modules (a few big concerns, every routine in exactly one,
each with its reasons), the main loop, the state machines with named states, the interrupt map
per phase, terms for `TERMINOLOGY.md`, consistency renames, the architect-queue items resolved,
and open questions. Every claim cites what the packet holds. The write is one locked semantics
write: `_program.architecture` (draft, versioned with history), each routine's `module`, the
renames (each with its `name_history`), then `TERMINOLOGY.md` (the overview's seeded terms with
the architect's over them) and `docs/ARCHITECTURE.md`. No model calls, no facts written.
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

from rc64.ai import architect_packet, merged, program_kb, reconcile
from rc64.ai.answers import now
from rc64.ai.overview import SEED_MARKER, Finding, _sentence, schema_findings
from rc64.facts import Facts
from rc64.semantics import setter
from rc64.semantics.naming import Refused
from rc64.store.workspace import Workspace
from rc64.style import terms as style_terms

TASK = architect_packet.TASK
SUBJECT = architect_packet.SUBJECT
PROMPT_VERSION = architect_packet.PROMPT_VERSION
S, SN = "str", "str?"
CITES = [S]
SCHEMA: dict[str, Any] = {
    "modules": [{"name": S, "title": S, "purpose": S, "reasons": [S], "routines": [S],
                 "cites": CITES}],
    "main_loop": ("obj?", {"routine": S, "claim": S, "cites": CITES}),
    "state_machines": [{"machine": S, "name": S, "claim": S, "cites": CITES,
                        "states": [{"value": "int", "name": S, "claim": S}]}],
    "irq_map": [{"phase": S, "handlers": [S], "claim": S, "cites": CITES}],
    "terms": [{"term": S, "definition": S, "not": [S], "cites": CITES}],
    "renames": [{"subject": S, "label": S, "why": S, "cites": CITES}],
    "resolve": [{"item": S, "label": SN, "why": S, "cites": CITES}],
    "open_questions": [{"question": S, "cites": CITES}],
}  # fmt: skip
MODULE_NAME = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")
# file names the multi-file render keeps for itself (A7): never a code module's name
RESERVED_MODULES = frozenset({"io", "const", "variables", "resources", "main", "program"})
STATE_NAME = re.compile(r"^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*$")
TERM_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9 '\-]*$")
SMALL = 12  # a program of at most this many routines has one or two modules
MOST = 7  # "several big concerns at most"
RENAMED_KEYS = ("r:", "v:", "d:", "u:", "l:")


class ArchitectError(RuntimeError):
    def __init__(self, msg: str, findings: list[Finding]) -> None:
        super().__init__(msg)
        self.findings = findings


def most_modules(n_routines: int) -> int:
    return 2 if n_routines <= SMALL else MOST


def _cite_ok(c: str, ids: set[str], has: dict[str, bool]) -> bool:
    if c in ids or c.startswith(("kb:", "digest:")) or has.get(f"sem:{c}"):
        return True
    return bool(has.get(c))


def check(answer: Any, ws: Workspace, facts: Facts) -> list[Finding]:  # noqa: PLR0912, PLR0915
    """Every finding on an architect answer (empty: accepted)."""
    out: list[Finding] = []
    schema_findings(answer, SCHEMA, "", out)
    if out:
        return out
    ids = set(facts.by_id())
    sem = facts.semantics
    has = {"overview": isinstance((sem.get("_program") or {}).get("overview"), dict),
           "terminology": style_terms.find(ws.root) is not None,
           # (a named variable or data object the packet lists: its semantics key)
           **{f"sem:{k}": True for k, v in sem.items() if isinstance(v, dict) and v.get("label")
              and k.startswith(("v:", "d:", "u:"))}}  # fmt: skip
    routines = {r.id for r in facts.of("routine")}
    # cites
    for path, cites in _claims(answer):
        if not cites:
            out.append(Finding("no_cite", path, "every claim cites what the packet holds"))
        for c in cites:
            if not _cite_ok(c, ids, has):
                out.append(Finding("unknown_cite", path, f"{c!r} is not a fact id or a source "
                                   "the packet holds"))  # fmt: skip
    # modules
    mods = answer["modules"]
    cap = most_modules(len(routines))
    if not 1 <= len(mods) <= cap:
        out.append(Finding("module_count", "modules", f"{len(mods)} modules: give 1 to {cap} "
                           f"big concerns for {len(routines)} routines"))  # fmt: skip
    seen: dict[str, str] = {}
    names: set[str] = set()
    for i, m in enumerate(mods):
        p = f"modules[{i}]"
        if not MODULE_NAME.match(m["name"]) or m["name"] in names:
            out.append(Finding("module_name", p, f"{m['name']!r}: a unique snake_case name"))
        names.add(m["name"])
        if m["name"] in RESERVED_MODULES:
            why = f"{m['name']!r} is a file name the render keeps (A7)"
            out.append(Finding("module_reserved", p, why))
        if not m["reasons"]:
            out.append(Finding("no_reason", p, "say why these routines are one concern"))
        for rid in m["routines"]:
            if rid not in routines:
                out.append(Finding("unknown_routine", p, f"{rid!r} is not a routine"))
            elif rid in seen:
                out.append(Finding("module_twice", p, f"{rid} is also in {seen[rid]}"))
            else:
                seen[rid] = m["name"]
    left = sorted(routines - set(seen))
    if left:
        out.append(Finding("module_missing", "modules", f"{len(left)} routine(s) in no module: "
                           + ", ".join(left)))  # fmt: skip
    # main loop, interrupts
    ml = answer["main_loop"]
    if ml is not None and ml["routine"] not in routines:
        out.append(Finding("unknown_routine", "main_loop", f"{ml['routine']!r} is not a routine"))
    for i, q in enumerate(answer["irq_map"]):
        for h in q["handlers"]:
            if h not in routines:
                out.append(Finding("unknown_routine", f"irq_map[{i}]", f"{h!r} is not a routine"))
    out += _state_findings(answer, facts)
    out += _term_findings(answer)
    out += _ban_findings(answer, ws, sem)
    out += _rename_findings(answer, ws, facts)
    open_items = {it["item"] for it in reconcile.items(ws, sem)}
    open_items |= {str(x.get("item")) for x in (current(sem) or {}).get("resolved") or []}
    for i, r in enumerate(answer["resolve"]):
        if r["item"] not in open_items:
            out.append(Finding("unknown_item", f"resolve[{i}]", f"{r['item']!r} is not an open "
                               "architect-queue item"))  # fmt: skip
    return out


def _claims(answer: dict[str, Any]) -> list[tuple[str, list[str]]]:
    out = [(f"modules[{i}]", m["cites"]) for i, m in enumerate(answer["modules"])]
    if answer["main_loop"] is not None:
        out.append(("main_loop", answer["main_loop"]["cites"]))
    for part in ("state_machines", "irq_map", "terms", "renames", "resolve", "open_questions"):
        out += [(f"{part}[{i}]", x["cites"]) for i, x in enumerate(answer[part])]
    return out


def machines(facts: Facts) -> dict[str, set[int] | None]:
    """State machine and dispatch table ids -> their known state values (None: not listed)."""
    out: dict[str, set[int] | None] = {}
    for s in facts.of("state_machine"):
        vals = {int(st.get("index", st.get("value", -1))) for st in s.data.get("states") or []}
        out[s.id] = vals or None
    for t in facts.of("dispatch_table"):
        n = t.data.get("count")
        out[t.id] = set(range(int(n))) if isinstance(n, int) else None
    return out


def _state_findings(answer: dict[str, Any], facts: Facts) -> list[Finding]:
    out = []
    known = machines(facts)
    seen: set[str] = set()
    for i, sm in enumerate(answer["state_machines"]):
        p = f"state_machines[{i}]"
        if sm["machine"] not in known:
            out.append(Finding("unknown_machine", p, f"{sm['machine']!r} is not a state_machine "
                               "or dispatch_table id"))  # fmt: skip
        if sm["machine"] in seen:
            out.append(Finding("machine_twice", p, f"{sm['machine']} is named twice"))
        seen.add(sm["machine"])
        if not MODULE_NAME.match(sm["name"]):
            out.append(Finding("state_name", p, f"{sm['name']!r}: a snake_case machine name"))
        vals = known.get(sm["machine"])
        names: set[str] = set()
        values: set[int] = set()
        for j, st in enumerate(sm["states"]):
            q = f"{p}.states[{j}]"
            v = st["value"]
            if not isinstance(v, int) or isinstance(v, bool):
                out.append(Finding("schema", f"{q}.value", "an integer"))
                continue
            if vals is not None and v not in vals:
                out.append(Finding("state_value", q, f"{v} is not a state the facts list "
                                   f"({', '.join(map(str, sorted(vals)))})"))  # fmt: skip
            if v in values or st["name"] in names:
                out.append(Finding("state_twice", q, f"value {v} or {st['name']} named twice"))
            if not STATE_NAME.match(st["name"]):
                out.append(Finding("state_name", q, f"{st['name']!r}: an UPPER_SNAKE constant"))
            values.add(v)
            names.add(st["name"])
    return out


def _term_findings(answer: dict[str, Any]) -> list[Finding]:
    out = []
    terms = {t["term"].strip().lower() for t in answer["terms"]}
    for i, t in enumerate(answer["terms"]):
        p = f"terms[{i}]"
        if not TERM_NAME.match(t["term"].strip()):
            out.append(Finding("term_bad", p, f"{t['term']!r}: letters, digits, spaces, - and '"))
        for b in t["not"]:
            if b.strip().lower() in terms:
                out.append(Finding("term_bad", p, f"{b!r} is banned and also a term"))
        md = f"- `{t['term'].strip()}`: {_sentence(t['definition'])}"
        if len(style_terms.parse(md)) != 1:
            out.append(Finding("term_bad", p, "the term does not parse as a TERMINOLOGY.md item"))
    return out


PROSE = ("purpose", "header", "section_header")
WORD = re.compile(r"[A-Za-z]+")


def _ban_findings(answer: dict[str, Any], ws: Workspace, sem: dict[str, Any]) -> list[Finding]:
    """A word newly banned that a name not renamed by this answer, or stored prose, still uses:
    the vocabulary would contradict what the program already says (and every answer whose prose
    uses it would fail the checks on its next triage). Rename those names, or leave the word
    unbanned; A8's rewrite settles prose."""
    from rc64.ai.brief import terms_of  # noqa: PLC0415

    old = {b.lower() for t in terms_of(ws, asked=True) for b in t.banned}
    renamed = {r["subject"] for r in answer["renames"]}
    out = []
    for i, t in enumerate(answer["terms"]):
        for b in t["not"]:
            w = b.strip().lower()
            if w in old:
                continue
            names, prose = [], 0
            for k, rec in sem.items():
                if k.startswith("_") or not isinstance(rec, dict):
                    continue
                if (rec.get("label") and k not in renamed
                        and w in style_terms.label_words(str(rec["label"]))):  # fmt: skip
                    names.append(k)
                text = " ".join(str(rec.get(f) or "") for f in PROSE)
                text += " " + " ".join(str(v) for v in (rec.get("comments") or {}).values())
                prose += sum(1 for x in WORD.findall(text) if x.lower() == w)
            if names or prose:
                out.append(Finding("ban_in_use", f"terms[{i}]", f"{b!r} is still used: names "
                                   f"{', '.join(names[:12]) or 'none'}"
                                   f"{' ...' if len(names) > 12 else ''}; {prose} use(s) in "
                                   "purposes, headers and comments. Rename every name that "
                                   "uses it, and do not ban a word the prose uses (A8 "
                                   "rewrites prose)"))  # fmt: skip
    return out


def _rename_findings(answer: dict[str, Any], ws: Workspace, facts: Facts) -> list[Finding]:
    out: list[Finding] = []
    edits: list[setter.Edit] = []
    paths = []
    sem = facts.semantics
    seen: set[str] = set()
    banned = _banned(answer, ws)
    for i, r in enumerate(answer["renames"]):
        p = f"renames[{i}]"
        k = r["subject"]
        cur = (sem.get(k) or {}).get("label")
        if not k.startswith(RENAMED_KEYS) or not cur:
            out.append(Finding("rename_subject", p, f"{k!r} has no draft name to rename"))
            continue
        if k in seen:
            out.append(Finding("rename_subject", p, f"{k}: renamed twice"))
            continue
        seen.add(k)
        if r["label"] == cur:  # (given already: a carried answer's rename is a name now)
            continue
        hit = [w for w in style_terms.label_words(r["label"]) if w in banned]
        if hit:
            out.append(Finding("banned_synonym", p, f"{r['label']}: {', '.join(hit)} is banned "
                               f"(use {banned[hit[0]]})"))  # fmt: skip
        edits.append(("label", k, r["label"], None))
        paths.append(p)
    for i, r in enumerate(answer["resolve"]):
        if r["label"]:
            it = next((x for x in reconcile.items(ws, sem) if x["item"] == r["item"]), None)
            if it is not None and (sem.get(str(it["subject"])) or {}).get("label") != r["label"]:
                edits.append(("label", str(it["subject"]), r["label"], None))
                paths.append(f"resolve[{i}]")
    if edits:
        try:
            refused = setter.check_many(ws, edits, facts)
        except Refused as exc:
            return [*out, Finding("rename_refused", "renames", exc.detail)]
        for idx, ref in refused:
            out.append(Finding("rename_refused", paths[idx], f"{ref.code}: {ref.detail}"))
    return out


def _banned(answer: dict[str, Any], ws: Workspace) -> dict[str, str]:
    """Banned word -> its term, from `TERMINOLOGY.md` with the answer's terms over it."""
    from rc64.ai.brief import terms_of  # noqa: PLC0415

    out = {b.lower(): t.name for t in terms_of(ws, asked=True) for b in t.banned}
    for t in answer["terms"]:
        for b in t["not"]:
            out[b.strip().lower()] = t["term"].strip()
        out.pop(t["term"].strip().lower(), None)
    return out


# ---- the write ---------------------------------------------------------------------------------


def current(sem: dict[str, Any]) -> dict[str, Any] | None:
    rec = (sem.get("_program") or {}).get("architecture")
    return rec if isinstance(rec, dict) else None


def _restore(ws: Workspace, facts: Facts, rec: dict[str, Any]) -> None:
    """Writing the same answer again puts back a rename an earlier answer's write undid (a
    record whose label went back to a name its `name_history` retired)."""
    sem = facts.semantics
    want = {r["subject"]: r["label"] for r in rec.get("renames") or []}
    want |= {str(r["item"]).split("|")[0]: r["label"] for r in rec.get("resolved") or []
             if r.get("label")}  # fmt: skip
    edits: list[setter.Edit] = []
    for k, lab in want.items():
        r = sem.get(k) or {}
        old = {h.get("label") for h in r.get("name_history") or [] if isinstance(h, dict)}
        if r.get("label") != lab and r.get("label") in old:
            edits.append(("label", k, lab, None))
    if edits:
        setter.apply_many(ws, edits, facts)


def settled_before(records: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    """The queue items earlier accepted answers settled, the latest word on each. An answer lists
    only the items open when it was asked, so a write of the latest answer alone into a fresh
    workspace would open the older ones again. An item names the answer it is about, so one that
    moved since is another item."""
    out: dict[str, dict[str, Any]] = {}
    for rec in records:
        if rec.get("task") != TASK or rec.get("outcome") != "accepted" \
                or not isinstance(rec.get("answer"), dict):  # fmt: skip
            continue
        if rec["key"] == key:
            break
        out |= {str(r["item"]): r for r in rec["answer"].get("resolve") or []}
    return list(out.values())


def write(ws: Workspace, answer: Any, key: str, facts: Facts,
          before: list[dict[str, Any]] | None = None) -> dict[str, Any]:  # fmt: skip
    """Write an answer; `before` is what `settled_before` gives."""
    sem0 = facts.semantics
    prev = current(sem0)
    if prev is not None and prev.get("answer_key") == key:
        _restore(ws, facts, prev)  # (written: its renames are names now, not checked again)
        return prev
    answer = merged.cites(answer, facts)
    found = check(answer, ws, facts)
    if found:
        raise ArchitectError(f"{len(found)} finding(s): answer refused", found)
    items = {it["item"]: it for it in reconcile.items(ws, sem0)}
    now_settled = {r["item"] for r in answer["resolve"]}
    resolve = [*(r for r in before or [] if r["item"] not in now_settled), *answer["resolve"]]
    edits: list[setter.Edit] = []
    for m in answer["modules"]:
        edits += [("module", rid, m["name"], None) for rid in m["routines"]
                   if (sem0.get(rid) or {}).get("module") != m["name"]]  # fmt: skip
    renames = [(r["subject"], r["label"], r["why"], r["cites"]) for r in answer["renames"]]
    renames += [(str(items[r["item"]]["subject"]), r["label"], r["why"], r["cites"])
                for r in resolve if r["label"] and r["item"] in items]  # fmt: skip
    renames = [x for x in renames if (sem0.get(x[0]) or {}).get("label") != x[1]]
    edits += [("label", k, lab, None) for k, lab, _w, _c in renames]
    kb = program_kb.summary(facts, [(m["name"], m["routines"]) for m in answer["modules"]])
    rec: dict[str, Any] = {}

    def extra(sem: dict[str, Any]) -> None:
        for k, _lab, why, cites in renames:
            entry = sem[k]
            old = (sem0.get(k) or {}).get("label")
            entry["name_history"] = [*((sem0.get(k) or {}).get("name_history") or []),
                                     {"label": old, "by": "architect", "why": why,
                                      "cites": cites, "at": now()}]  # fmt: skip
        program = dict(sem.get("_program") or {})
        was: dict[str, Any] = (program["architecture"] if isinstance(
            program.get("architecture"), dict) else {})  # fmt: skip
        history = [*was.get("history", []), {k: v for k, v in was.items() if k != "history"}] \
            if was else []  # fmt: skip
        had = {x.get("item") for x in was.get("resolved", [])}
        resolved = [*was.get("resolved", []),
                    *({"item": r["item"], "label": r["label"], "why": r["why"],
                       "cites": r["cites"], "at": now()} for r in resolve
                      if r["item"] not in had)]  # fmt: skip
        rec.update({
            "version": int(was.get("version", 0)) + 1, "status": "draft",
            "prompt_version": PROMPT_VERSION, "answer_key": key, "written": now(),
            "modules": [{**m, "kb": next(g for g in kb if g["name"] == m["name"])}
                        for m in answer["modules"]],
            "main_loop": answer["main_loop"], "state_machines": answer["state_machines"],
            "irq_map": answer["irq_map"], "terms": answer["terms"],
            "renames": answer["renames"], "open_questions": answer["open_questions"],
            "resolved": resolved, "history": history,
        })  # fmt: skip
        program["architecture"] = copy.deepcopy(rec)
        sem["_program"] = program

    sem = setter.apply_many(ws, edits, facts, extra)
    write_terminology(ws, sem)
    p = ws.root / "docs" / "ARCHITECTURE.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(architecture_md(rec, sem), encoding="utf-8")
    return rec


def merged_terms(sem: dict[str, Any]) -> list[dict[str, Any]]:
    """The overview's seeded terms with the architect's over them (same term, case aside)."""
    program = sem.get("_program") or {}
    ov: dict[str, Any] = program["overview"] if isinstance(program.get("overview"), dict) else {}
    arch = current(sem) or {}
    out: dict[str, dict[str, Any]] = {}
    for t in [*(ov.get("terms") or []), *(arch.get("terms") or [])]:
        out[t["term"].strip().lower()] = t
    return list(out.values())


def terminology_text(sem: dict[str, Any], title: str | None) -> str:
    ov = (sem.get("_program") or {}).get("overview") or {}
    arch = current(sem)
    head = f"# {title} Terminology" if title else "# Terminology"
    who = f" and the architect (version {arch['version']}, draft)" if arch else ""
    lines = [
        head, "",
        f"{SEED_MARKER} from the program's own words (version {ov.get('version')}, draft){who}. "
        "The architect skill owns changes: another skill proposes a term as "
        "`new_term: <word>: <definition>`. -->",
        "",
        "The following terms are used in every label and comment. Each comes from the program's "
        "own text or screens; a banned synonym (`Not:`) is never used.",
        "",
    ]  # fmt: skip
    for t in merged_terms(sem):
        item = f"- `{t['term'].strip()}`: {_sentence(t['definition'])}"
        if t.get("not"):
            item += " Not: " + ", ".join(x.strip() for x in t["not"]) + "."
        lines.append(item)
    return "\n".join(lines) + "\n"


def write_terminology(ws: Workspace, sem: dict[str, Any]) -> Path:
    ident = ((sem.get("_program") or {}).get("overview") or {}).get("identification") or {}
    title = ident.get("title") if ident.get("status") != "unidentified" else None
    from rc64.ai.overview_write import terminology_path  # noqa: PLC0415

    p = terminology_path(ws)
    p.write_text(terminology_text(sem, title), encoding="utf-8")
    return p


def architecture_md(rec: dict[str, Any], sem: dict[str, Any]) -> str:
    from rc64.ai.docs_static import ALGORITHMS, _said  # noqa: PLC0415

    def name(k: str) -> str:
        return str((sem.get(k) or {}).get("label") or k)

    def cites(cs: list[str]) -> str:
        """The program's own names among the cites (a fact's id says nothing to a reader)."""
        got = [name(c) for c in cs if name(c) != c]
        return f" ({', '.join(f'`{c}`' for c in dict.fromkeys(got))})" if got else ""

    out = ["# Architecture", "",
           "How the source is divided into modules and why, the main loop, and what the "
           "interrupts do in each phase.", "", "## Modules", ""]  # fmt: skip
    for m in rec["modules"]:
        out += [
            f"### {m['title']} (`{m['name']}`, {len(m['routines'])} routines)",
            "",
            m["purpose"],
            "",
            "Why one concern:",
            *("- " + re.sub(r"(?:\s*\[[^\]]*\])+$", "", r) for r in m["reasons"]),
            "",
        ]
        kb = m.get("kb") or {}
        rows = [
            f"- {t['title']}: {', '.join(f'`{name(r)}`' for r in t['routines'])}"
            for t in kb.get("topics", [])
        ]
        rows += [f"- {_said(ALGORITHMS, a['algorithm']).capitalize()}: `{name(a['routine'])}`"
                 for a in kb.get("algorithms", [])]  # fmt: skip
        out += ["Techniques:", *rows, ""] if rows else []
        out += ["Routines: " + ", ".join(f"`{name(r)}`" for r in m["routines"]), ""]
    ml = rec.get("main_loop")
    if ml:
        out += [
            "## Main loop",
            "",
            f"`{name(ml['routine'])}`: {ml['claim']}{cites(ml['cites'])}",
            "",
        ]
    if rec["state_machines"]:
        out += ["## State machines", ""]
        for sm in rec["state_machines"]:
            out += [f"### `{sm['name']}` (`{sm['machine']}`)", "",
                    f"{sm['claim']}{cites(sm['cites'])}", "", "| Value | State | Meaning |",
                    "|---|---|---|"]  # fmt: skip
            out += [f"| {s['value']} | `{s['name']}` | {s['claim']} |" for s in sm["states"]]
            out.append("")
    if rec["irq_map"]:
        out += ["## Interrupts per phase", "", "| Phase | Handlers | What runs |", "|---|---|---|"]
        out += [f"| {q['phase']} | {', '.join(f'`{name(h)}`' for h in q['handlers'])} | "
                f"{q['claim']} |" for q in rec["irq_map"]]  # fmt: skip
        out.append("")
    if rec["open_questions"]:
        out += ["## Open questions", ""]
        out += [f"- {q['question']}{cites(q['cites'])}" for q in rec["open_questions"]]
    return "\n".join(out).rstrip() + "\n"


def show_lines(rec: dict[str, Any]) -> list[str]:
    out = [f"architecture version {rec['version']} ({rec['status']}), "
           f"{len(rec['modules'])} modules"]  # fmt: skip
    for m in rec["modules"]:
        out.append(f"  {m['name']}: {len(m['routines'])} routines; {m['purpose']}")
    out.append(f"  main loop: {(rec.get('main_loop') or {}).get('routine', '-')}")
    for sm in rec["state_machines"]:
        out.append(f"  {sm['name']} ({sm['machine']}): "
                   + ", ".join(f"{s['value']}={s['name']}" for s in sm["states"]))  # fmt: skip
    for q in rec["irq_map"]:
        out.append(f"  irq {q['phase']}: {', '.join(q['handlers'])}")
    out.append(f"  terms {len(rec['terms'])}, renames {len(rec['renames'])}, "
               f"resolved {len(rec.get('resolved') or [])}, "
               f"open questions {len(rec['open_questions'])}")  # fmt: skip
    return out


def dumps(rec: dict[str, Any]) -> str:
    return json.dumps(rec, indent=1, ensure_ascii=False)

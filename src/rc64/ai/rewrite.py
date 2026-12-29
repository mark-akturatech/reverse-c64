"""The final rewrite's answer: schema, free checks, and what it makes of the semantics.

One answer per context (`rewrite_select`): `edits` (a name, a purpose, a header, a comment, a
block, a data object's kind or elements; null takes the text away), `uses` (a second name for one
use of a cell), `moves` (a routine or data object to another module), `file_header`, `keep` (a
tool name that stays, with the question it leaves) and `settled` (a listed subject that is right
as it is). `candidate` applies it to a copy of the semantics; `check` gives every finding on it.
No model calls, nothing written.
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from typing import Any

from rc64.ai import data_check, rewrite_packet, rewrite_tables
from rc64.ai.overview import Finding, schema_findings
from rc64.ai.rewrite_select import Scene, addr_of, settle
from rc64.analyze.util import hx, parse_hex
from rc64.render import settled as data_view
from rc64.render import tree
from rc64.semantics import naming, setter
from rc64.semantics.naming import Refused
from rc64.semantics.shown import names_of
from rc64.style import names, tool_names, wording

TASK = rewrite_packet.TASK
PROMPT_VERSION = rewrite_packet.PROMPT_VERSION
S, SN, CITES = "str", "str?", ["str"]
FIELDS = ("label", "purpose", "header", "comment", "block", "kind", "elements")
KEYED = {"comment": "comments", "block": "blocks"}
SCHEMA: dict[str, Any] = {
    "context": S,
    "edits": [{"subject": S, "field": ("enum", FIELDS), "at": SN, "value": SN, "why": S,
               "cites": CITES}],
    "uses": [{"cell": S, "label": S, "purpose": S, "routines": [S], "why": S, "cites": CITES}],
    "moves": [{"subject": S, "to": S, "why": S, "cites": CITES}],
    "tables": [{"start": S, "end": S, "width": "int?", "kind": S, "label": S, "purpose": S,
                "header": S, "why": S, "cites": CITES}],
    "file_header": ("obj?", {"title": S, "purpose": S}),
    "keep": [{"subject": S, "question": S, "candidates": [S], "cites": CITES}],
    "settled": [{"subject": S, "why": S}],
}  # fmt: skip
SOURCES = ("overview", "architecture", "terminology")


@dataclass
class Candidate:
    sem: dict[str, Any]
    changed: dict[str, dict[str, Any]] = field(default_factory=dict)  # subject -> fields before
    why: dict[str, list[str]] = field(default_factory=dict)
    found: list[Finding] = field(default_factory=list)


def _cites(s: Scene, answer: dict[str, Any]) -> list[Finding]:
    ids, sem = set(s.facts.by_id()), s.facts.semantics
    out = []
    for part in ("edits", "uses", "moves", "tables", "keep"):
        for i, e in enumerate(answer[part]):
            p = f"{part}[{i}]"
            if not e["cites"]:
                out.append(Finding("no_cite", p, "cite the lines, records or KB entries it rests "
                                   "on"))  # fmt: skip
            for c in e["cites"]:
                if c not in ids and c not in sem and c not in s.home and c not in SOURCES \
                        and not c.startswith("kb:"):  # fmt: skip
                    out.append(Finding("unknown_cite", p, f"{c!r} is not a fact id, a subject or "
                                       "a source of the packet"))  # fmt: skip
    return out


def fact_cited(s: Scene, cites: list[str]) -> bool:
    """A cite of the code or a recorded fact, not only of a subject or a page."""
    return any(c in s.facts.by_id() and not c.startswith(("r:", "d:", "u:", "c:")) for c in cites)


def _old_names(rec: dict[str, Any]) -> set[str]:
    hist = [*(rec.get("name_history") or []), *((rec.get("ai") or {}).get("history") or [])]
    return {str(h["label"]) for h in hist if isinstance(h, dict) and h.get("label")}


def _edit_findings(s: Scene, ctx: str, answer: dict[str, Any]) -> list[Finding]:
    out: list[Finding] = []
    sem, tools = s.facts.semantics, names_of(s.facts)
    mine = set(s.subjects(ctx))
    listed = set(settle(s, ctx))
    seen: set[tuple[str, str, str | None]] = set()
    for i, e in enumerate(answer["edits"]):
        p, k, f, v = f"edits[{i}]", e["subject"], e["field"], e["value"]
        if k not in mine and k not in listed:
            home = s.home.get(k)
            out.append(Finding("outside", p, f"{k} is not in this context" + (
                f" (it is in `{home}`)" if home else "")))  # fmt: skip
            continue
        if (k, f, e["at"]) in seen:
            out.append(Finding("twice", p, f"{k} {f}: edited twice"))
        seen.add((k, f, e["at"]))
        rec = sem.get(k) or {}
        if f == "label":
            if v is None:
                out.append(Finding("no_value", p, "a name is replaced, not taken away"))
                continue
            if tools._encoded(v) is not None:
                out.append(Finding("tool_name", p, f"{v!r} has a tool's shape: say what it is"))
            elif hexed := tool_names.in_name(s.facts, v, addr_of(k)):
                out.append(Finding("tool_name", p, f"{v!r}: {hexed} is an address"))
            for w in wording.second_spellings(v):
                out.append(Finding("wording", p, f"{w!r}: this source writes "
                                   f"{wording.spelled(w)!r}"))  # fmt: skip
            if v in _old_names(rec) and v != rec.get("label") and not fact_cited(s, e["cites"]):
                out.append(Finding("flip_back", p, f"{v} was an earlier name of {k}: taking it "
                                   "back needs a line of the code cited (ins:$XXXX)"))  # fmt: skip
            if rec.get("status") == "verified" and not fact_cited(s, e["cites"]):
                out.append(Finding("confirmed_lost", p, f"{k} was confirmed as {rec.get('label')}: "
                                   "cite the code that says otherwise"))  # fmt: skip
        elif v is not None:
            for w in wording.tool_words(v):
                out.append(Finding("wording", p, f"{w!r} speaks of the tool, not the program"))
        was = (rec.get(KEYED[f]) or {}).get(e["at"]) if f in KEYED else rec.get(f)
        if "???" in str(was or "") and "???" not in str(v or "") and not fact_cited(s, e["cites"]):
            out.append(Finding("dropped", p, "a ??? goes only when the code settles it: cite the "
                               "line (ins:$XXXX)"))  # fmt: skip
    return out


def _covered(s: Scene, ctx: str, answer: dict[str, Any]) -> list[Finding]:
    st = settle(s, ctx)
    out = []
    done = {e["subject"] for part in ("edits", "moves", "keep", "settled") for e in answer[part]}
    done |= {u["cell"] for u in answer["uses"]}
    for i, x in enumerate(answer["settled"]):
        if x["subject"] not in st:
            out.append(Finding("outside", f"settled[{i}]", f"{x['subject']} is not under "
                               "`## settle`"))  # fmt: skip
        elif any(r == "tool_name" for r, _ in st[x["subject"]]):
            out.append(Finding("tool_name", f"settled[{i}]", f"{x['subject']} has only a tool's "
                               "name: give it one, or keep it with its question"))  # fmt: skip
    for i, x in enumerate(answer["keep"]):
        if not any(r == "tool_name" for r, _ in st.get(x["subject"], [])):
            out.append(Finding("outside", f"keep[{i}]", f"{x['subject']} is not a tool name under "
                               "`## settle`"))  # fmt: skip
    # (a place in a table, one of another context's too: the table is its answer)
    tabs = answer["tables"] + rewrite_tables.of_others(s.ws.semantics(), ctx)
    named = {e["subject"] for e in answer["edits"] if e["field"] == "label"}
    kept = {x["subject"] for x in answer["keep"]}
    for k, why in st.items():
        if rewrite_tables.covers(tabs, k):
            continue
        if k not in done:
            out.append(Finding("unanswered", "edits", f"{k} {s.name(k)} is under `## settle` "
                               f"({', '.join(dict.fromkeys(r for r, _ in why))}) and has no "
                               "entry"))  # fmt: skip
        elif any(r == "tool_name" for r, _ in why) and k not in named | kept:
            out.append(Finding("unanswered", "edits", f"{k} {s.name(k)} still has a tool's name: "
                               "a label edit or a keep"))  # fmt: skip
    return out


# ---- a second name for one use of a cell --------------------------------------------------------


def named_by(s: Scene, cell: int) -> dict[int, set[str]]:
    """The instructions whose operand is the cell, with the routines that run them."""
    own = tool_names.owners(s.facts)
    return {a: own.get(a, set()) for a, d in s.r.ins.items()
            if d.get("op") == cell and d["mode"] not in ("imm", "rel")}  # fmt: skip


def use_sites(s: Scene, cell: int, rids: list[str]) -> list[int]:
    return sorted(a for a, rs in named_by(s, cell).items() if rs & set(rids))


def reads_first(s: Scene, rid: str, cell: int) -> bool:
    """Whether a path from the routine's entry reads the cell before the routine writes it."""
    ins = s.r.ins
    own = {a for a, rs in tool_names.owners(s.facts).items() if rid in rs}
    todo, seen = [addr_of(rid)], set()
    while todo:
        a = todo.pop()
        if a in seen or a not in own:
            continue
        seen.add(a)
        d = ins[a]
        if d.get("op") == cell and d["mode"] not in ("imm", "rel"):
            if d["mn"] in ("sta", "stx", "sty", "sax"):
                continue
            return True
        nxt = a + int(d["len"])
        if d["mode"] == "rel":
            todo += [int(d["op"]), nxt]
        elif d["mn"] == "jmp":
            todo += [int(d["op"])] if d["mode"] == "abs" else []
        elif d["mn"] not in ("rts", "rti", "brk"):
            todo.append(nxt)
    return False


def _writers(s: Scene, cell: int) -> set[str]:
    wr = ("sta", "stx", "sty", "inc", "dec", "sax")
    return {r for a, rs in named_by(s, cell).items() if s.r.ins[a]["mn"] in wr for r in rs}


def _use_findings(s: Scene, ctx: str, answer: dict[str, Any]) -> list[Finding]:
    out = []
    routines = {r.id for r in s.facts.of("routine")}
    taken = {str(r.data["name"]).lower() for r in s.facts.of("label")}
    seen: set[str] = set()
    for i, u in enumerate(answer["uses"]):
        p, k = f"uses[{i}]", u["cell"]
        if s.home.get(k) != ctx:
            out.append(Finding("outside", p, f"{k} is not in this context"))
            continue
        bad = [r for r in u["routines"] if r not in routines]
        if bad or not u["routines"]:
            out.append(Finding("unknown_routine", p, f"{bad or 'none'}: give routine ids"))
            continue
        cell = addr_of(k)
        if not use_sites(s, cell, u["routines"]):
            out.append(Finding("use_unseen", p, f"no instruction of those routines names {k}"))
            continue
        low = u["label"].lower()
        if not naming.IDENT.match(u["label"]) or low in taken or low in seen:
            out.append(Finding("duplicate_name", p, f"{u['label']!r} is taken or no identifier"))
        seen.add(low)
        for rule, detail in names.findings(u["label"], "variable"):
            out.append(Finding(rule, p, detail))
        for w in wording.second_spellings(u["label"]) + wording.tool_words(u["purpose"]):
            out.append(Finding("wording", p, f"{w!r}: not a word of this source"))
        inside = set(u["routines"])
        writers = _writers(s, cell)
        for r in sorted(inside):
            if reads_first(s, r, cell) and not writers & (inside - {r}) and writers - inside:
                out.append(Finding("use_shared", p, f"{r} {s.name(r)} reads {k} before writing it: "
                                   "the value comes from a routine outside this use"))  # fmt: skip
        if writers and writers <= inside:
            for r in sorted(set().union(*named_by(s, cell).values()) - inside):
                if reads_first(s, r, cell):
                    out.append(Finding("use_shared", p, f"{r} {s.name(r)}, outside this use, reads "
                                       f"what it left in {k}"))  # fmt: skip
    return out


def _move_findings(s: Scene, ctx: str, answer: dict[str, Any]) -> list[Finding]:
    out = []
    to_ok = {*s.modules, tree.fallback(s.facts)}
    left = {k for k in s.subjects(ctx) if k[0] == "r"}
    for i, m in enumerate(answer["moves"]):
        p, k = f"moves[{i}]", m["subject"]
        if s.home.get(k) != ctx or k[:2] not in ("r:", "d:", "c:"):
            out.append(Finding("outside", p, f"{k} is no routine or data object of this context"))
        elif m["to"] not in to_ok:
            out.append(Finding("module_unknown", p, f"{m['to']!r}: one of "
                               f"{', '.join(sorted(to_ok))}"))  # fmt: skip
        left.discard(k)
    if ctx in s.modules and answer["moves"] and not left:
        out.append(Finding("module_empty", "moves", f"no routine would be left in `{ctx}`"))
    return out


# ---- the semantics an answer makes --------------------------------------------------------------


def _asset(s: Scene, sem: dict[str, Any], e: dict[str, Any]) -> None:
    k, v = e["subject"], e["value"]
    obj = s.facts.by_id().get(k)
    if obj is None or obj.type != "object":
        raise Refused("not_data", f"{k} is no data object")
    rec = dict(sem.get(k) or {})
    asset = dict(rec.get("asset") or {"by": data_view.BY})
    if e["field"] == "kind":
        if v not in data_check.KINDS:
            raise Refused("kind_bad", f"one of {', '.join(data_check.KINDS)}")
        asset["kind"] = v
        if v not in data_check.ELEMENT_KINDS:
            asset.pop("elements", None)
    elif v is None:
        asset.pop("elements", None)
    else:
        try:
            got = json.loads(v)
        except json.JSONDecodeError as exc:
            raise Refused("elements_bad", f"JSON: {exc}") from exc
        found: list[Finding] = []
        size = parse_hex(obj.data["end"]) - parse_hex(obj.data["start"])
        if not isinstance(got, dict) or not set(got) >= {"count", "stride", "index", "meaning"}:
            raise Refused("elements_bad", "an object with count, stride, index and meaning")
        data_check._elements({"kind": asset.get("kind"), "elements": got}, 0, size, found)
        if found:
            raise Refused(found[0].code, found[0].detail)
        asset["elements"] = got
    rec["asset"] = asset
    sem[k] = rec


def _web(s: Scene, sem: dict[str, Any], u: dict[str, Any]) -> None:
    sites = [hx(a) for a in use_sites(s, addr_of(u["cell"]), u["routines"])]
    rec = sem.get(u["cell"]) or {}
    held = rec.get("web") if isinstance(rec.get("web"), list) else []
    keep = [w for w in held or [] if w.get("label") != u["label"]
            and not set(w.get("sites") or []) & set(sites)]  # fmt: skip
    new = {"web": len(keep), "sites": sites, "routines": u["routines"], "label": u["label"],
           "purpose": u["purpose"]}  # fmt: skip
    setter._one(s.ws, s.facts, sem, ("web", u["cell"], json.dumps([*keep, new]), None))


def candidate(s: Scene, ctx: str, answer: dict[str, Any], sem: dict[str, Any]) -> Candidate:
    """`answer` applied to a copy of `sem` (its records of this context as they stand without the
    rewrite); a refused part is a finding and leaves its record as it was."""
    c = Candidate(copy.deepcopy(sem))
    base = s.records
    mine = set(s.subjects(ctx)) | set(settle(s, ctx))
    for k in mine | {e["subject"] for e in answer["edits"]}:
        if k in base:
            c.sem[k] = copy.deepcopy(base[k])
        else:
            c.sem.pop(k, None)

    def note(k: str, why: str) -> None:
        if why not in c.why.setdefault(k, []):
            c.why[k].append(why)

    # (what a byte range is comes first: code takes a routine's kind of name)
    rest = [(i, e) for i, e in enumerate(answer["edits"]) if e["field"] != "label"]
    for i, e in rest:
        if e["field"] != "kind":
            continue
        try:
            _asset(s, c.sem, e)
            note(e["subject"], e["why"])
        except Refused as exc:
            c.found.append(Finding(exc.code, f"edits[{i}]", exc.detail))
    todo = [(f"edits[{i}]", e) for i, e in enumerate(answer["edits"]) if e["field"] == "label"]
    while todo:  # (a name another edit frees is taken after it)
        again = []
        for p, e in todo:
            try:
                setter._one(s.ws, s.facts, c.sem, ("label", e["subject"], e["value"], None))
                note(e["subject"], e["why"])
            except Refused as exc:
                again.append((p, e, exc))
        if len(again) == len(todo):
            c.found += [Finding(x.code, p, x.detail) for p, _e, x in again]
            break
        todo = [(p, e) for p, e, _x in again]
    for i, e in rest:
        if e["field"] == "kind":
            continue
        try:
            if e["field"] == "elements":
                _asset(s, c.sem, e)
            elif e["value"] is None and e["field"] not in KEYED and e["subject"] not in c.sem:
                continue
            else:
                setter._one(s.ws, s.facts, c.sem,
                            (e["field"], e["subject"], e["value"], e["at"]))  # fmt: skip
            note(e["subject"], e["why"])
        except Refused as exc:
            c.found.append(Finding(exc.code, f"edits[{i}]", exc.detail))
    for i, m in enumerate(answer["moves"]):
        try:
            setter._one(s.ws, s.facts, c.sem, ("module", m["subject"], m["to"], None))
            note(m["subject"], m["why"])
        except Refused as exc:
            c.found.append(Finding(exc.code, f"moves[{i}]", exc.detail))
    for i, u in enumerate(answer["uses"]):
        try:
            _web(s, c.sem, u)
            note(u["cell"], u["why"])
        except Refused as exc:
            c.found.append(Finding(exc.code, f"uses[{i}]", exc.detail))
    tabs = whole(answer)["tables"]
    done = ((c.sem.get("_program") or {}).get(s.layer) or {}).get("contexts") or {}
    if tabs or (done.get(ctx) or {}).get("tables"):
        rw = c.sem.setdefault("_program", {}).setdefault(s.layer, {})
        rw["contexts"] = {**done, ctx: {**(done.get(ctx) or {}), "tables": tabs}}
    for k in sorted(c.why):
        now, was = c.sem.get(k) or {}, base.get(k) or {}
        diff = {f: copy.deepcopy(was.get(f)) for f in {*now, *was} - {"written_for", "ai"}
                if now.get(f) != was.get(f)}  # fmt: skip
        if diff:
            c.changed[k] = diff
    return c


def whole(answer: Any) -> Any:
    """The answer with the part an answer without tables leaves out."""
    return {**answer, "tables": answer.get("tables") or []} if isinstance(answer, dict) else answer


def check(answer: Any, s: Scene, ctx: str) -> list[Finding]:
    """Every free finding on an answer for the context (empty: accepted, but for the byte gate,
    `rewrite_write.gate`)."""
    out: list[Finding] = []
    answer = whole(answer)
    schema_findings(answer, SCHEMA, "", out)
    out = out or rewrite_tables.shape(answer)
    if out:
        return out
    if answer["context"] != ctx:
        return [Finding("wrong_subject", "context", f"the answer is for {answer['context']}")]
    out += _cites(s, answer) + _edit_findings(s, ctx, answer) + _covered(s, ctx, answer)
    out += _use_findings(s, ctx, answer) + _move_findings(s, ctx, answer)
    if answer["file_header"] is not None:
        for w in wording.tool_words(" ".join(answer["file_header"].values())):
            out.append(Finding("wording", "file_header", f"{w!r} speaks of the tool"))
    if answer["tables"]:
        out += rewrite_tables.check(s, ctx, answer, s.ws.semantics())
    if not any(f.code == "outside" for f in out):
        out += candidate(s, ctx, answer, s.ws.semantics()).found
    return out

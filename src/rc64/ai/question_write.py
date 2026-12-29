"""The answers to the open questions, written: a layer over the final rewrite.

Every write makes the whole layer again from all the answers there are (`_program.answers.given`),
so a session records a few questions at a time and the order it does so in does not matter. Edits
of the source go through the rewrites' candidate and overlay; the early pages, file headers, terms
and findings are changed by the address the packet gave them. A question with an end leaves the
lists of open questions. One byte gate over everything, one locked write.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from rc64.ai import (
    answers,
    bug_packet,
    deep,
    findings,
    question_check,
    rewrite,
    rewrite_tables,
    rewrite_write,
)
from rc64.ai.overview import Finding
from rc64.ai.questions import EARLY, SETTLED, Item, key_of
from rc64.ai.rewrite_select import Scene
from rc64.facts import Facts
from rc64.semantics import layers, rewritten, tables
from rc64.semantics.lock import locked
from rc64.semantics.lock import write as write_semantics
from rc64.store.workspace import Workspace
from rc64.style import terms

PAGES = (*EARLY, "pokes")
STEP = re.compile(r"([A-Za-z_]+)|\[(\d+)\]")
GONE = object()


def scene(ws: Workspace, facts: Facts | None = None) -> Scene:
    """The program below the answers: as the final rewrite left it, or a deep rewrite that was
    there before any answer."""
    f = tables.apart(facts if facts is not None else Facts.load(ws))
    sem = f.semantics
    prog = sem.get("_program") or {}
    if layers.ANSWERS in prog:
        sem = rewritten.below(sem, layers.ANSWERS)
    if not ((prog.get("rewrite") or {}).get("contexts")):
        raise deep.NotReady("the final rewrite has not been written: run /re-rewrite first")
    s = Scene.of(ws, tables.joined(rewritten.relabel(f, sem)))
    s.layer, s.records = layers.ANSWERS, sem
    return s


def given(sem: dict[str, Any]) -> list[dict[str, Any]]:
    got = ((sem.get("_program") or {}).get(layers.ANSWERS) or {}).get("given")
    return list(got) if isinstance(got, list) else []


def with_new(old: list[dict[str, Any]], new: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The answers there are with `new` in place of those to the same questions."""
    ids = {q for a in new for q in a["questions"]}
    rows = [a for a in old if not ids & set(a["questions"])] + new
    return sorted(rows, key=lambda a: str(a["questions"][0]))


# ---- a text by its address ----------------------------------------------------------------------


def _steps(path: str) -> list[str | int]:
    return [int(m.group(2)) if m.group(2) else m.group(1) for m in STEP.finditer(path)]


def _walk(x: Any, steps: list[str | int]) -> Any:
    for st in steps:
        if isinstance(st, int):
            x = x[st] if isinstance(x, list) and st < len(x) else None
        else:
            x = x.get(st) if isinstance(x, dict) else None
        if x is None:
            return None
    return x


def known_at(s: Scene, at: str) -> Any:
    """What stands at an address a text can be corrected by ("" for a blank field), or None."""
    prog = s.records.get("_program") or {}
    kind, _, path = at.partition(":")
    if kind in EARLY:
        steps = _steps(path)
        got = _walk(prog.get(kind), steps)
        if got is None and at.startswith("overview:identification."):
            return ""
        return got if isinstance(got, str) else None
    if kind == "file":
        ctx, _, f = path.rpartition(".")
        head = (tables.contexts(s.records).get(ctx) or {}).get("file_header") or {}
        return head.get(f)
    if kind == "finding":
        rows = findings.current(s.ws.root, tables.apart(s.facts), today=False)
        return next((r["text"] for r in rows if r["id"] == at), None)
    m = re.fullmatch(r"(\S+) use:(\d+)", at)
    if m:
        web = (s.records.get(m.group(1)) or {}).get("web") or []
        return web[int(m.group(2))].get("purpose") if int(m.group(2)) < len(web) else None
    return None


def _set(rec: dict[str, Any], path: str, value: str | None, proven: bool) -> None:
    """One text of a page's record; None takes the whole entry of a list away."""
    steps = _steps(path)
    if value is None:
        cut = max((i for i, st in enumerate(steps) if isinstance(st, int)), default=None)
        if cut is not None:
            _walk(rec, steps[:cut])[steps[cut]] = GONE
            return
    held: Any = _walk(rec, steps[:-1]) if len(steps) > 1 else rec
    if held is None or held is GONE:
        return
    held[steps[-1]] = value
    if proven and isinstance(held, dict) and held.get("basis") == "lead":
        held["basis"] = "facts"


def _pruned(x: Any) -> Any:
    if isinstance(x, dict):
        return {k: _pruned(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_pruned(v) for v in x if v is not GONE]
    return x


# ---- the layer ----------------------------------------------------------------------------------


def _source(s: Scene, sem: dict[str, Any], rows: list[dict[str, Any]], key: str, at: str,
            over: str | None) -> tuple[dict[str, Any], list[Finding], set[str]]:  # fmt: skip
    """The edits of the source, file by file, each record with what stood before."""
    out: list[Finding] = []
    changed: set[str] = set()
    for ctx, one in sorted(question_check.edits_by_file(s, rows).items()):
        done, bad = deep.absorb(s, one)
        out += bad
        if done["tables"]:
            out += rewrite_tables.check(s, ctx, done, sem)
        c = rewrite.candidate(s, ctx, done, sem)
        out += c.found
        rewrite_write._final(s, ctx, c, set())
        rewrite_write._overlay(s, c, key, at)
        for k in changed - set(c.changed):  # (another file's answer changed it)
            c.sem[k] = sem[k]
        for k in c.changed if over else ():
            c.sem[k]["ai"][layers.ANSWERS]["over"] = over
        changed |= set(c.changed)
        sem = c.sem
    return sem, out, changed


def _uses(s: Scene, sem: dict[str, Any], rows: list[dict[str, Any]], key: str, at: str,
          over: str | None) -> set[str]:  # fmt: skip
    """Second names' purposes: the one text of a record no edit reaches."""
    done = set()
    for x in [x for a in rows for x in a["texts"]]:
        m = re.fullmatch(r"(\S+) use:(\d+)", x["at"])
        if not m or not x["value"]:
            continue
        k, i = m.group(1), int(m.group(2))
        rec = copy.deepcopy(sem[k])
        ai = rec.setdefault("ai", {})
        mine = ai.setdefault(layers.ANSWERS, {"key": key, "at": at, "before": {}})
        if over:
            mine["over"] = over
        mine["before"].setdefault("web", copy.deepcopy((s.records.get(k) or {}).get("web")))
        rec["web"][i]["purpose"] = x["value"]
        sem[k] = rec
        done.add(k)
    return done


def _terms(prog: dict[str, Any], rows: list[dict[str, Any]]) -> None:
    held = prog.get("architecture") or prog.get("overview")
    if not isinstance(held, dict):
        return
    mine = held.setdefault("terms", [])
    for a in rows:
        for t in a["terms"]:
            low = t["term"].strip().lower()
            new = {"term": t["term"], "definition": t["definition"], "not": t["not"],
                   "cites": question_check.cites_of(a, "terminology")}  # fmt: skip
            i = next((i for i, x in enumerate(mine) if x["term"].strip().lower() == low), None)
            if i is not None and not t["not"]:
                new["not"] = mine[i].get("not") or []
            if i is None:
                mine.append(new)
            else:
                mine[i] = {**mine[i], **new}


def _pages(prog: dict[str, Any], rows: list[dict[str, Any]], ended: set[str]) -> dict[str, Any]:
    """The pages' records changed in place; what the changed ones were before."""
    was = {p: copy.deepcopy(prog[p]) for p in PAGES if isinstance(prog.get(p), dict)}
    for a in rows:
        proven = any(x["kind"] != question_check.SOURCE for x in a["proof"])
        for x in a["texts"]:
            page, _, path = x["at"].partition(":")
            if page in EARLY and isinstance(prog.get(page), dict):
                _set(prog[page], path, x["value"], proven)
    for p in was:
        prog[p] = _pruned(prog[p])
        for held in (prog[p], prog[p].get("sketch")):
            if isinstance(held, dict) and isinstance(held.get("open_questions"), list):
                held["open_questions"] = [
                    q for q in held["open_questions"]
                    if bug_packet.question_id(p, str(q["question"])) not in ended]  # fmt: skip
    _terms(prog, rows)
    before = {}
    for p, old in was.items():
        if prog[p] != old:
            before[p] = old
            prog[p][rewritten.ANSWERED] = True
    return before


def _files(s: Scene, prog: dict[str, Any], rows: list[dict[str, Any]]) -> None:
    heads = tables.contexts(s.records)
    mine = prog[layers.ANSWERS].setdefault("contexts", {})
    for x in [x for a in rows for x in a["texts"] if x["at"].startswith("file:")]:
        ctx, _, f = x["at"].removeprefix("file:").rpartition(".")
        rec = mine.setdefault(ctx, {})
        head = rec.get("file_header") or dict((heads.get(ctx) or {}).get("file_header") or {})
        if x["value"]:
            rec["file_header"] = {**head, f: x["value"]}


def record(it: Item, a: dict[str, Any]) -> dict[str, Any]:
    """What is kept of a question with its end, for every later pass."""
    cites = [c for x in a["proof"] for c in x["cites"]]
    cites += [x["look"] for x in [*a["proof"], *a["tried"]] if x["look"]]
    return {"question": it.text, "places": [p.id for p in it.places],
            "subjects": list(dict.fromkeys(key_of(p.subject) for p in it.places)),
            "end": a["end"], "answer": a["answer"], "cites": list(dict.fromkeys(cites)),
            "why": a["why"], "how": how(a)}  # fmt: skip


def how(a: dict[str, Any]) -> str:
    """What ended it: `guess`, `look`, `source` or `code` (the strongest proof a run)."""
    kinds = {x["kind"] for x in a["proof"]}
    if a["end"] != SETTLED:
        return "guess"
    return "look" if question_check.RUN in kinds else "code" if question_check.CODE in kinds \
        else "source"  # fmt: skip


def build(
    s: Scene,
    items: list[Item],
    closed: dict[str, dict[str, Any]],
    rows: list[dict[str, Any]],
    key: str,
) -> tuple[dict[str, Any], list[Finding]]:
    """The semantics with the whole layer, and what is wrong with it."""
    at = answers.now()
    sem = copy.deepcopy(s.records)
    prog = sem.setdefault("_program", {})
    over = layers.OVER_DEEP[1] if layers.DEEP in prog else None
    by = {i.id: i for i in items}
    done: dict[str, Any] = {}
    for a in rows:
        done |= {q: record(by[q], a) for q in a["questions"] if q in by}
    for q, c in closed.items():
        done.setdefault(q, {
            "question": by[q].text, "places": [p.id for p in by[q].places],
            "subjects": list(dict.fromkeys(key_of(p.subject) for p in by[q].places)),
            "end": c["end"], "answer": c["answer"], "cites": list(c["cites"]), "why": None,
            "how": "record"})  # fmt: skip
    prog[layers.ANSWERS] = {
        **({"over": over} if over else {}), "key": key, "written": at,
        "complete": set(by) <= set(done), "given": rows,
        "questions": {q: done[q] for q in by if q in done},
        "findings": {x["at"]: x["value"] for a in rows
                     for x in a["texts"] if x["at"].startswith("finding:")},
    }  # fmt: skip
    sem, bad, changed = _source(s, sem, rows, key, at, over)
    changed |= _uses(s, sem, rows, key, at, over)
    prog = sem["_program"]
    _files(s, prog, rows)
    mine = prog[layers.ANSWERS]
    mine["changed"] = sorted(changed)
    mine["before"] = _pages(prog, rows, {p for q in done.values() for p in q["places"]})
    return sem, bad


def write(s: Scene, items: list[Item], closed: dict[str, dict[str, Any]],
          rows: list[dict[str, Any]], key: str) -> dict[str, Any]:  # fmt: skip
    """The one locked write, the house style and the byte gate first; the layer's record."""
    with locked(s.ws):
        sem, bad = build(s, items, closed, rows, key)
        bad = bad or deep.gate(s, rewrite.Candidate(sem))
        if bad:
            raise rewrite_write.RewriteError(f"{len(bad)} finding(s): answers refused", bad)
        write_semantics(s.ws, sem)
        _vocabulary(s, sem, any(a["terms"] for a in rows))
    return sem["_program"][layers.ANSWERS]  # type: ignore[no-any-return]


# ---- the vocabulary -----------------------------------------------------------------------------


def _vocabulary(s: Scene, sem: dict[str, Any], changed: bool) -> None:
    """TERMINOLOGY.md with the answers' terms; the one the earlier passes were asked with is kept
    beside the store, so their packets do not move."""
    from rc64.ai import architect  # noqa: PLC0415

    restore_terms(s.ws)
    now = terms.find(s.ws.root)
    if changed and now is not None:
        kept = s.ws.root.joinpath(*terms.BEFORE)
        kept.parent.mkdir(parents=True, exist_ok=True)
        kept.write_text(now.read_text(encoding="utf-8"), encoding="utf-8")
        architect.write_terminology(s.ws, sem)


def restore_terms(ws: Workspace) -> None:
    """The vocabulary without the answers."""
    kept, now = ws.root.joinpath(*terms.BEFORE), terms.find(ws.root)
    if kept.is_file() and now is not None:
        now.write_text(kept.read_text(encoding="utf-8"), encoding="utf-8")
        kept.unlink()

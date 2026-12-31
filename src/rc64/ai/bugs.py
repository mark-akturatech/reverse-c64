"""The bug-analyst's answer and its records.

An answer is `{verdicts, settled, open_questions}`. A verdict answers one or more items of the
packet (signals, earlier findings; none for a bug the analyst saw itself) with `bug`, `intended`,
`not_a_bug` or `unsure`. A `bug` says what a player sees, why the code does it and where, and
carries a natural `test` (no overrides), a `forced` one (overrides), both, or why there is none.
`settled` answers open questions the naming passes left on the routine.

`_program.bugs.routines[R]` holds the current answer per routine with each bug's runs and status:
`confirmed` (seen with the program's own start and input), `confirmed_forced`, `suspected` or
`not_reproduced`. Only bugs go to the findings log; a dismissed signal stays here.
"""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

from rc64.ai import answers, bug_packet, claim_tests, docs, docs_packet, questions
from rc64.ai.overview import Finding, schema_findings
from rc64.ai.routine_write import findings_path
from rc64.analyze.util import parse_hex
from rc64.facts import Facts
from rc64.semantics import rewritten
from rc64.semantics.lock import locked
from rc64.semantics.lock import write as write_semantics
from rc64.store.workspace import Workspace

S, SN = "str", "str?"
VERDICTS = ("bug", "intended", "not_a_bug", "unsure")
VERDICT: dict[str, Any] = {
    "items": [S], "verdict": ("enum", VERDICTS), "title": S,
    "visible": ("enum?", ("yes", "no")), "what": S, "why": S, "where": [S], "cites": [S],
}  # fmt: skip
OPTIONAL = ("test", "forced", "untested")
SETTLED = {"question": S, "answer": S, "cites": [S]}
SCHEMA = {
    "verdicts": [dict], "settled": [SETTLED], "open_questions": [{"question": S, "cites": [S]}],
}  # fmt: skip
OPEN = ("suspected", "not_reproduced")


class BugsError(ValueError):
    def __init__(self, msg: str, found: list[Finding] | None = None) -> None:
        super().__init__(msg)
        self.findings = found or []


def check(answer: Any, ws: Workspace, facts: Facts, rid: str) -> list[Finding]:
    """Every fault of an answer (empty: accepted)."""
    out: list[Finding] = []
    if not isinstance(answer, dict):
        return [Finding("schema", "answer", "an object")]
    vs = answer.get("verdicts")
    vs = vs if isinstance(vs, list) else []
    schema_findings({**answer, "verdicts": [] if isinstance(answer.get("verdicts"), list)
                     else None}, {**SCHEMA, "verdicts": [S]}, "", out)  # fmt: skip
    for i, v in enumerate(vs):
        if isinstance(v, dict):
            body = {k: x for k, x in v.items() if k not in OPTIONAL}
            schema_findings(body, VERDICT, f"verdicts[{i}]", out)
        else:
            out.append(Finding("schema", f"verdicts[{i}]", "an object"))
    if out:
        return out
    src = docs.Sources(ws, facts, "bugs")
    want = {s.id for s in bug_packet.routines(ws, facts, also=[rid])[rid]}
    want |= {r["id"] for r in bug_packet.earlier(ws, facts).get(rid, [])}
    got = [x for v in vs for x in v["items"]]
    for x in sorted(want - set(got)):
        out.append(Finding("left_out", "verdicts", f"{x} has no verdict"))
    for x in sorted({x for x in got if x not in want or got.count(x) > 1}):
        out.append(Finding("unknown_item", "verdicts", f"{x} is not an item of the packet, or "
                           "is answered twice"))  # fmt: skip
    qs = {q["id"] for q in bug_packet.questions(ws, facts, rid)}
    cited = [(f"verdicts[{i}]", v["cites"]) for i, v in enumerate(vs)]
    cited += [(f"{k}[{i}]", q["cites"]) for k in ("settled", "open_questions")
              for i, q in enumerate(answer[k])]  # fmt: skip
    for path, cs in cited:
        if not cs:
            out.append(Finding("no_cite", path, "cite the code or fact that shows it"))
        out += [Finding("unknown_cite", path, f"{c!r} is not an id the packet holds")
                for c in cs if not src.ok(c)]  # fmt: skip
    for i, q in enumerate(answer["settled"]):
        if q["question"] not in qs:
            out.append(Finding("unknown_item", f"settled[{i}]", f"{q['question']} is no open "
                               "question of the packet"))  # fmt: skip
    for i, v in enumerate(vs):
        out += _tests(v, f"verdicts[{i}]", src.scripts)
    rows = [(f"verdicts[{i}].{k}", str(v[k])) for i, v in enumerate(vs)
            for k in ("title", "what", "why", "untested") if v.get(k)]  # fmt: skip
    rows += [(f"settled[{i}].answer", q["answer"]) for i, q in enumerate(answer["settled"])]
    rows += [(f"open_questions[{i}].question", q["question"])
             for i, q in enumerate(answer["open_questions"])]  # fmt: skip
    out += questions.refuse_open(facts.semantics, answer["open_questions"], "open_questions")
    return out + docs.prose(rows, ws, facts)


def _tests(v: dict[str, Any], path: str, scripts: set[str]) -> list[Finding]:
    out = []
    natural, forced = v.get("test"), v.get("forced")
    if v["verdict"] != "bug":
        if natural is not None or forced is not None:
            out.append(Finding("test", path, "only a bug carries a test"))
        return out
    if not v["where"] or v.get("visible") is None:
        out.append(Finding("schema", path, "a bug says where, and whether a player would see it"))
    if natural is None and forced is None and not str(v.get("untested") or "").strip():
        out.append(Finding("untested", path, "a bug has a test or the reason none can show it"))
    for key, t in (("test", natural), ("forced", forced)):
        if t is None:
            continue
        out += [Finding("test", f"{path}.{key}", p) for p in claim_tests.problems(t, scripts)]
        kind = (t.get("expect") or {}).get("kind") if isinstance(t, dict) else None
        if kind in ("steady", "avoid") and not t.get("given"):
            out.append(Finding("test", f"{path}.{key}", "something that does not happen is wrong "
                               "only in some state: name the state in `given`"))  # fmt: skip
        if isinstance(t, dict) and claim_tests.forced(t) != (key == "forced"):
            out.append(Finding("test", f"{path}.{key}", "`test` has no overrides and `forced` "
                               "has some"))  # fmt: skip
    return out


# ---- records ----------------------------------------------------------------------------------


def current(sem: dict[str, Any], rid: str) -> dict[str, Any] | None:
    rec = records(sem).get(rid)
    return rec if isinstance(rec, dict) else None


def records(sem: dict[str, Any]) -> dict[str, Any]:
    b = docs_packet.program(sem).get("bugs")
    got = b.get("routines") if isinstance(b, dict) else None
    return got if isinstance(got, dict) else {}


def bug_id(rid: str, title: str) -> str:
    return "bug-" + hashlib.sha256(f"{rid}\0{title}".encode()).hexdigest()[:8]


def text_of(v: dict[str, Any]) -> str:
    return f"{v['title']}. {v['what']} {v['why']}"


def _same(t: Any) -> str:
    return json.dumps(t, sort_keys=True)


def write(ws: Workspace, facts: Facts, rid: str, answer: dict[str, Any], key: str,
          base_key: str) -> dict[str, Any]:  # fmt: skip
    """Store the checked answer as the routine's record; its new bugs go to the findings log."""
    found = check(answer, ws, facts, rid)
    if found:
        raise BugsError(f"{len(found)} finding(s): answer refused", found)
    with locked(ws):
        sem = ws.semantics()
        prev = current(sem, rid)
        if prev is not None and prev["key"] == key:
            rec = prev
        else:
            old = {_same(v.get(t)): v[f"{t}_result"] for v in (prev or {}).get("verdicts", [])
                   for t in ("test", "forced") if v.get(f"{t}_result")}  # fmt: skip
            body = copy.deepcopy(answer)
            for v in body["verdicts"]:
                v["id"] = bug_id(rid, v["title"])
                for t in ("test", "forced"):
                    if v.get(t) is not None and _same(v[t]) in old:
                        v[f"{t}_result"] = old[_same(v[t])]
            hist = [*(prev or {}).get("history", [])]
            if prev is not None:
                hist.append({k: prev[k] for k in ("version", "key")})
            rec = {"version": int((prev or {}).get("version", 0)) + 1, "status": "draft",
                   **rewritten.on_final(facts), "authority": "inferred",
                   "prompt_version": bug_packet.PROMPT_VERSION,
                   "key": key, "base_key": base_key, "round": 1 if key == base_key else 2,
                   **body, "fix": (prev or {}).get("fix"), "history": hist}  # fmt: skip
        _settle_status(rec)
        _put(ws, sem, rid, rec)
    _log(ws, rid, rec)
    return rec


def _put(ws: Workspace, sem: dict[str, Any], rid: str, rec: dict[str, Any]) -> None:
    prog = dict(sem.get("_program") or {})
    prog["bugs"] = {"routines": dict(sorted({**records(sem), rid: rec}.items()))}
    sem["_program"] = prog
    write_semantics(ws, sem)


def _log(ws: Workspace, rid: str, rec: dict[str, Any]) -> None:
    p = findings_path(ws.root)
    p.parent.mkdir(parents=True, exist_ok=True)
    have = p.read_text(encoding="utf-8") if p.is_file() else ""
    with p.open("a", encoding="utf-8") as fh:
        for v in rec["verdicts"]:
            if v["verdict"] != "bug" or any(x.startswith("finding:") for x in v["items"]):
                continue  # (an earlier finding keeps its line: the view joins the verdict to it)
            row = {"kind": "bug", "subject": rid, "key": rec["key"], "pass": "bugs",
                   "bug": v["id"], "text": text_of(v), "cites": v["cites"]}  # fmt: skip
            line = json.dumps(row, sort_keys=True, ensure_ascii=False)
            if line not in have:
                fh.write(line + "\n")


def status(v: dict[str, Any]) -> tuple[str, str]:
    """(status, why) of a bug from its runs."""
    nat, forced = v.get("test_result"), v.get("forced_result")
    if nat and nat["verdict"] == "confirmed":
        return "confirmed", nat["reason"]
    if forced and forced["verdict"] == "confirmed":
        return "confirmed_forced", forced["reason"]
    if forced and forced["verdict"] == "refuted":
        return "not_reproduced", forced["reason"]
    last = forced or nat
    return "suspected", last["reason"] if last else str(v.get("untested") or "not run yet")


def _settle_status(rec: dict[str, Any]) -> None:
    for v in rec["verdicts"]:
        if v["verdict"] == "bug":
            v["bug_status"], v["bug_why"] = status(v)


def ahead(ws: Workspace, sem: dict[str, Any], store: answers.Store, rids: list[str]) -> None:
    """The runs `test` will ask for, made side by side: the natural tests (and the forced ones of
    the bugs that have no other), then the forced ones of what those did not confirm."""
    vs = [v for r in rids for v in (current(sem, r) or {}).get("verdicts", [])
          if v["verdict"] == "bug"]  # fmt: skip
    first = [(v["id"], t) for v in vs if (t := v.get("test") or v.get("forced")) is not None]
    claim_tests.ahead(ws, store, first)
    if answers.mode() == "replay":
        return
    claim_tests.ahead(ws, store, [
        (v["id"], v["forced"]) for v in vs if v.get("test") and v.get("forced")
        and claim_tests.result(ws, store, v["id"], v["test"], bug=True)["verdict"] != "confirmed"
    ])  # fmt: skip


def test(ws: Workspace, facts: Facts, store: answers.Store, rid: str) -> list[dict[str, Any]]:
    """Run the routine's tests, the natural one first and the forced one when that does not
    confirm; set each bug's status and the fix round. Gives the runs made (or restored)."""
    rec = copy.deepcopy(current(facts.semantics, rid))
    if rec is None:
        return []
    ran, refuted = [], []
    for v in rec["verdicts"]:
        if v["verdict"] != "bug":
            continue
        for t in ("test", "forced"):
            if v.get(t) is None or (t == "forced" and status(v)[0] == "confirmed"):
                continue
            res = claim_tests.result(ws, store, v["id"], v[t], bug=True)
            v[f"{t}_result"] = res
            ran.append({"bug": v["id"], "test": t, **res})
        if status(v)[0] not in OPEN:
            continue
        for t in ("test", "forced"):  # (a natural test refuted: its input or its cell was wrong)
            res = v.get(f"{t}_result") or {}
            if res.get("empty") or res.get("verdict") == "refuted":
                refuted.append({"bug": v["title"], "test": v[t], "verdict": res["reason"],
                                "patched": patched(facts, v[t]),
                                "run": res.get("run"), "watched": res.get("watched")})  # fmt: skip
    if rec["round"] == 1:
        rec["fix"] = {"base_key": rec["base_key"], "refuted": refuted} if refuted else None
    _settle_status(rec)
    with locked(ws):
        _put(ws, ws.semantics(), rid, rec)
    return ran


def patched(facts: Facts, t: dict[str, Any]) -> list[str]:
    """What each override of a test changed: an instruction's opcode, value or branch, or data."""
    out, ins = [], facts.ins()
    for o in claim_tests.overrides(t):
        a = parse_hex(o["cell"])
        at = next((x for x in (a, a - 1, a - 2) if x in ins and x + int(ins[x]["len"]) > a), None)
        if at is None:
            out.append(f"{o['cell']}: a byte of data")
            continue
        part = ("the opcode" if at == a else "the distance of the branch"
                if ins[at]["mode"] == "rel" else "the operand")  # fmt: skip
        out.append(f"{o['cell']}: {part} of the {ins[at]['mn']} at ${at:04X}")
    return out


def hunted(sem: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Bug id and answered finding id -> its verdict record (what the findings view joins)."""
    out = {}
    for rec in records(sem).values():
        for v in rec.get("verdicts") or []:
            out[v["id"]] = v
            out.update({x: v for x in v["items"] if x.startswith("finding:")})
    return out


def settled(sem: dict[str, Any]) -> set[str]:
    """The open questions the hunt answered."""
    return {q["question"] for rec in records(sem).values() for q in rec.get("settled") or []}

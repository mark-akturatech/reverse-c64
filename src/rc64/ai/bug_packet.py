"""The bug-analyst's packet, one per routine: its code with states, runs and
context, its draft and its neighbours' drafts, every signal with the facts it rests on, the bugs
the naming passes logged on it, its open questions, and the input scripts a test may use.
Deterministic; tool names in the keyed text, today's names in the agent's file."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from typing import Any

from rc64.ai import bug_signals, docs_packet, findings
from rc64.analyze.util import parse_hex
from rc64.facts import Facts
from rc64.store.workspace import Workspace

TASK = "bugs"
PROMPT_VERSION = "bugs/1"
READER = re.compile(r"^;\s+reads\s")  # (`reads+writes` stays)
HEAD = (
    "Judge every signal and every earlier finding below, with the code in hand: is it a bug of "
    "the original program? A signal is only a place where the facts leave room for one. You may "
    "add a bug you see in this routine yourself (`items` empty)."
)


def question_id(subject: str, text: str) -> str:
    return "question:" + hashlib.sha256(f"{subject}\0{text}".encode()).hexdigest()[:8]


def earlier(ws: Workspace, facts: Facts, today: bool = True) -> dict[str, list[dict[str, Any]]]:
    """Routine -> the bugs the naming passes logged on it."""
    out: dict[str, list[dict[str, Any]]] = {}
    for r in findings.current(ws.root, facts, today=today):
        if r["kind"] == "bug" and not r.get("bug") and r["subject"].startswith("r:"):
            out.setdefault(r["subject"], []).append(r)
    return out


def routines(ws: Workspace, facts: Facts, cfg: Any = None,
             also: Iterable[str] = ()) -> dict[str, list[bug_signals.Signal]]:  # fmt: skip
    """The routines to ask, strongest first: a signal at or above the threshold, an earlier bug
    finding, a written answer, or named by hand (`also`: read with no lead); each with all its
    signals."""
    from rc64.ai import bugs  # noqa: PLC0415

    fac = bug_signals.factors(cfg)
    rows, _miss = bug_signals.compute(facts, fac)
    out = bug_signals.by_routine(rows, int(fac["threshold"]))
    asked = set(earlier(ws, facts, today=False)) | set(bugs.records(facts.semantics)) | set(also)
    for rid in sorted(asked):
        out.setdefault(rid, [s for s in rows if s.routine == rid])
    return out


def questions(ws: Workspace, facts: Facts, rid: str) -> list[dict[str, Any]]:
    from rc64.ai.questions import ended_places  # noqa: PLC0415

    return [{**q, "id": question_id(q["subject"], q["question"])}
            for q in docs_packet.open_questions(ws, facts.semantics, every=True)
            if q["subject"] == rid
            and question_id(rid, q["question"]) not in ended_places(facts.semantics)]  # fmt: skip


def _facts(facts: Facts, sigs: list[bug_signals.Signal]) -> list[str]:
    by = facts.by_id()
    out = []
    for c in dict.fromkeys(c for s in sigs for c in s.cites):
        if c in by:
            out.append(f"[{c}] {json.dumps(by[c].data, sort_keys=True)}")
    return out or ["none"]


def _listing(ws: Workspace, facts: Facts, rid: str) -> list[str]:
    """The routine's listing with only the state its own instructions read, and of the other
    routines that use its cells the ones that write them (a reader puts no bad value there)."""
    from rc64.ai import routine_packet  # noqa: PLC0415

    reads = routine_packet._reads(facts, rid)
    head, *body = docs_packet.listing_lines(ws, facts, [rid])
    text = "\n".join(routine_packet.trim_state(t, reads) for t in body)
    return [head, *(ln for ln in text.split("\n") if not READER.match(ln))]


def base(ws: Workspace, facts: Facts, rid: str) -> str:
    from rc64.ai.overview_packet import _scrub  # noqa: PLC0415
    from rc64.semantics.shown import for_packet, in_packet_file, names_of  # noqa: PLC0415

    seen = for_packet(facts)
    today = in_packet_file()
    sigs = routines(ws, facts, also=[rid])[rid]
    names = names_of(facts) if today else None

    def said(t: str) -> str:
        return names.text(t) if names else t

    def draft(r: str) -> str:
        rec = seen.get(r) or {}
        return f"{r} {rec.get('label') or '(no name)'}: {rec.get('purpose') or '-'}"

    edges = [e for g in facts.of("call_graph") for e in g.data["edges"]]
    callees = sorted({b for a, b in edges if a == rid})
    callers = sorted({a for a, b in edges if b == rid})
    mine = seen.get(rid) or {}
    rows = earlier(ws, facts, today).get(rid, [])
    qs = questions(ws, facts, rid)
    from rc64.ai.questions import answer_lines  # noqa: PLC0415

    told = [said(x) for x in answer_lines(seen, only=rid)]
    lines = [
        f"# rc64 bug packet ({PROMPT_VERSION}): {rid}", HEAD, "",
        f"## signals ({len(sigs)}; answer each by its id)",
        *([f"[{s.id}] strength {s.strength} ({s.certainty}, {s.consequence}, {s.reach}): "
           f"{said(s.why)} [{', '.join(s.cites)}]" for s in sigs] or ["none"]), "",
        "## the facts the signals rest on", *_facts(facts, sigs), "",
        "## earlier findings (bugs logged while naming; answer each by its id)",
        *([f"[{r['id']}] {r['text']} [{', '.join(r['cites'])}]" for r in rows] or ["none"]), "",
        "## open questions of this routine (put the ones the code or a test answers in `settled`)",
        *([f"[{q['id']}] {said(q['question'])} [{', '.join(q['cites'])}]" for q in qs]
          or ["none"]), "",
        *(["## answered since (every question of the program has an answer: ask none again)", *told,
           ""] if told else []),
        "## draft (this routine)", draft(rid), said(str(mine.get("header") or "")), "",
        "## drafts: callees", *([draft(r) for r in callees] or ["none"]), "",
        "## drafts: callers", *([draft(r) for r in callers] or ["none"]), "",
        *docs_packet.terminology_lines(ws, seen), "",
        *_listing(ws, facts, rid), "",
        *docs_packet.script_lines(ws),
    ]  # fmt: skip
    return _scrub("\n".join(lines) + "\n", ws)


def fix_lines(sem: dict[str, Any], rid: str, base_key: str) -> list[str]:
    rec = (docs_packet.program(sem).get("bugs") or {}).get("routines", {}).get(rid)
    fix = rec.get("fix") if isinstance(rec, dict) else None
    if not isinstance(fix, dict) or fix.get("base_key") != base_key or not fix.get("refuted"):
        return []
    return ["## fix round: these tests of your earlier answer were refuted on VICE, or their "
            "run does not show the fault (`watched`: what the cells held). The "
            "answer file holds that answer: correct each bug (its text, its verdict or its test) "
            "there and leave everything else as it is; one refuted again is not reproduced.",
            *(json.dumps(r, indent=1, sort_keys=True) for r in fix["refuted"])]  # fmt: skip


def build(ws: Workspace, facts: Facts, rid: str, base_key: str | None = None) -> str:
    """The packet with its fix round (`base_key` as in `docs_packet.build`)."""
    from rc64.ai import answers  # noqa: PLC0415

    text = base(ws, facts, rid)
    fix = fix_lines(facts.semantics, rid, base_key or answers.key(TASK, text, PROMPT_VERSION))
    return text + ("\n" + "\n".join(fix) + "\n" if fix else "")


def rid_of(text: str, facts: Facts) -> str:
    """`$0A56`, `0A56` or `r:$0A56` as the routine's id."""
    rid = f"r:${parse_hex(text.removeprefix('r:')):04X}"
    if rid not in facts.by_id():
        raise ValueError(f"no routine at {rid[2:]}")
    return rid

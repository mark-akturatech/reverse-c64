"""The architect's packet: the whole program as the earlier passes left
it, deterministic, for one `program-architect` call.

Sections: the overview (identification and sketch: hypotheses), `TERMINOLOGY.md`, every routine
(draft name, status, side, size, frames seen, callees, purpose), the state machines and dispatch
tables with their states' targets, the named variables and data objects, the program digest
(facts, with the tools' names), the KB layer per subsystem (`program_kb`), the names the house
style questions (banned synonyms and words that are no term), and the architect queue (items
the routine pass could not settle). Names in prose are today's (`shown`); the facts' own names
are the tools' (`tool_named`), so `rc64 analyze` taking drafts into the facts moves nothing.
Never the workspace or input name.
"""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

from rc64.ai import program_kb, reconcile, routine_packet
from rc64.ai.overview_packet import _digest, _scrub, routine_rows
from rc64.analyze.util import parse_hex
from rc64.facts import Facts
from rc64.store.workspace import Workspace

TASK = "architect"
SUBJECT = "program"
PROMPT_VERSION = "architect/1"
STYLE_RULES = ("banned_synonym", "unknown_word")


def _name(sem: dict[str, Any], tool: dict[int, str], key: str) -> str:
    rec = sem.get(key) or {}
    lab = rec.get("label") if isinstance(rec, dict) else None
    try:
        a = parse_hex(key.split("$", 1)[1])
    except (IndexError, ValueError):
        return str(lab or key)
    return str(lab or tool.get(a) or key)


def routine_lines(facts: Facts, sem: dict[str, Any], tool: dict[int, str]) -> list[str]:
    rows = routine_rows(facts)
    out = [f"## routines: {len(rows)} (id, name (status), side, instructions, frames seen in the "
           "profile, callees; then its purpose)"]  # fmt: skip
    for r in rows:
        rec = sem.get(r["id"]) or {}
        st = rec.get("status") or ("tool" if not rec.get("label") else "draft")
        parts = [f"{r['id']} {_name(sem, tool, r['id'])} ({st})", f"ins {r['ins']}"]
        if r["side"]:
            parts.append(f"side {r['side']}")
        if r["frames"] is not None:
            parts.append(f"frames {r['frames']}")
        calls = [c if c.startswith("r:") else f"r:{c}" for c in r["calls"]]
        if calls:
            parts.append("calls " + ", ".join(_name(sem, tool, c) for c in calls))
        out.append("  ".join(parts))
        if rec.get("purpose"):
            out.append(f"    {rec['purpose']}")
    return out


def state_lines(facts: Facts, sem: dict[str, Any], tool: dict[int, str]) -> list[str]:
    """State machines and dispatch tables, each state with its handler's name."""
    sms = facts.of("state_machine")
    out = [f"## state machines: {len(sms)} (cite the state_machine id; a state is its index "
           "value; each target's routine is named)"]  # fmt: skip
    owner = _owners(facts)
    for s in sms:
        d = s.data
        bound = (d.get("bound") or {}).get("count")
        head = (f"{s.id} [{s.authority}] form {d.get('form')}, cell {d.get('cell')}"
                + (f", table {d['table']}" if d.get("table") else "")
                + (f", {bound} states ({(d.get('bound') or {}).get('basis')})" if bound else "")
                + f", sites {', '.join(d.get('sites') or []) or '-'}")  # fmt: skip
        out.append(head)
        for st in d.get("states") or []:
            tgt = str(st.get("target") or "")
            rid = owner.get(parse_hex(tgt)) if tgt else None
            where = f"{tgt} in {rid} {_name(sem, tool, rid)}" if rid else tgt or "-"
            val = st.get("index", st.get("value"))
            out.append(f"  state {val}: {where}")
    dts = facts.of("dispatch_table")
    out.append(f"## dispatch tables: {len(dts)} (cite the dispatch_table id)")
    for t in dts:
        d = t.data
        tg = []
        for x in d.get("targets") or []:
            rid = owner.get(parse_hex(x))
            tg.append(f"{x} ({_name(sem, tool, rid)})" if rid else x)
        out.append(
            f"{t.id} cell {d.get('cell') or '-'}, index {d.get('index')}, "
            f"{d.get('count')} entries, site {d.get('site')}: " + (", ".join(tg) or "-")
        )
    return out


def _owners(facts: Facts) -> dict[int, str]:
    """Instruction address -> the routine whose blocks hold it."""
    blocks = {b.data["start"]: b.data for b in facts.of("block")}
    out: dict[int, str] = {}
    for r in facts.of("routine"):
        for b in r.data["blocks"]:
            for a in blocks.get(b, {}).get("ins", []):
                out.setdefault(parse_hex(a), r.id)
    return out


def named_lines(sem: dict[str, Any]) -> list[str]:
    """Named variables (`v:` keys and variable data objects) and data objects."""
    var, dat = [], []
    for k in sorted(sem, key=_addr):
        rec = sem[k]
        if not isinstance(rec, dict) or not rec.get("label") or k.startswith(("r:", "l:", "_")):
            continue
        asset = rec.get("asset") if isinstance(rec.get("asset"), dict) else None
        purpose = rec.get("purpose") or ""
        if k.startswith("v:") or (asset is None and k.startswith(("d:", "u:"))):
            var.append(f"{k} {rec['label']}: {purpose}")
        else:
            kind = (asset or {}).get("kind") or "-"
            dat.append(f"{k} {rec['label']} ({kind}): {purpose}")
    return [
        f"## variables: {len(var)} named cells",
        *var,
        "",
        f"## data: {len(dat)} named objects (kind as the data pass settled it)",
        *dat,
    ]


def _addr(k: str) -> tuple[int, str]:
    try:
        return parse_hex(k.split("$", 1)[1][:4]), k
    except (IndexError, ValueError):
        return 1 << 20, k


def style_lines(ws: Workspace, facts: Facts) -> list[str]:
    """The house style's questions about words, grouped by word: banned synonyms in names and
    prose, and label words that are no term, abbreviation or KB word."""
    from rc64.style import report, terms  # noqa: PLC0415

    found = report.workspace(facts, terms.load(terms.asked(ws.root)))
    by: dict[tuple[str, str], list[str]] = defaultdict(list)
    for f in found:
        if f.rule in STYLE_RULES:
            word = f.detail.split("'")[1] if "'" in f.detail else f.detail
            by[(f.rule, word)].append(f.key)
    out = [f"## words in question: {len(by)} (rc64 style: banned synonyms and words that are "
           "no term; add a term, map the word to a term, or rename)"]  # fmt: skip
    for (rule, word), keys in sorted(by.items()):
        out.append(f"{rule} {word!r}: {len(keys)} use(s): {', '.join(dict.fromkeys(keys))}")
    return out


def terminology_lines(ws: Workspace, sem: dict[str, Any]) -> list[str]:
    """TERMINOLOGY.md without the architect's own terms (its answer, not its input: a write
    would move its own packet), the overview's seeded term shown where the architect's
    replaced one."""
    from rc64.ai.brief import terms_of  # noqa: PLC0415
    from rc64.ai.questions import written  # noqa: PLC0415

    program = sem.get("_program") or {}
    arch = program.get("architecture") if isinstance(program.get("architecture"), dict) else {}
    ov = program.get("overview") if isinstance(program.get("overview"), dict) else {}
    own = {str(t.get("term", "")).strip().lower() for t in (arch or {}).get("terms") or []}
    seeded = {str(t.get("term", "")).strip().lower(): t for t in (ov or {}).get("terms") or []}
    rows = []
    for t in terms_of(ws, asked=not written(sem)):
        if t.name.strip().lower() not in own:
            rows.append(f"- {t.name}: {t.definition}")  # (a `Not:` sentence included)
        elif (o := seeded.get(t.name.strip().lower())) is not None:
            nots = " Not: " + ", ".join(x.strip() for x in o["not"]) + "." if o.get("not") else ""
            rows.append(f"- {str(o['term']).strip()}: {o.get('definition', '')}{nots}")
    return ["## terminology (TERMINOLOGY.md; cite `terminology`)", *(rows or ["none"])]


def build(ws: Workspace, facts: Facts) -> str:
    from rc64.semantics.shown import for_packet  # noqa: PLC0415

    seen = for_packet(facts)  # (today's names in stored prose)
    bare, _back = routine_packet.tool_named(facts)
    tool = bare.labels()
    ov = (seen.get("_program") or {}).get("overview")
    ovj = ({k: ov.get(k) for k in ("identification", "sketch")} if isinstance(ov, dict)
           else None)  # fmt: skip
    lines = [
        f"# rc64 architect packet ({PROMPT_VERSION})",
        "The whole program as the earlier passes left it. Cite `overview`, `terminology`, the fact "
        "ids in brackets or printed here, and kb: entries.",
        "",
        "## overview (draft; cite `overview`)",
        json.dumps(ovj, indent=1, ensure_ascii=False, sort_keys=True),
        "",
        *terminology_lines(ws, facts.semantics),
        "",
        *routine_lines(bare, seen, tool),
        "",
        *state_lines(bare, seen, tool),
        "",
        *named_lines(seen),
        "",
        "## program digest (facts; tool names)",
        *_digest(bare),
        "",
        *program_kb.lines(bare, seen, by="overview"),
        "",
        *style_lines(ws, facts),
        "",
        "## architect queue (items the routine pass could not settle: resolve each)",
    ]
    its = reconcile.items(ws, facts.semantics)
    lines += [reconcile.item_text(it) for it in its] or ["none"]
    return _scrub("\n".join(lines) + "\n", ws)

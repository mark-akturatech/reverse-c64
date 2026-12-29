"""The routine packet: what one routine's answer may depend on.

Facts (the `rc64 show routine` listing and context, built with the semantics left out and the
entry state cut to the cells the routine reads), the computed ABI, the current drafts of its
callees, the program's draft overview, `TERMINOLOGY.md`, the relevant research leads and the
pictures from the frames it first ran. Never the routine's own record (writing it would change
its own key) and never the workspace or input name. Deterministic for the same records.
"""

from __future__ import annotations

import dataclasses
import json
import re
from typing import Any

from rc64 import show
from rc64.ai import code_labels, library, routine_queue
from rc64.ai.overview_packet import _scrub, _sha, routine_rows
from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.semantics import name_against
from rc64.store.records import Record
from rc64.store.workspace import Workspace
from rc64.style import terms as style_terms

TASK = "routine"
PROMPT_VERSION = "routines/1"
BRIEF_START = "## program brief"
# the whole-program overview text: outside the answer key like the brief, so an
# overview revision re-asks only the routines whose own overview lines change
OVERVIEW_START = "## program (draft overview"
OVERVIEW_END = "## end of program overview"
BRIEF_END = "## end of brief"
TECH_START = "## techniques (computed matches"
TECH_END = "## end of techniques"
REVIEW_START = "## this routine's review items"
REVIEW_END = "## end of review items"
STATE_ROW = 6
STOP = {
    "with", "that", "this", "from", "into", "when", "each", "they", "their", "there", "which",
    "have", "will", "only", "then", "than", "also", "game", "player", "players", "program",
    "screen", "until", "after", "before", "while", "where", "what", "your", "over", "more",
}  # fmt: skip
HEAD = (
    "Cite fact ids as rc64 prints them: r:$XXXX (a routine), ins:$XXXX (any instruction), "
    "xref:$XXXX (keyed by the address of the accessing instruction), summary:$XXXX, "
    "run_picture:<script>:<frame>, text_value:d:$XXXX, irq_handler:$XXXX, loop:..., and the ids "
    "listed under `## ids`; unknowns ids as printed, `overview`, `research:N` (a lead or a brief "
    "line's source) or `kb:<what you looked up>`. Drafts and leads are hypotheses, not facts."
)


def sig_words(text: str) -> set[str]:
    return {w for w in (x.lower() for x in re.findall(r"[A-Za-z]+", text)) if len(w) >= 4} - STOP


def _rid(facts: Facts, target: str) -> str:
    rid = target if target.startswith("r:") else f"r:{hx(parse_hex(target))}"
    if not any(r.id == rid for r in facts.of("routine")):
        raise KeyError(f"no routine {rid}")
    return rid


# ---- sections ---------------------------------------------------------------------------------


def overview_lines(sem: dict[str, Any]) -> list[str]:
    """The overview's identification, summary and phases, between markers the key leaves out."""
    ov = (sem.get("_program") or {}).get("overview")
    if not isinstance(ov, dict):
        return [f"{OVERVIEW_START}: none yet)", OVERVIEW_END]
    i, sk = ov.get("identification", {}), ov.get("sketch", {})
    title = f" {i.get('title')!r}" if i.get("title") else ""
    return [
        f"{OVERVIEW_START} version {ov.get('version')}; hypotheses) [overview]",
        f"identification: {i.get('status')}{title}" + (f", {i['kind']}" if i.get("kind") else ""),
        f"summary: {sk.get('summary', '-')}",
        "phases: " + (", ".join(p["name"] for p in sk.get("phases", [])) or "-"),
        OVERVIEW_END,
    ]


def overview_version(sem: dict[str, Any]) -> int | None:
    ov = (sem.get("_program") or {}).get("overview")
    return ov.get("version") if isinstance(ov, dict) else None


def program_lines(sem: dict[str, Any], rid: str) -> tuple[list[str], set[str]]:
    """The overview (outside the key) and the subsystems naming `rid` (inside it)."""
    out = overview_lines(sem)
    ov = (sem.get("_program") or {}).get("overview")
    sk = ov.get("sketch", {}) if isinstance(ov, dict) else {}
    words: set[str] = set()
    mine = [s for s in sk.get("subsystems", []) if rid in s.get("routines", [])]
    out.append("## the overview on this routine [overview]")
    for s in mine:
        out.append(f"subsystem naming this routine: {s['name']}: {s['claim']}")
        words |= sig_words(f"{s['name']} {s['claim']}")
    if not mine:
        out.append("subsystem naming this routine: none")
    return out, words


def terminology_lines(ws: Workspace) -> list[str]:
    path = style_terms.asked(ws.root)
    items = style_terms.parse(path.read_text(encoding="utf-8")) if path is not None else []
    if not items:
        return ["## terminology: none (use plain words; no TERMINOLOGY.md terms yet)"]
    out = [f"## terminology (TERMINOLOGY.md, {len(items)} terms: use these words, never a Not:)"]
    for t in items:
        nots = f" Not: {', '.join(t.banned)}." if t.banned else ""
        out.append(f"- {t.name}: {t.definition.split(' Not:')[0].strip()}{nots}")
    return out


def lead_lines(sem: dict[str, Any], words: set[str], cells: set[int]) -> list[str]:
    """Research items that meet the routine's own words (two or more significant words, or its
    term) or poke a cell it touches."""
    rs = (sem.get("_program") or {}).get("research")
    items = rs.get("items", []) if isinstance(rs, dict) and rs.get("status") == "draft" else []
    if not items:
        return ["## research leads: none"]
    picked: list[str] = []
    for n, it in enumerate(items):
        poke = it.get("poke") or {}
        hit = False
        m = re.search(r"\$?([0-9A-Fa-f]{4})\b", str(poke.get("address") or ""))
        if m and int(m.group(1), 16) in cells:
            hit = True
        term = (it.get("term") or "").lower()
        if term and sig_words(term) and sig_words(term) <= words:
            hit = True
        if len(sig_words(it.get("claim", "")) & words) >= 2:
            hit = True
        if hit:
            p = (
                f" (poke {poke.get('address')}={poke.get('value')}: {poke.get('effect')})"
                if poke
                else ""
            )
            picked.append(f"[research:{n}] ({it.get('section')}) {it.get('claim')}{p}")
    out = [f"## research leads (draft, from the web: untrusted; {len(picked)} of {len(items)} "
           "meet this routine's words)"]  # fmt: skip
    out += picked or ["none relevant"]
    return out


def brief_lines(sem: dict[str, Any]) -> list[str]:
    """The program brief, between markers: the answer key leaves it out, so a
    later brief revision re-asks no routine (its version is recorded beside each answer)."""
    rec = (sem.get("_program") or {}).get("brief")
    if not isinstance(rec, dict):
        return []
    from rc64.ai import brief  # noqa: PLC0415

    return [
        f"{BRIEF_START} (draft version {rec.get('version')}; hypotheses with their sources)",
        *brief.text_lines(rec),
        BRIEF_END,
    ]


def brief_version(sem: dict[str, Any]) -> int | None:
    rec = (sem.get("_program") or {}).get("brief")
    return rec.get("version") if isinstance(rec, dict) else None


def _cut(text: str, start: str, end: str) -> str:
    a = text.find(start)
    if a < 0:
        return text
    b = text.find(end, a)
    if b < 0:
        return text
    rest = text[b + len(end) + 1 :]
    return text[:a] + (rest[1:] if rest.startswith("\n") else rest)  # (and its blank line)


def keyed(text: str) -> str:
    """The packet as the answer key sees it: without the brief section, the
    whole-program overview text (a routine's own overview lines stay) and the
    technique matches' text (the key records the entries they rest on and their grades instead,
    so a routine is asked again only when its matches change), and the routine's
    own review items (derived from earlier attempts, shown so a re-ask sees what was tried;
    they never re-ask a routine by themselves)."""
    text = _cut(_cut(text, BRIEF_START, BRIEF_END), OVERVIEW_START, OVERVIEW_END)
    text = _cut(text, code_labels.START, code_labels.END)  # (the listing says where they are)
    text = _cut(text, library.START, library.END)  # (the key lists the leads)
    return _cut(_cut(text, TECH_START, TECH_END), REVIEW_START, REVIEW_END)


def id_lines(facts: Facts, rid: str) -> list[str]:
    """Ids a model cannot guess from the listing: the routine's known algorithms and the
    profiles of the cells it reads or writes."""
    algos = [m.id for m in facts.of("algorithm_match") if m.data["routine"] == rid]
    cells = _touched(facts, rid)
    profs = [p.id for p in facts.of("cell_profile") if parse_hex(p.data["cell"]) in cells]
    return [
        "## ids (besides the forms above)",
        "algorithm_match: " + (" ".join(algos) or "-"),
        "cell_profile: " + (" ".join(profs) or "-"),
    ]


def _digest(facts: Facts, rid: str) -> Any:
    from rc64.ai import routines  # noqa: PLC0415

    return routines.routine_digest(facts, rid)


def kb_lines(facts: Facts, rid: str) -> list[str]:
    """The compact KB layer (`rc64 kb digest`): one decoded line per chip register,
    ROM entry or vector access and value, the topic concepts that fire and the leads the touched
    records link. The full cards stay on demand (`rc64 kb addr`, `topic`, `snippet`)."""
    head = (
        "## KB digest (rc64 kb digest; cite kb:<entry>, e.g. kb:c64:D016, kb:topic:<id>; "
        "full cards: rc64 kb addr <addr> | rc64 kb topic <id> | rc64 kb snippet <id>)"
    )
    dg = _digest(facts, rid)
    if dg is None:
        return [f"{head}: no knowledge base"]
    return [head, dg.text()]


def technique_lines(facts: Facts, rid: str) -> list[str]:
    """The technique matches, between markers the key leaves out."""
    dg = _digest(facts, rid)
    if dg is None:
        return []
    return [
        f"{TECH_START}: the KB's snippets and re_signals against this routine's code features; "
        "strength computed by rc64, never a model)",
        dg.techniques_text(),
        TECH_END,
    ]


def kb_key(facts: Facts, rid: str) -> str:
    """The digest's selection with each entry's hash: part of the routine key, so a KB change
    re-asks only the routines whose selected entries changed (`Digest.changed_since`)."""
    dg = _digest(facts, rid)
    if dg is None:
        return "{}"
    matches = dg.match_entries()
    return json.dumps({**dg.hashes, **({"matches": matches} if matches else {})}, sort_keys=True)


def key_text(facts: Facts, rid: str, full: str) -> str:
    """What the answer-store key covers: the packet without its brief, plus the
    digest's entry hashes."""
    lib = library.key_lines(full)  # (none without a lead: the key is as before)
    return keyed(full) + "\n## kb entries\n" + kb_key(facts, rid) + "".join(f"\n{x}" for x in lib)


def key(facts: Facts, rid: str, full: str) -> str:
    from rc64.ai import answers  # noqa: PLC0415

    return answers.key(TASK, key_text(facts, rid, full), PROMPT_VERSION)


def abi_lines(facts: Facts, rid: str) -> list[str]:
    d = next(r.data for r in facts.of("routine") if r.id == rid)
    s = next((x.data for x in facts.of("summary") if x.data["routine"] == rid), {})
    regs = s.get("regs", {}) if not s.get("havoc") else {}
    keep = {r for r, how in regs.items() if how == "preserves"}
    clobbers = [r.upper() for r in d.get("outputs", []) if r.upper() not in keep]
    exits = []
    if d.get("no_return"):
        exits.append("never returns")
    if d.get("inline_args"):
        exits.append("inline arguments follow the JSR")
    for x in d.get("exits", []):
        if x.get("kind") not in (None, "rts"):
            exits.append(f"exit {x.get('kind')} at {x.get('at', x.get('site', '?'))}")
    cells = sorted(s.get("cells", {}).items())
    out = [
        f"## computed ABI (facts; the header must match) [summary:{d['entry']}]",
        "requires (read before written): " + (", ".join(r.upper() for r in d["inputs"]) or "-"),
        "exit values: "
        + (
            "unknown (havoc)"
            if s.get("havoc")
            else ", ".join(f"{r} {how}" for r, how in sorted(regs.items())) or "-"
        ),  # fmt: skip
        "clobbers: " + (", ".join(clobbers) or "-"),
        f"stack min {d.get('stack_min')}; " + ("; ".join(dict.fromkeys(exits)) or "returns"),
        "cells at exit: " + (", ".join(f"{c} {how}" for c, how in cells) or "-"),
    ]
    return out


def callee_lines(facts: Facts, sem: dict[str, Any], rid: str) -> tuple[list[str], dict[str, str]]:
    """The current drafts of the callees (and of the SCC members before it that it calls), and
    the tool-name -> draft-name map for the listing."""
    recs = {r.id: r.data for r in facts.of("routine")}
    labels = facts.labels()
    out = ["## callees now (their current drafts; names below replace the tool names)"]
    rename: dict[str, str] = {}
    cs = [c for c in routine_queue.callees(recs[rid], set(recs)) if c != rid]
    if not cs:
        return [*out, "none"], rename
    for c in cs:
        tool = labels.get(parse_hex(c[2:]), c)
        rec = sem.get(c) or {}
        if not rec.get("label") and not rec.get("purpose"):
            out.append(f"{tool} {c}: no draft yet (tool name)")
            continue
        name = rec.get("label") or tool
        if rec.get("label"):
            rename[tool] = name
        # (no version: a callee is keyed by what its draft says, as the triage compares it,
        # not by how many times it was written; architect D1)
        out.append(f"{name} {c} ({rec.get('status', 'draft')})")
        text = rec.get("header") or rec.get("purpose") or ""
        out += [f"    {ln}" for ln in text.splitlines()]
    return out, rename


def feedback_lines(ws: Workspace, rid: str) -> list[str]:
    """Callers' findings that this routine's draft is wrong. Only when
    there are some, so the packets of routines nobody questioned do not move; every finding
    filed stays, so the key of an answer asked after them is stable."""
    rows = routine_queue.feedback_for(ws.root, rid)
    asks = routine_queue.requeues_for(ws.root, rid)
    out = []
    if rows:
        out = ["## callers' findings about this routine's draft (hypotheses: check them against "
               "the facts; your answer replaces the draft they question)"]  # fmt: skip
        for r in rows:
            out.append(f"- from {r['because']}: {r['finding']} [{', '.join(r['cites'])}]")
        out.append("")
    if asks:  # (a re-queue by hand says why; its packet so moves)
        out += ["## asked again (your answer replaces the current draft)"]
        out += [f"- {r['why']}" for r in asks] + [""]
    return out


def review_lines(rec: dict[str, Any]) -> list[str]:
    """The routine's own review items: the names tried and the claims rejected, with why."""
    items = [it for it in rec.get("review") or [] if it.get("where") != name_against.WHERE]
    if not items:
        return []
    out = [f"{REVIEW_START} (earlier attempts: names tried, claims refused and why; do not "
           "repeat a rejected claim without new evidence)"]  # fmt: skip
    for it in items:
        at = f" at {it['at']}" if it.get("at") else ""
        why = f" - {it['reason']}" if it.get("reason") else ""
        ev = f" ({', '.join(it['evidence'])})" if it.get("evidence") else ""
        out.append(f"- {it['kind']}{at}: {it['text']}{why}{ev}")
    return [*out, REVIEW_END, ""]


def picture_lines(ws: Workspace, facts: Facts, rid: str) -> list[str]:
    """Per script, the first picture at or after the frame the routine first ran that lists it,
    distinct by content."""
    run = next((r.data for r in facts.of("run_profile") if r.data["routine"] == rid), None)
    pics = sorted(
        facts.of("run_picture"), key=lambda r: (str(r.data["script"]), int(r.data["frame"]))
    )
    seen: set[str] = set()
    out: list[str] = []
    for script, s in sorted(((run or {}).get("scripts") or {}).items()):
        if not s.get("ran"):
            continue
        first = int(s.get("first_frame") or 0)
        for p in pics:
            d = p.data
            if d["script"] != script or int(d["frame"]) < first or rid not in d.get("routines", []):
                continue
            sha = _sha(ws.root / d["file"])
            if sha is not None and sha not in seen:
                seen.add(sha)
                out.append(f"[{p.id}] {d['file']} {d.get('mode') or ''} sha256 {sha[:16]}")
            break
    head = "## pictures (the frames it first ran in; open them with Read)"
    return [head, *out] if out else [f"{head}: none (never seen running)"]


# ---- the listing --------------------------------------------------------------------------------


def _reads(facts: Facts, rid: str) -> set[int]:
    ctx = next((c.data for c in facts.of("routine_context") if c.data["routine"] == rid), {})
    out: set[int] = set()
    for lo, hi in ctx.get("reads", []):
        out.update(range(parse_hex(lo), parse_hex(hi)))
    return out


def _touched(facts: Facts, rid: str) -> set[int]:
    ctx = next((c.data for c in facts.of("routine_context") if c.data["routine"] == rid), {})
    out: set[int] = set()
    for lo, hi in [*ctx.get("reads", []), *ctx.get("writes", [])]:
        out.update(range(parse_hex(lo), parse_hex(hi)))
    return out


CELL = re.compile(r"\$([0-9A-F]{4})=\S+")


def trim_state(text: str, reads: set[int]) -> str:
    """Cut the entry state's cell lines to the cells the routine reads."""
    out: list[str] = []
    in_state = False
    kept: list[str] = []
    dropped = 0

    def flush() -> None:
        nonlocal kept, dropped
        for i in range(0, len(kept), STATE_ROW):
            out.append(";     " + " ".join(kept[i : i + STATE_ROW]))
        if dropped:
            out.append(f";     ({dropped} more cells, none read by this routine)")
        kept, dropped = [], 0

    for line in text.splitlines():
        if line.startswith(";   --- "):
            if in_state:
                flush()
            in_state = line.startswith(";   --- entry state")
            out.append(line)
            continue
        if in_state and line.startswith(";     $") and CELL.search(line):
            for m in CELL.finditer(line):
                if int(m.group(1), 16) in reads:
                    kept.append(m.group(0))
                else:
                    dropped += 1
            continue
        if in_state and not line.startswith(";"):
            flush()
            in_state = False
        out.append(line)
    if in_state:
        flush()
    return "\n".join(out)


def rename(text: str, names: dict[str, str]) -> str:
    for tool, name in sorted(names.items(), key=lambda kv: -len(kv[0])):
        text = re.sub(rf"(?<![\w$]){re.escape(tool)}(?!\w)", name, text)
    return text


def tool_named(facts: Facts) -> tuple[Facts, dict[str, str]]:
    """The facts as the tools name them, and the draft -> tool name map for texts an analysis
    wrote with draft names in them (annotations). An analysis takes draft labels into facts
    (tier `human`, with the tools' own name as `tool_name`); packets show the tools' names, so a
    packet is the same whether or not `rc64 analyze` ran since drafts were written, and callees'
    drafts reach it only through the callee section."""
    if "tool_named" not in facts.memo:
        facts.memo["tool_named"] = _tool_named(facts)
    got, back = facts.memo["tool_named"]
    return (got.with_semantics(facts.semantics) if back else facts), dict(back)


def _tool_named(facts: Facts) -> tuple[Facts, dict[str, str]]:
    back: dict[str, str] = {}
    recs: list[Record] = []
    for r in facts.records:
        if r.type == "label" and "tool_name" in r.data:
            tn = r.data["tool_name"]
            back[r.data["name"]] = tn or f"${parse_hex(r.data['addr']):04X}"
            if tn is None:
                continue  # the tools give it no name
            r = dataclasses.replace(r, data={**r.data, "name": tn})
        recs.append(r)
    return Facts(recs, facts.meta, facts.image) if back else facts.with_semantics({}), back


LISTING = "## listing and context (rc64 show routine from facts; callees renamed to their drafts)"
WORD = re.compile(r"(?<![\w$])[A-Za-z_]\w*")


def today(facts: Facts, rid: str) -> dict[str, str]:
    """Tool name -> today's name of every cell, data object and other routine:
    what the listing shows in the file the agent reads. The routine's own name and labels stay
    the tools': its answer names them."""
    d = next((r.data for r in facts.of("routine") if r.id == rid), {})
    own = [(parse_hex(a), parse_hex(b)) for a, b in d.get("ranges", [])]
    out = {}
    for r in facts.of("label"):
        tool, name = r.data.get("tool_name"), r.data.get("name")
        at = parse_hex(r.data["addr"])
        if tool and name and tool != name and not any(a <= at < b for a, b in own):
            out[str(tool)] = str(name)
    return out


def listing_lines(named: Facts, rid: str, text: str) -> list[str]:
    """The listing under its heading; `named`: the facts with today's names. Only the file the
    agent reads shows them, so no key moves when something is named."""
    from rc64.semantics.shown import in_packet_file  # noqa: PLC0415

    if not in_packet_file():
        return [LISTING, text]
    names = today(named, rid)
    return [LISTING.replace("callees renamed to their drafts", "every name is today's; use these"),
            WORD.sub(lambda m: names.get(m.group(0), m.group(0)), text)]  # fmt: skip


def build(ws: Workspace, facts: Facts, target: str) -> str:
    """The packet text for one routine (`target`: `r:$XXXX` or an address)."""
    rid = _rid(facts, target)
    from rc64.ai import settled  # noqa: PLC0415
    from rc64.semantics.shown import for_packet, in_packet_file  # noqa: PLC0415

    seen = for_packet(facts)  # (today's names in the agent's file, before labels go back)
    leads = library.packet_lines(library.leads(ws, facts, rid))
    named = facts
    facts, back = tool_named(facts)
    sem = {k: v for k, v in seen.items() if k != rid}
    bare = facts.with_semantics({})
    listing = show.routine(ws, parse_hex(rid[2:]), "all", facts=bare)
    prog, words = program_lines(sem, rid)
    calls, names = callee_lines(facts, sem, rid)
    row = next((r for r in routine_rows(facts) if r["id"] == rid), {})
    texts = {s["start"]: s.get("text") or "" for tv in facts.of("text_value")
             for s in tv.data.get("strings", [])}  # fmt: skip
    for start in row.get("texts", []):
        words |= sig_words(texts.get(start, ""))
    recs = {r.id: r.data for r in facts.of("routine")}
    for c in routine_queue.callees(recs[rid], set(recs)):
        rec = sem.get(c) or {}
        words |= sig_words(
            f"{str(rec.get('label', '')).replace('_', ' ')} {rec.get('purpose', '')}"
        )
    lines = [
        f"# rc64 routine packet ({PROMPT_VERSION}): {rid}",
        HEAD,
        "",
        *prog,
        "",
        *terminology_lines(ws),
        "",
        *brief_lines(sem),
        *([""] if brief_lines(sem) else []),
        *lead_lines(sem, words, _touched(facts, rid)),
        "",
        *id_lines(facts, rid),
        "",
        *abi_lines(facts, rid),
        "",
        *[rename(x, back) for x in kb_lines(bare, rid)],
        "",
        *technique_lines(bare, rid),
        *([""] if technique_lines(bare, rid) else []),
        *leads,
        *calls,
        "",
        *feedback_lines(ws, rid),
        *name_against.packet_lines(facts.semantics, [rid]),
        *(settled.packet_lines(ws, facts.semantics, rid) if in_packet_file() else []),
        *review_lines(seen.get(rid) or {}),
        *picture_lines(ws, facts, rid),
        "",
        *code_labels.section(facts, rid),
        *listing_lines(
            named, rid, rename(rename(trim_state(listing, _reads(facts, rid)), back), names)
        ),
    ]
    return _scrub("\n".join(lines) + "\n", ws)


def pictures(ws: Workspace, facts: Facts, rid: str) -> list[str]:
    """The picture files the packet lists (to view), workspace-relative."""
    return [ln.split("] ", 1)[1].split(" ", 1)[0] for ln in picture_lines(ws, facts, rid)[1:]]

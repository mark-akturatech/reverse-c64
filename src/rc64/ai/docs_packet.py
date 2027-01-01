"""The doc-writer's packets: one deterministic packet per prose doc.

`workings` (WORKINGS.md: each system in plain words, the order a frame runs, the rules as the
code has them), `interesting` (INTERESTING.md: surprises, tunable tables with their original
values, unused features), `bugs` (BUGS.md: every `bug` finding kept with a test, or dismissed)
and `readme` (docs/README.md: what the program is and where to read on, from the other docs'
written claims). Each holds the findings of its kinds (the findings view), the overview,
architecture, brief, research, terminology, every routine, variable and data object with its
draft, the pokes with their verdicts, the open questions and the input scripts a test may use.

The keyed text names things as the tools do (a rename later does not move the key, as in every
packet); the file the agent reads shows today's names (`semantics.shown.packet_text`). The
original program's addresses are kept: the docs say once that they are the original's.
"""

from __future__ import annotations

import json
from typing import Any

from rc64 import earlier
from rc64.ai import findings
from rc64.analyze.util import parse_hex
from rc64.facts import Facts
from rc64.store.workspace import Workspace

PROMPT_VERSION = "docs/1"
DOCS = ("workings", "interesting", "bugs", "readme")
FILES = {"workings": "WORKINGS.md", "interesting": "INTERESTING.md", "bugs": "BUGS.md",
         "readme": "README.md"}  # fmt: skip
TITLES = {"workings": "How {title} works", "interesting": "{title}: interesting discoveries",
          "bugs": "{title}: bugs", "readme": "{title}: documentation"}  # fmt: skip
KINDS = {
    "workings": ("technique", "game_variable"),
    "interesting": ("technique", "oddity", "cut_content", "game_variable"),
    "bugs": ("bug", "oddity"),  # (oddities: candidates the writer may judge to be bugs)
    "readme": (),
}
SUBJECT = "program"
DEVELOPER = "Developer characteristics"  # INTERESTING.md opens with it
TABLE_BYTES = 256  # a tunable table shown whole up to this many bytes, else its start
HEADS = {
    "workings": (
        "Write WORKINGS.md: how the program works, for a reader who knows the C64 but not this "
        "program. One section per system (the program's own modules and concerns) in plain "
        "words: what it does, the order things happen in a frame or a turn, the rules of the "
        "game as the code has them (numbers from the code), how any computer opponent decides. "
        "Common utilities first, then the flow from start-up through play."
    ),
    "interesting": (
        "Write INTERESTING.md: the cool things in this program, for somebody who codes the C64 or "
        "wants to know how smart the coders of its day were. They will never see this source "
        "otherwise: show them what is clever, and the code that does it. Its first section is "
        f"titled '{DEVELOPER}': the big idea the program stands on and how its developer worked, "
        "as the code shows it, never what somebody thought (the counts under `habits` are leads to "
        "look at, not text). Then the best finds, each a section of its own, the one most worth "
        "telling first: the problem, what the plain way would have cost, what the code does "
        "in its place, its lines (`code`), and what that wins. Last, sections such as "
        "tunable tables (each with its "
        "address, what its entries mean and the original values: give the table's address in "
        "`shows` and its bytes are printed; safe limits where the code shows them), unused or "
        "cut features (with how to enable them when the code shows a way), and oddities."
    ),
    "bugs": (
        "Write BUGS.md: account for every bug finding below. Keep a real bug with what happens, "
        "why (the code's mistake), where (the original addresses) and a test that reproduces "
        "it; say whether a player would see it. Dismiss a finding that is not a bug with the "
        "reason and the facts that show it. The oddities are candidates: one that is a real bug "
        "may be added (`finding` null) with its own test; `rc64 show routine XXXX` lists any "
        "routine."
    ),
    "readme": (
        "Write docs/README.md: what the program is (identity from the overview, with the "
        "uncertain parts said so) and a short summary of each doc below, drawn only from their "
        "written claims; cite the claim ids. rc64 adds the list of docs itself. Then close what "
        "the pages leave open though another line of them answers it: an open question listed "
        "below, or a written claim that says something is not known or not settled, goes in "
        "`settled` with the tested claim or bug that answers it."
    ),
}


def program(sem: dict[str, Any]) -> dict[str, Any]:
    p = sem.get("_program")
    return p if isinstance(p, dict) else {}


def _json(x: Any) -> str:
    return json.dumps(x, indent=1, ensure_ascii=False, sort_keys=True)


def overview_lines(sem: dict[str, Any]) -> list[str]:
    ov = program(sem).get("overview")
    if not isinstance(ov, dict):
        return ["## program (no overview yet)", "none"]
    sk = ov.get("sketch") or {}
    return ["## program (the overview, draft; cite `overview`)",
            _json({"identification": ov.get("identification"),
                   "summary": sk.get("summary"), "phases": sk.get("phases"),
                   "subsystems": sk.get("subsystems")})]  # fmt: skip


def architecture_lines(sem: dict[str, Any], name: Any) -> list[str]:
    a = program(sem).get("architecture")
    if not isinstance(a, dict):
        return ["## architecture (none yet: no modules assigned)", "none"]
    out = ["## architecture (draft; cite `architecture` or the ids it cites)"]
    for m in a.get("modules") or []:
        rs = ", ".join(name(r) for r in m.get("routines") or [])
        out += [f"module {m.get('name')}: {m.get('purpose')}", f"  routines: {rs}"]
        out += [f"  why: {r}" for r in m.get("reasons") or []]
    ml = a.get("main_loop") or {}
    if ml:
        out.append(f"main loop ({name(ml.get('routine') or '')}): {ml.get('claim')} "
                   f"[{', '.join(ml.get('cites') or [])}]")  # fmt: skip
    for s in a.get("state_machines") or []:
        out.append(f"state machine: {_json(s)}")
    for i in a.get("irq_map") or []:
        hs = ", ".join(name(h) for h in i.get("handlers") or [])
        out.append(f"interrupts in phase {i.get('phase')} ({hs}): {i.get('claim')} "
                   f"[{', '.join(i.get('cites') or [])}]")  # fmt: skip
    for q in a.get("open_questions") or []:
        out.append(f"open: {q.get('question')} [{', '.join(q.get('cites') or [])}]")
    return out


def brief_lines(sem: dict[str, Any]) -> list[str]:
    from rc64.ai import brief  # noqa: PLC0415

    rec = program(sem).get("brief")
    body = brief.text_lines(rec) if isinstance(rec, dict) else []
    return ["## brief (draft; cite `brief`)", *(body or ["none"])]


def research_lines(sem: dict[str, Any]) -> list[str]:
    rs = program(sem).get("research")
    items = rs.get("items") or [] if isinstance(rs, dict) else []
    out = ["## research (from the web, untrusted; cite `research:N`; never as the code's fact)"]
    out += [f"[research:{n}] ({it.get('section')}, {it.get('confidence')}) "
            + (f"{it['term']}: " if it.get("term") else "") + str(it.get("claim"))
            for n, it in enumerate(items)] or ["none"]  # fmt: skip
    return out


def poke_lines(sem: dict[str, Any]) -> list[str]:
    p = program(sem).get("pokes")
    pokes = p.get("pokes") or [] if isinstance(p, dict) else []
    out = ["## pokes tested on VICE (cite `poke:ID`; CHEATS.md lists them, do not repeat them)"]
    for k in pokes:
        t = k.get("test") or {}
        b = " ".join(f"{x.get('addr')}={x.get('value')}" for x in k.get("bytes") or [])
        out.append(f"[poke:{k.get('id')}] {k.get('kind')} {b}: {k.get('effect')} "
                   f"({t.get('verdict', 'untested')}: {t.get('reason', '-')})")  # fmt: skip
    return out if pokes else [*out, "none"]


def finding_lines(rows: list[dict[str, Any]], kinds: tuple[str, ...]) -> list[str]:
    out = []
    for kind in kinds:
        mine = [r for r in rows if r["kind"] == kind]
        out.append(f"## findings: {kind} ({len(mine)}; cite the finding id or the ids it cites)")
        for r in mine:
            out.append(f"[{r['id']}] {r['subject']} {r['name']}: {r['text']} "
                       f"[{', '.join(r['cites'])}]")  # fmt: skip
            if r.get("hunt"):
                out += hunt_lines(r["hunt"])
        out += [] if mine else ["none"]
    return out


def hunt_lines(v: dict[str, Any]) -> list[str]:
    """What the bug hunt found out about a bug finding: its status and the test to reuse."""
    if v["verdict"] != "bug":
        return [f"  judged {v['verdict'].replace('_', ' ')} [{', '.join(v['cites'])}]: {v['why']}"]
    out = [f"  {v['bug_status'].replace('_', ' ')}: {v['bug_why']} (visible {v['visible']}, "
           f"where {', '.join(v['where'])})"]  # fmt: skip
    if any(x.startswith("finding:") for x in v["items"]):
        out.append(f"  as judged: {v['title']}. {v['what']} {v['why']}")
    good = {"confirmed": "test", "confirmed_forced": "forced"}.get(v["bug_status"])
    t = v.get(good) if good else v.get("test") or v.get("forced")
    if t is not None and v["bug_status"] != "not_reproduced":
        out.append(f"  test: {json.dumps(t, sort_keys=True)}")
    return out


def cut_lines(sem: dict[str, Any]) -> list[str]:
    cc = program(sem).get("cut_content")
    items = cc.get("items") or [] if isinstance(cc, dict) else []
    out = ["## cut content (the data pass's list)"]
    out += [_json(it) for it in items] or ["none"]
    return out


def table_lines(facts: Facts, sem: dict[str, Any]) -> list[str]:
    """Named data objects that are tables, with their bytes (what `shows` prints)."""
    out = ["## tables (named data objects with their original bytes; cite the d: id)"]
    for k in sorted(sem, key=_addr):
        rec = sem[k]
        if not k.startswith("d:") or not isinstance(rec, dict) or not rec.get("label"):
            continue
        asset = rec.get("asset")
        kind = (asset.get("kind") if isinstance(asset, dict) else None) or "-"
        if kind not in ("table", "-", "bytes", "words", "pointers", "text"):
            continue
        lo = parse_hex(k[2:])
        size = _size(facts, lo)
        if not size:
            continue
        n = min(size, TABLE_BYTES)
        bs = " ".join(f"{facts.image.byte(lo + i):02X}" for i in range(n)
                      if facts.image.loaded(lo + i))  # fmt: skip
        more = f" (first {n} of {size})" if n < size else ""
        out.append(f"{k} {rec['label']} ({kind}, {size} bytes{more}): {rec.get('purpose') or ''}")
        out.append(f"  {bs}")
    return out if len(out) > 1 else [*out, "none"]


def _size(facts: Facts, lo: int) -> int:
    """The size of the data object starting at `lo` (its end is exclusive), else 0."""
    rec = facts.by_id().get(f"d:${lo:04X}")
    if rec is None or rec.type != "object":
        return 0
    return parse_hex(rec.data["end"]) - parse_hex(rec.data["start"])


def _addr(k: str) -> tuple[int, str]:
    try:
        return parse_hex(k.split("$", 1)[1][:4]), k
    except (IndexError, ValueError):
        return 1 << 20, k


def listing_lines(ws: Workspace, facts: Facts, rids: list[str]) -> list[str]:
    """The listings of the routines the doc's findings are about (tool names in the keyed text,
    today's names in the agent's file)."""
    from rc64 import show  # noqa: PLC0415
    from rc64.ai import routine_packet  # noqa: PLC0415
    from rc64.semantics.shown import in_packet_file, names_of  # noqa: PLC0415

    bare, _back = routine_packet.tool_named(facts)
    names = names_of(facts) if in_packet_file() else None
    have = {r.id for r in facts.of("routine")}
    out = []
    for rid in rids:
        if rid not in have:
            continue
        text = show.routine(ws, parse_hex(rid[2:]), "all", facts=bare.with_semantics({}))
        out += [f"## listing {rid}", names.text(text) if names else text]
    return out


def open_questions(ws: Workspace, sem: dict[str, Any], every: bool = False) -> list[dict[str, Any]]:
    """The AI passes' open questions of each subject's current answer (as the findings view
    keeps findings), in log order, repeats left out, and the ones the bug hunt answered (`every`:
    those too)."""
    from rc64.ai import bug_packet, bugs, questions  # noqa: PLC0415
    from rc64.ai.tiers import read_jsonl  # noqa: PLC0415

    done = set() if every else bugs.settled(sem) | questions.ended_places(sem)

    keys = findings.current_keys(sem)
    seen: set[tuple[str, str]] = set()
    out = []
    for q in read_jsonl(ws.dir / "ai" / "unknowns.jsonl"):
        subj, text = str(q.get("subject")), str(q.get("question") or "")
        if not text or (subj, text) in seen:
            continue
        if subj in keys and str(q.get("key")) not in keys[subj]:
            continue
        seen.add((subj, text))
        if bug_packet.question_id(subj, text) in done:
            continue
        out.append({"subject": subj, "question": text, "cites": list(q.get("cites") or []),
                    "kind": q.get("kind")})  # fmt: skip
    return out


REWRITE_KINDS = ("unsettled_name", "rewrite_check")  # (the final rewrite's: it comes after)


def in_order(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rows by their subject's address: the logs hold them in the order the answers happened
    to be written, which is no news to a doc."""
    return sorted(rows, key=lambda r: _addr(str(r["subject"])))


def unknown_lines(ws: Workspace, sem: dict[str, Any]) -> list[str]:
    from rc64.ai import questions  # noqa: PLC0415

    if questions.written(sem):
        return [questions.ANSWER_HEAD, *questions.answer_lines(sem)]
    out = ["## open questions (state them as open where they matter, never as settled)"]
    out += [f"{q['subject']}: {q['question']} [{', '.join(q['cites'])}]"
            for q in in_order(open_questions(ws, sem))
            if q["kind"] not in REWRITE_KINDS] or ["none"]  # fmt: skip
    return out


def terminology_lines(ws: Workspace, sem: dict[str, Any] | None = None) -> list[str]:
    """`sem`: a program whose questions have been answered has the terms as the answers left
    them."""
    from rc64.ai.brief import terms_of  # noqa: PLC0415
    from rc64.ai.questions import written  # noqa: PLC0415

    rows = [f"- {t.name}: {t.definition}" for t in terms_of(ws, asked=not written(sem or {}))]
    return ["## terminology (TERMINOLOGY.md: use these words; cite `terminology`)",
            *(rows or ["none"])]  # fmt: skip


def script_lines(ws: Workspace) -> list[str]:
    from rc64.ai import poke_tests, pokes  # noqa: PLC0415

    out = ["## input scripts a test may use (name, frames it runs, how it was made)"]
    own, _bad = poke_tests.script_files(ws)
    for name, rec in sorted(own.items()):
        out.append(f"{name}: {rec['frames']} frames, {rec['note'] or 'a script file'}")
    for name, rec in sorted(pokes.scripts(ws).items()):
        if name not in own:
            out.append(f"{name}: {rec.get('frames')} frames recorded by the profile")
    return out


def scripts(ws: Workspace) -> set[str]:
    from rc64.ai import poke_tests, pokes  # noqa: PLC0415

    return set(poke_tests.script_files(ws)[0]) | set(pokes.scripts(ws))


def written_lines(sem: dict[str, Any]) -> list[str]:
    """The readme's input: every other doc's written claims with their labels."""
    docs = program(sem).get("docs") or {}
    out = []
    for d in DOCS[:-1]:
        rec = docs.get(d)
        out.append(f"## written: {FILES[d]} (cite `claim:ID`)")
        if not isinstance(rec, dict):
            out.append("not written")
            continue
        for sec in rec.get("sections") or []:
            out.append(f"### {sec.get('title')}")
            out += [f"[claim:{c['id']}] {c['text']}"
                    for c in sec.get("claims") or [] if not c.get("dropped")]  # fmt: skip
        for b in rec.get("bugs") or []:
            if b.get("verdict") == "kept" and not b.get("dropped"):
                ok = (b.get("result") or {}).get("verdict") == "confirmed"
                out.append(f"[claim:{b['id']}] (bug{', tested' if ok else ''}) {b.get('title')}: "
                           f"{b.get('what')}")  # fmt: skip
    return out


def page_questions(sem: dict[str, Any]) -> dict[str, tuple[str, str]]:
    """The questions the written pages leave open: id -> (doc, text)."""
    from rc64.ai.bug_packet import question_id  # noqa: PLC0415

    docs = program(sem).get("docs") or {}
    return {question_id(d, q["question"]): (d, q["question"]) for d in DOCS[:-1]
            for q in (docs.get(d) or {}).get("open_questions") or []}  # fmt: skip


def page_question_lines(sem: dict[str, Any]) -> list[str]:
    out = ["## open on the pages (their open questions; put the answered ones in `settled`)"]
    return out + ([f"[{i}] {FILES[d]}: {q}" for i, (d, q) in page_questions(sem).items()]
                  or ["none"])  # fmt: skip


def fix_lines(sem: dict[str, Any], doc: str, base_key: str) -> list[str]:
    """A fix round's refuted tests: the doc's first answer on this base packet."""
    rec = (program(sem).get("docs") or {}).get(doc)
    fix = rec.get("fix") if isinstance(rec, dict) else None
    if not isinstance(fix, dict) or fix.get("base_key") != base_key or not fix.get("refuted"):
        return []
    out = [
        "## fix round: these tests of your earlier answer were refuted on VICE. Correct "
        "each claim (or its test) or leave it out; a claim refuted again is dropped. The answer "
        "file holds that answer: edit it there, and leave everything else in it as it is."
    ]
    out += [_json(r) for r in fix["refuted"]]
    return out


def base(ws: Workspace, facts: Facts, doc: str) -> str:
    """The packet without its fix round."""
    from rc64.ai import routine_packet  # noqa: PLC0415
    from rc64.ai.architect_packet import named_lines, routine_lines  # noqa: PLC0415
    from rc64.ai.overview_packet import _scrub  # noqa: PLC0415
    from rc64.semantics.shown import for_packet  # noqa: PLC0415

    if doc not in DOCS:
        raise ValueError(f"no doc {doc!r}: one of {', '.join(DOCS)}")
    seen = for_packet(facts)
    bare, _back = routine_packet.tool_named(facts)
    tool = bare.labels()

    def name(rid: str) -> str:
        rec = seen.get(rid) or {}
        if isinstance(rec, dict) and rec.get("label"):
            return str(rec["label"])
        try:
            return tool.get(parse_hex(rid.split("$", 1)[1]), rid)
        except (IndexError, ValueError):
            return rid

    from rc64.semantics.shown import in_packet_file  # noqa: PLC0415

    rows = in_order(findings.current(ws.root, facts, today=in_packet_file()))
    lines = [f"# rc64 docs packet ({PROMPT_VERSION}): {doc} ({FILES[doc]})", HEADS[doc], "",
             *overview_lines(seen), ""]  # fmt: skip
    if doc == "readme":
        lines += [*written_lines(seen), "", *page_question_lines(seen), "", *poke_lines(seen)]
        return _scrub("\n".join(lines) + "\n", ws)
    lines += [*architecture_lines(seen, name), "", *brief_lines(seen), "",
              *research_lines(seen), "", *terminology_lines(ws, seen), "",
              *finding_lines(rows, KINDS[doc]), ""]  # fmt: skip
    if doc == "interesting":
        from rc64.ai import habits  # noqa: PLC0415

        lines += [*habits.lines(facts), "", *cut_lines(seen), "", *table_lines(facts, seen), ""]
    if doc in ("interesting", "workings"):
        lines += [*poke_lines(seen), ""]
    lines += [*earlier.program_lines(facts), *routine_lines(bare, seen, tool), "",
              *named_lines(seen), ""]  # fmt: skip
    if doc == "bugs":
        # (a bug the hunt judged comes with its reasons and its run: no listing to judge it from)
        rids = sorted({r["subject"] for r in rows if r["kind"] == "bug" and not r.get("hunt")
                       and r["subject"].startswith("r:")}, key=_addr)  # fmt: skip
        lines += [*listing_lines(ws, facts, rids), ""]
    lines += [*unknown_lines(ws, seen), "", *script_lines(ws)]
    return _scrub("\n".join(lines) + "\n", ws)


def build(ws: Workspace, facts: Facts, doc: str, base_key: str | None = None) -> str:
    """The packet. The agent's file shows today's names, so its own text does not hash to the
    base key: it is built with the keyed text's `base_key`, or it would lose its fix round."""
    from rc64.ai import answers  # noqa: PLC0415

    text = base(ws, facts, doc)
    bk = base_key or answers.key(task(doc), text, PROMPT_VERSION)
    fix = fix_lines(facts.semantics, doc, bk)
    return text + ("\n" + "\n".join(fix) + "\n" if fix else "")


def task(doc: str) -> str:
    return f"doc-{doc}"

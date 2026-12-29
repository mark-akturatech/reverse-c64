"""The overview's records: `semantics.json`
`_program.overview` (draft, versioned, with history), the seeded `TERMINOLOGY.md` at the
workspace root and `docs/OVERVIEW.md`. Nothing here writes facts.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rc64.ai import merged, overview, program_kb
from rc64.ai.answers import now
from rc64.ai.overview_packet import PROMPT_VERSION
from rc64.facts import Facts
from rc64.semantics.lock import locked
from rc64.semantics.lock import write as write_semantics
from rc64.semantics.setter import facts_digest
from rc64.store.workspace import Workspace


class OverviewError(RuntimeError):
    """An answer or a write the overview refuses (nothing was written)."""

    def __init__(self, message: str, findings: list[overview.Finding] | None = None) -> None:
        super().__init__(message)
        self.findings = findings or []


def terminology_path(ws: Workspace) -> Path:
    return ws.root / "TERMINOLOGY.md"


def overview_path(ws: Workspace) -> Path:
    return ws.root / "docs" / "OVERVIEW.md"


def current(ws: Workspace) -> dict[str, Any] | None:
    rec = ws.semantics().get("_program", {}).get("overview")
    return rec if isinstance(rec, dict) else None


def _hand_written(ws: Workspace) -> bool:
    p = terminology_path(ws)
    return p.is_file() and overview.SEED_MARKER not in p.read_text(encoding="utf-8")


def write(ws: Workspace, answer: Any, key: str, facts: Facts | None = None) -> dict[str, Any]:
    """Check `answer`, then write the three records; returns the new `_program.overview`."""
    facts = facts if facts is not None else Facts.load(ws)
    answer = merged.cites(answer, facts)
    found = overview.check(answer, facts)
    if found:
        raise OverviewError(f"{len(found)} finding(s): answer refused", found)
    if _hand_written(ws):
        raise OverviewError(
            f"{terminology_path(ws).name} exists and was not seeded by rc64 ai overview: "
            "leave it (the architect skill owns it) or remove it first"
        )
    with locked(ws):
        sem = ws.semantics()
        program = dict(sem.get("_program", {}))
        prev = program.get("overview")
        history: list[dict[str, Any]] = []
        version = 1
        if isinstance(prev, dict):
            history = list(prev.get("history", []))
            history.append({k: v for k, v in prev.items() if k != "history"})
            version = int(prev.get("version", 0)) + 1
        rec = {
            "status": "draft",
            "version": version,
            "prompt_version": PROMPT_VERSION,
            "answer_key": key,
            "written_for": {"facts": facts_digest(ws)},
            "written": now(),
            "identification": answer["identification"],
            "terms": answer["terms"],
            "sketch": answer["sketch"],
            # the KB per subsystem (architect D7: computed by rc64 at the write, never a model)
            "kb_layer": program_kb.summary(
                facts,
                [(str(x["name"]), list(x["routines"])) for x in answer["sketch"]["subsystems"]],
            ),
            "history": history,
        }
        program["overview"] = rec
        sem["_program"] = program
        write_semantics(ws, sem)
    if isinstance(sem["_program"].get("architecture"), dict):  # (its terms stay over the seed)
        from rc64.ai.architect import write_terminology  # noqa: PLC0415

        write_terminology(ws, sem)
    else:
        terminology_path(ws).write_text(overview.terminology_md(answer, version),
                                        encoding="utf-8")  # fmt: skip
    overview_path(ws).parent.mkdir(parents=True, exist_ok=True)
    overview_path(ws).write_text(overview_md(rec), encoding="utf-8")
    return rec


# ---- docs/OVERVIEW.md ---------------------------------------------------------------------------


def _cites(cites: list[str]) -> str:
    return f" ({', '.join(f'`{c}`' for c in cites)})" if cites else ""


def _value(v: Any) -> str:
    return "unknown" if v in (None, "") else str(v)


NOW = "What the program is and how it is put together, as the finished source has it."


def overview_md(rec: dict[str, Any]) -> str:
    """The overview for people: every claim a draft hypothesis with the facts it cites."""
    ident, sk = rec["identification"], rec["sketch"]
    title = ident["title"] if ident["status"] != "unidentified" else None
    out = [
        f"# {title or 'Unidentified program'}: overview",
        "",
        NOW
        if rec.get("answered")
        else f"Draft, version {rec['version']} ({rec['written']}, {rec['prompt_version']}). "
        "Written by the overview pass before any naming: every statement below is a hypothesis "
        "resting on the facts in brackets, not a fact. Later passes confirm or revise it.",
        "",
        "## Identification",
        "",
        f"- Status: {ident['status']}",
        f"- Title: {_value(ident['title'])}",
        f"- Author: {_value(ident['author'])}",
        f"- Publisher: {_value(ident['publisher'])}",
        f"- Year: {_value(ident['year'])}",
        f"- Kind: {_value(ident['kind'])}",
    ]
    if ident["alternatives"]:
        out.append(f"- Other candidates: {', '.join(ident['alternatives'])}")
    out += ["", "Evidence:", ""]
    out += [f"- {e['claim']}{_cites(e['cites'])}" for e in ident["evidence"]] or ["- none"]
    out += ["", ident["note"], "", "## Terms", ""]
    out += [f"- {t['term']}: {t['definition']}" for t in rec["terms"]] or ["- none"]
    out += ["", "The vocabulary is in `TERMINOLOGY.md`.", "", "## Sketch", "", sk["summary"], ""]
    if sk["main_loop"]:
        out += [
            "### Main loop",
            "",
            f"{sk['main_loop']['claim']}{_cites(sk['main_loop']['cites'])}",
            "",
        ]
    if sk["phases"]:
        out += ["### Phases", ""]
        out += [f"- **{p['name']}**: {p['claim']}{_cites(p['cites'])}" for p in sk["phases"]]
        out.append("")
    if sk["irq_map"]:
        out += ["### Interrupts per phase", ""]
        for m in sk["irq_map"]:
            phases = ", ".join(m["phases"]) or "no phase named"
            out.append(f"- `{m['handler']}` in {phases}: {m['claim']}{_cites(m['cites'])}")
        out.append("")
    if sk["subsystems"]:
        out += ["### Subsystems", ""]
        for s in sk["subsystems"]:
            rs = (
                f" Routines: {', '.join(f'`{r}`' for r in s['routines'])}." if s["routines"] else ""
            )
            out.append(f"- **{s['name']}**: {s['claim']}{rs}{_cites(s['cites'])}")
        out.append("")
    kb = [g for g in rec.get("kb_layer") or [] if g["topics"] or g["algorithms"]]
    if kb:
        out += ["### The KB per subsystem", "",
                "Strong technique matches and known algorithms of each subsystem's routines "
                "(computed by rc64, never a model).", ""]  # fmt: skip
        for g in kb:
            got = [f"`kb:topic:{t['topic']}` {t['title']} ({t['strength']:.2f})"
                   for t in g["topics"]]  # fmt: skip
            got += [f"`{a['id']}` {a['algorithm']}" for a in g["algorithms"]]
            out.append(f"- **{g['name']}**: " + "; ".join(got))
        out.append("")
    if sk["open_questions"]:
        out += ["### Open questions", ""]
        out += [f"- {q['question']}{_cites(q['cites'])}" for q in sk["open_questions"]]
        out.append("")
    return "\n".join(out).rstrip() + "\n"

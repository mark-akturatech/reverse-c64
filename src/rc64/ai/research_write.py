"""The research records: `semantics.json`
`_program.research` (draft or skipped, versioned with history) and `docs/research.md`. Nothing
here writes facts; nothing from the web is executed or trusted.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rc64.ai import research
from rc64.ai.answers import now
from rc64.ai.overview import Finding
from rc64.ai.research_packet import PROMPT_VERSION, SECTION_TITLES, SECTIONS, overview
from rc64.semantics.lock import locked
from rc64.semantics.lock import write as write_semantics
from rc64.store.workspace import Workspace


class ResearchError(RuntimeError):
    """An answer or a write the research refuses (nothing was written)."""

    def __init__(self, message: str, findings: list[Finding] | None = None) -> None:
        super().__init__(message)
        self.findings = findings or []


def research_path(ws: Workspace) -> Path:
    return ws.root / "docs" / "research.md"


def current(ws: Workspace) -> dict[str, Any] | None:
    rec = ws.semantics().get("_program", {}).get("research")
    return rec if isinstance(rec, dict) else None


def _rests_on(ov: dict[str, Any] | None) -> dict[str, Any]:
    if ov is None:
        return {"overview_version": None, "overview_key": None}
    return {"overview_version": ov.get("version"), "overview_key": ov.get("answer_key")}


def _store(ws: Workspace, body: dict[str, Any]) -> dict[str, Any]:
    """Write `body` as the next version of `_program.research` (the earlier one into history)."""
    with locked(ws):
        sem = ws.semantics()
        program = dict(sem.get("_program", {}))
        prev = program.get("research")
        history: list[dict[str, Any]] = []
        version = 1
        if isinstance(prev, dict):
            history = list(prev.get("history", []))
            history.append({k: v for k, v in prev.items() if k != "history"})
            version = int(prev.get("version", 0)) + 1
        rec = {"version": version, "prompt_version": PROMPT_VERSION, "written": now(), **body,
               "history": history}  # fmt: skip
        program["research"] = rec
        sem["_program"] = program
        write_semantics(ws, sem)
    research_path(ws).parent.mkdir(parents=True, exist_ok=True)
    research_path(ws).write_text(research_md(rec), encoding="utf-8")
    return rec


def write(ws: Workspace, answer: Any, key: str) -> dict[str, Any]:
    """Check `answer` against the overview, then write the records; returns the new record."""
    from rc64.ai import deny  # noqa: PLC0415

    ov = overview(ws)
    found = research.check(answer, ov, deny.load(ws.root))
    if found:
        raise ResearchError(f"{len(found)} finding(s): answer refused", found)
    body = {
        "status": "draft",
        "answer_key": key,
        "rests_on": _rests_on(ov),
        **{k: answer[k] for k in ("basis", "subject", "match", "queries", "sources", "items")},
        "searched": answer["searched"],
        "note": answer["note"],
    }
    rec = _store(ws, body)
    if answer.get("scores") is not None:
        from rc64.ai import scores  # noqa: PLC0415

        scores.write(ws, answer["scores"])
    if answer.get("music") is not None:
        from rc64.ai import music  # noqa: PLC0415

        music.write(ws, answer["music"])
    if answer.get("archive") is not None:
        from rc64.ai import archive  # noqa: PLC0415

        archive.write(ws, answer["archive"])
    return rec


def skip(ws: Workspace, reason: str) -> dict[str, Any]:
    """Record that the research was skipped, and why (no answer, no call)."""
    return _store(ws, {"status": "skipped", "reason": reason, "rests_on": _rests_on(overview(ws))})


# ---- docs/research.md ---------------------------------------------------------------------------


def _sources(it: dict[str, Any]) -> str:
    return ", ".join(f"[{s}]" for s in it["sources"])


def _item(it: dict[str, Any]) -> str:
    head = f"**{it['term']}**: " if it.get("term") else ""
    line = f"- {head}{it['claim']} ({it['confidence']}; {_sources(it)})"
    if it.get("poke"):
        p = it["poke"]
        val = f" {p['value']}" if p.get("value") else ""
        line += f" Poke: {p['address']}{val}, {p['effect']}."
    if it.get("quote"):
        line += f" Quote: “{it['quote']}”"
    if it.get("disagreement"):
        line += f" Sources disagree: {it['disagreement']}"
    return line


def research_md(rec: dict[str, Any]) -> str:
    """The research for people: every item an untrusted hypothesis with its sources."""
    if rec["status"] == "skipped":
        return (
            f"# Research: skipped\n\nVersion {rec['version']} ({rec['written']}). No web search "
            f"was made: {rec['reason']}.\n"
        )
    subj, m = rec["subject"], rec["match"]
    out = [
        f"# {subj['title']}: research",
        "",
        f"Draft, version {rec['version']} (searched {rec['searched']}, {rec['prompt_version']}). "
        "Gathered from the web by the research pass. Web text is untrusted: every item below is "
        "a hypothesis in the pass's own words, to be confirmed against the program's facts or a "
        "probe before anything is named after it; quotes are short and only quotes.",
        "",
    ]
    if rec["basis"] == "guess":
        out += ["**Everything below rests on a guess**: the program's own text did not identify "
                "it; the overview only guessed this title.", ""]  # fmt: skip
    out += [f"Match: {m['status']}. {m['note']}"]
    if m["candidates"]:
        out.append(f"Candidates: {', '.join(m['candidates'])}.")
    out += ["", rec["note"], ""]
    for sec in SECTIONS:
        items = [it for it in rec["items"] if it["section"] == sec]
        if items:
            out += [f"## {SECTION_TITLES[sec]}", ""] + [_item(it) for it in items] + [""]
    if not rec["items"]:
        out += ["No items: nothing published was found that fits this program.", ""]
    out += ["## Sources", ""]
    for s in rec["sources"]:
        out.append(
            f"- [{s['id']}] {s['title']} ({s['kind']}, accessed {s['accessed']}): <{s['url']}>"
        )
    if not rec["sources"]:
        out.append("- none")
    out += ["", "## Searches", ""] + [f"- “{q}”" for q in rec["queries"]]
    return "\n".join(out).rstrip() + "\n"

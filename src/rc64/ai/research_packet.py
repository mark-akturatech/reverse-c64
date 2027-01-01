"""The search brief for the research pass.

One deterministic text built from the workspace's `_program.overview` record only: what the
overview identified (or guessed), the program's own strings its evidence cites, and the
overview's term names, phase names and summary so a page can be judged to describe this program
or another. It lists the words a search may use: the program's title, author, publisher, year
and alternatives, and a fixed set of generic search words. Nothing about the workspace, its
paths or the user is in it, so neither the brief nor a query can carry them. The brief is the
answer key's input: the same overview gives the same key on any copy, whatever the date.
"""

from __future__ import annotations

import re
from typing import Any

from rc64.ai.overview_packet import plain
from rc64.facts import Facts
from rc64.store.workspace import Workspace

TASK = "research"
PROMPT_VERSION = "research/1"
SUBJECT = "program"
SKIP = 3  # exit code of `packet` when the research is skipped
SECTIONS = (
    "controls_rules", "terms", "design_history", "cut_changed", "known_bugs", "pokes_cheats",
    "versions",
)  # fmt: skip
SECTION_TITLES = {
    "controls_rules": "Controls and rules",
    "terms": "Game terms",
    "design_history": "Design history and intent",
    "cut_changed": "Cut or changed features",
    "known_bugs": "Known bugs",
    "pokes_cheats": "Pokes and cheats",
    "versions": "Versions",
}
# generic search words a query may add to the program's own
_GENERIC_TEXT = """
    a an and the of in on for by to with from vs or c64 c 64 commodore cbm vic 20 128 plus4
    manual manuals instructions instruction booklet guide guides docs documentation readme help
    controls control keys key joystick rules scoring score strategy tips tip hints hint faq
    walkthrough solution solutions map maps level levels lives life energy infinite unlimited
    invincible invincibility poke pokes cheat cheats code codes trainer trainers action replay
    bug bugs glitch glitches crash error known secret secrets hidden easter egg eggs unused cut
    removed content prototype beta preview unreleased changes changed differences difference
    version versions release released rerelease original port ports conversion conversions
    remake sequel crack cracked cracks disk tape cassette cartridge cart
    review reviews magazine magazines zzap zzap64 commodore user ccc computer gaming world issue
    interview interviews postmortem making history design designer designers developer
    developers programmer programmers author authors creator team behind story dev diary
    game games demo demos intro intros music sid tune tunes soundtrack
    wiki wikipedia lemon64 mobygames csdb gamebase gamebase64 gb64 c64wiki site com org net de
    uk www html
    credit credits copyright publisher published company license licensed official year arcade
    gameplay features screenshot screenshots cover box advert archive scan pdf
    hvsc sys reset fire stage stages chance points bonus extra continue speed hi hiscore highscore
    beginner expert champion difficulty mechanics comments gamer longplay speedrun tas tasvideos
"""
GENERIC = frozenset(_GENERIC_TEXT.split())
NUMBER = re.compile(r"^\d{1,4}$")  # a year, a score or a count says nothing about the workspace


class Skip(Exception):
    """The research is skipped (no overview, or an unidentified program)."""


def overview(ws: Workspace) -> dict[str, Any] | None:
    from rc64.semantics.rewritten import early_pages  # noqa: PLC0415

    rec = early_pages(ws.semantics().get("_program", {})).get("overview")
    return rec if isinstance(rec, dict) else None


def gate(ov: dict[str, Any] | None) -> str | None:
    """Why the research is skipped, or None when it may search."""
    if ov is None:
        return "no overview yet: run /re-overview first"
    status = (ov.get("identification") or {}).get("status")
    if status == "unidentified":
        return "the overview did not identify the program from its own text and screens"
    if status not in ("identified", "guess"):
        return f"the overview's identification status is {status!r}"
    return None


def words(text: str) -> set[str]:
    return {w.lower() for w in re.findall(r"[A-Za-z0-9]+", text)}


def own_words(ident: dict[str, Any]) -> set[str]:
    """The program's own search words: its title, author, publisher, year and alternatives."""
    got: set[str] = set()
    for f in ("title", "author", "publisher", "year"):
        if ident.get(f):
            got |= words(str(ident[f]))
    for alt in ident.get("alternatives") or []:
        got |= words(str(alt))
    return got


def allowed_words(ident: dict[str, Any]) -> set[str]:
    return own_words(ident) | GENERIC


def _cited_strings(ov: dict[str, Any], facts: Facts) -> list[str]:
    ident = ov["identification"]
    want = [c for e in ident.get("evidence", []) for c in e.get("cites", [])]
    want += [c for t in ov.get("terms", []) for c in t.get("cites", [])]
    by_id = facts.by_id()
    out: list[str] = []
    for c in dict.fromkeys(want):
        rec = by_id.get(c)
        if rec is None or rec.type != "text_value":
            continue
        for s in rec.data.get("strings", []):
            t = " ".join(plain(s.get("text") or "").split())
            if t:
                out.append(f"{c}: {t!r}")
    return out


def build(ws: Workspace, facts: Facts | None = None) -> str:
    """The brief, or `Skip` with the reason."""
    ov = overview(ws)
    why = gate(ov)
    if why is not None or ov is None:
        raise Skip(why or "no overview")
    facts = facts if facts is not None else Facts.load(ws)
    ident = ov["identification"]
    status = ident["status"]
    sk = ov.get("sketch") or {}
    out = [f"# Research brief ({PROMPT_VERSION})", ""]
    if status == "guess":
        out += [
            "Basis: guess. The overview only guessed the program: everything found rests on a "
            "guess and is marked so; no item may be high confidence; the subject may be the "
            "guessed title or one of the alternatives.",
        ]
    else:
        out.append("Basis: identified (from the program's own text and screens).")
    out += ["", "## Identification", ""]  # (no version: a key follows what it says)
    for f in ("title", "author", "publisher", "year", "kind"):
        out.append(f"- {f}: {ident.get(f) if ident.get(f) else 'unknown'}")
    out.append(f"- alternatives: {', '.join(ident.get('alternatives') or []) or 'none'}")
    out.append(f"- note: {' '.join(str(ident.get('note') or '').split())}")
    out += ["", "## What the program shows (the overview's evidence)", ""]
    out += [f"- {' '.join(e['claim'].split())}" for e in ident.get("evidence", [])] or ["- none"]
    out += ["", "## The program's own strings the overview cites", ""]
    out += [f"- {s}" for s in _cited_strings(ov, facts)] or ["- none"]
    out += ["", "## The overview's picture of the program (to judge a match)", ""]
    out.append("- terms: " + (", ".join(t["term"] for t in ov.get("terms", [])) or "none"))
    out.append("- phases: " + (", ".join(p["name"] for p in sk.get("phases", [])) or "none"))
    out.append(f"- summary: {' '.join(str(sk.get('summary') or 'none').split())}")
    out += ["", "## Search words", ""]
    out.append("The program's own: " + (" ".join(sorted(own_words(ident))) or "none"))
    out.append(
        "Generic (any query may add these): "
        + " ".join(sorted(GENERIC))
        + " (and years or numbers of up to four digits)"
    )
    out += ["", "## Sections", ""]
    out += [f"- `{s}`: {SECTION_TITLES[s]}" for s in SECTIONS]
    return "\n".join(out) + "\n"

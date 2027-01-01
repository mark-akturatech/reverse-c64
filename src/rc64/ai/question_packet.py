"""The packet of the session that answers a program's open questions.

The questions first, each once with every place it stands at; then what is written outside the
source (the early pages line by line, which the answers bring up to date) and what the program can
be run with; then the whole program as the deep rewrite reads it (`deep_packet.whole_lines`).
Built from the state below the answers, so recording one moves nothing. It is never cut
(`deep_packet.needs`).
"""

from __future__ import annotations

from math import ceil
from typing import Any

from rc64.ai import deep_packet, docs_packet, research_packet
from rc64.ai.questions import EARLY, Item, page_texts
from rc64.ai.rewrite_select import Scene
from rc64.semantics.shown import names_of

PROMPT_VERSION = "questions/1"
OUT_EACH, OUT_BASE = 420, 6_000  # tokens of one question's answer, and beside them (provisional)


def output(left: int) -> int:
    return OUT_BASE + OUT_EACH * left


def needs(text: str, left: int) -> int:
    """What the session has to hold: the packet, its answers written and corrected once, and what it
    looks at on the way."""
    return deep_packet.tokens(text) + 3 * output(left) + deep_packet.AROUND


def share(text: str, left: int, window: int) -> int:
    """How many of the questions one session has room to answer: all it reads is the same whole
    program, so what does not fit beside it is the next session's, in even shares. 0: the program
    alone is too large."""
    room = window - needs(text, 0)
    most = max(0, room // (3 * OUT_EACH))
    return ceil(left / ceil(left / most)) if most and left else 0


def item_lines(s: Scene, it: Item) -> list[str]:
    names = names_of(s.facts)
    kind = "question" if it.asked else "left open in a text"
    out = [f"[{it.id}] {kind}: {it.text}"]
    for p in it.places:
        who = f" {s.name(p.subject)}" if "$" in p.subject else ""
        at = f" {p.at}" if p.at else ""
        said = "" if names.text(p.text) == it.text else f": {names.text(p.text)}"
        cites = f" [{', '.join(p.cites)}]" if p.cites else ""
        pid = f"({p.id}) " if p.id != it.id else ""
        out.append(f"  {pid}at {p.subject}{who}{at}{said}{cites}")
    return out


def question_lines(s: Scene, items: list[Item], closed: dict[str, dict[str, Any]]) -> list[str]:
    todo = [i for i in items if i.id not in closed]
    out = [f"## the questions ({len(todo)}): every one needs an end; one answer may end several"]
    for it in todo:
        out += item_lines(s, it)
    if closed:
        names = names_of(s.facts)
        out += ["", "## answered already by a later record (no answer needed)"]
        for it in items:
            if (c := closed.get(it.id)) is not None:
                out.append(f"- {it.text} ANSWER: {names.text(str(c['answer']))} "
                           f"[{', '.join(c['cites'])}]")  # fmt: skip
    return out


def page_lines(s: Scene) -> list[str]:
    """Every line of the early pages with the address an answer corrects it by."""
    names = names_of(s.facts)
    prog = s.records.get("_program") or {}
    out = [
        "## texts outside the source (early readings, made before the program was understood: "
        "correct with `texts` every line the finished program shows wrong or vague)"
    ]
    for page in EARLY:
        if isinstance(prog.get(page), dict):
            out += [f"[{page}:{path}] {names.text(t)}" for path, t in page_texts(prog[page], "")]
    return out


def picture_lines(s: Scene) -> list[str]:
    """The pictures the profile runs made, to read before a look of one's own."""
    d = s.ws.dir / "profile" / "pictures"
    got = sorted(p.name for p in d.glob("*.png")) if d.is_dir() else []
    return ["## pictures of the recorded runs (script and frame in the name; in "
            "`.rc64/profile/pictures/` of the workspace)", ", ".join(got) or "none"]  # fmt: skip


def search_lines(s: Scene) -> list[str]:
    """What may leave the machine: the research pass's rule."""
    ident = ((s.records.get("_program") or {}).get("overview") or {}).get("identification") or {}
    own = " ".join(sorted(research_packet.own_words(ident))) or "none"
    return ["## words a web search may hold: these and no others (numbers too)",
            f"the program's own: {own}",
            f"generic: {' '.join(sorted(research_packet.GENERIC))}"]  # fmt: skip


def build(s: Scene, items: list[Item], closed: dict[str, dict[str, Any]]) -> str:
    from rc64.ai.overview_packet import _scrub  # noqa: PLC0415

    lines = [
        f"# rc64 questions packet ({PROMPT_VERSION})",
        "A finished program and everything its earlier readers left open. Read all of it, then "
        "answer every question. A header's frame is shown as `//---`; you never write it.",
        "",
        *question_lines(s, items, closed),
        "",
        *page_lines(s),
        "",
        *docs_packet.script_lines(s.ws),
        "",
        *picture_lines(s),
        "",
        *search_lines(s),
        "",
        *deep_packet.whole_lines(s, []),
    ]
    return _scrub("\n".join(lines) + "\n", s.ws)

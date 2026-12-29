"""The deep rewrite after the answers: when it has to wait, and what it is
asked
when it was there before them.

A program whose questions have no end yet is not rewritten: `still_open` counts them. One whose
deep rewrite was written before any answer is read again only where the answers changed it: the
program in short, the answers, and per file the changed subjects whole with every line elsewhere
that names them. A file with none is not asked. No model calls, nothing written.
"""

from __future__ import annotations

import re
from typing import Any

from rc64.ai import deep_packet, questions, rewrite_packet
from rc64.ai.rewrite_select import Scene, addr_key
from rc64.semantics import layers
from rc64.store.workspace import Workspace

PROMPT_VERSION = "deep-again/1"
KEY = re.compile(r"([rvduc]:\$[0-9A-F]{4}\S*)\s")
WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def still_open(ws: Workspace) -> int:
    """How many questions have no end (0: the deep rewrite may start)."""
    from rc64.ai import question_write  # noqa: PLC0415

    sem = ws.semantics()
    mine = (sem.get("_program") or {}).get(layers.ANSWERS)
    if isinstance(mine, dict) and mine.get("complete"):
        return 0
    items = questions.collect(question_write.scene(ws))
    ended = set(questions.answered(sem))
    # (a program with nothing to ask needs the record that says so: the next stage's free write)
    return max(1, sum(1 for i in items if i.id not in ended))


def refusal(n: int) -> str:
    return (f"{n} question(s) about the program have no answer yet: run /re-answer first (the "
            "deep rewrite does not start on open questions)")  # fmt: skip


def again(s: Scene) -> bool:
    """This scene is a second session's: a deep rewrite, answers over it, and now what they
    moved."""
    return s.layer == layers.AGAIN


def changed(s: Scene) -> list[str]:
    mine = (s.records.get("_program") or {}).get(layers.ANSWERS) or {}
    return sorted((k for k in mine.get("changed") or [] if k in s.home), key=addr_key)


def contexts(s: Scene) -> list[str]:
    """The files a session is asked about."""
    if not again(s):
        return s.contexts
    mine = {s.home[k] for k in changed(s)}
    return [c for c in s.contexts if c in mine]


def blocks(rows: list[str]) -> list[tuple[str | None, list[str]]]:
    """A file's source lines by subject: a key's line with the header above it and all below."""
    out: list[tuple[str | None, list[str]]] = [(None, [])]
    held: list[str] = []
    for ln in rows:
        m = KEY.match(ln)
        if m is not None:
            out.append((m.group(1), [*held, ln]))
            held = []
        elif ln[:1] in (" ", "") and not out[-1][1]:
            held.append(ln)
        elif ln.strip().startswith("//") or not ln.strip():
            held.append(ln)  # (a comment on its own line: the next subject's, or this one's)
        else:
            out[-1][1].extend([*held, ln])
            held = []
    out[-1][1].extend(held)
    return [(k, x) for k, x in out if x]


def file_lines(s: Scene, ctx: str) -> list[str]:
    todo = set(changed(s))
    names = {s.name(k): k for k in todo}
    own: list[str] = []
    uses: list[str] = []
    for k, rows in blocks(deep_packet.file_lines(s, ctx)):
        if k in todo:
            own += [*rows, ""]
        elif k is not None:
            hit = [ln for ln in rows if names.keys() & set(WORD.findall(ln))]
            uses += [f"in {s.name(k)}:", *hit] if hit else []
    mine = [k for k in todo if s.home[k] == ctx]
    shown = "\n".join(own)
    more = [f"{k} {s.name(k)}: {(s.records.get(k) or {}).get('purpose') or '-'}"
            for k in sorted(mine, key=addr_key) if f"{k} " not in shown]  # fmt: skip
    return ["## subjects the answers changed, as the source has them", *own, *more, "",
            "## other lines of this file that name them", *(uses or ["none"])]  # fmt: skip


def build(s: Scene) -> str:
    from rc64.ai.overview_packet import _scrub  # noqa: PLC0415

    order = ", ".join(f"`{c}`" for c in contexts(s))
    lines = [
        f"# rc64 deep rewrite packet, second reading ({PROMPT_VERSION})",
        "This program had its deep rewrite; since then its open questions were answered and the "
        "subjects below changed. Read all of it, then answer these files one by one: "
        f"{order}. Only what the answers make wrong, vague or inconsistent needs an edit. "
        "A header's frame is shown as `//---`; you never write it.",
        "",
        *rewrite_packet.program_lines(s),
        "",
        *deep_packet.question_lines(s),
        "",
        *deep_packet.confirmed_lines(s),
    ]
    for ctx in contexts(s):
        lines += ["", f"# file `{ctx}`", "", *file_lines(s, ctx)]
    return _scrub("\n".join(lines) + "\n", s.ws)


def packet(s: Scene) -> tuple[str, str]:
    """The session's packet and its prompt version."""
    if again(s):
        return build(s), PROMPT_VERSION
    return deep_packet.build(s), deep_packet.PROMPT_VERSION


def refused(ws: Workspace, states: dict[str, Any], repeat: bool) -> str | None:
    """Why the session may not be asked: there are questions with no end."""
    asks = {"ask", "moved"} if repeat else {"ask"}
    if not asks & set(states.values()) or not (n := still_open(ws)):
        return None
    return refusal(n)

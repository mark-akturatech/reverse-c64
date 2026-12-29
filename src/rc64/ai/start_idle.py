"""The closing question about a start: what the program does when
nobody touches it. Same task, agent and store as the path's questions."""

from __future__ import annotations

from typing import Any

from rc64.ai.overview import Finding
from rc64.start import idle
from rc64.start.search import Search

FIELDS = {"do", "what", "says", "cites"}


def open_for(s: Search) -> bool:
    """A start was proven and nobody has said yet what it does on its own."""
    got = s.state.get("idle")
    return s.state["final"] is not None and got is not None and got["answer"] is None


def build(s: Search) -> str:
    facts = s.state["idle"]["facts"]
    final = s.state["final"]
    out = [
        "PROGRAM START, LAST QUESTION: what does the program do when nobody touches it?", "",
        f"The start {final['start']} at {s.state['idle']['entry']} was proven: the machine saved "
        "there shows the path's later screens. That machine was then run on by itself, with no "
        "key and no joystick.", "", *idle.lines(facts), "",
    ]  # fmt: skip
    for r in facts["screens"]:
        out += [f"{r['id']}  frame {r['frame']}: {r['mode']}, picture {r['picture']}"]
        out += [f"      | {t}" for t in r["text"]]
    out += ["", "THE QUESTION", "",
            "Look at every picture. Say what the program does on its own, as `idle`."]  # fmt: skip
    return "\n".join(out) + "\n"


def view_list(s: Search) -> list[str]:
    return [str((s.dir / r["picture"]).relative_to(s.ws.root))
            for r in s.state["idle"]["facts"]["screens"]]  # fmt: skip


def check(a: Any, s: Search) -> list[Finding]:
    if not isinstance(a, dict) or a.get("do") != "idle" or set(a) != FIELDS:
        return [Finding("schema", "answer", "an object with `do`: `idle`, `what`, `says`, `cites`")]
    out = []
    if a["what"] not in idle.WHAT:
        out.append(Finding("schema", "what", "one of " + ", ".join(idle.WHAT)))
    if not isinstance(a["says"], str) or not a["says"].strip():
        out.append(Finding("schema", "says", "one or two plain sentences"))
    ids = {r["id"] for r in s.state["idle"]["facts"]["screens"]}
    if not isinstance(a["cites"], list) or not a["cites"] or not set(map(str, a["cites"])) <= ids:
        out.append(Finding("citation", "cites", "ids of the pictures: " + ", ".join(sorted(ids))))
    return out

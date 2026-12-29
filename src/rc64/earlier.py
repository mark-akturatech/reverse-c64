"""What a stage that ran before the program changed in it and added to it (the `earlier_change`
and `added_code` facts), as the source, `rc64 show routine` and the AI packets say it. Nothing is
printed where a workspace has no such facts, so no other packet moves."""

from __future__ import annotations

import re
from typing import Any

from rc64.analyze.util import parse_hex

WHO = "a stage that ran before the program (a crack, trainer or loader)"
ADDED = f"Not the program's own code: added by {WHO}. Only an instruction that stage " \
        "changed leads to it."  # fmt: skip


def _was(d: dict[str, Any]) -> str:
    return "; ".join(d["was"]) if d.get("was") else ".byte " + ",".join(d["before"])


def marks(r: Any, facts: Any) -> None:
    """Into the renderer's prose: a line above each changed place with what it held, and a
    header on each added routine (in front of a header it has)."""
    from rc64 import kbdata  # noqa: PLC0415
    from rc64.render import comments  # noqa: PLC0415

    def named(m: re.Match[str]) -> str:
        at = int(m.group(1), 16)
        got = comments.comment_ref(r, at)
        return str(kbdata.symbols().get(at, got)) if got.startswith("$") else got

    for c in facts.of("earlier_change"):
        a, d = parse_hex(c.data["start"]), c.data
        was = comments.ADDRESS.sub(named, _was(d))
        text = f"Changed by an earlier stage (crack, trainer or loader): was {was}"
        if d["code"]:
            r.prose.blocks[a] = "\n".join(x for x in (text, r.prose.blocks.get(a)) if x)
        else:
            old = r.strings.get(a)  # (a string left as bytes there: one line for both)
            r.strings[a] = f"// {text}" + (f"; now {old[3:]}" if old else "")
    for c in facts.of("added_code"):
        for rid in c.data["routines"] or [f"r:{c.data['entry']}"]:
            a = parse_hex(rid[2:])
            r.prose.headers[a] = "\n".join(x for x in (ADDED, r.prose.headers.get(a)) if x)


def _change(c: Any) -> str:
    d = c.data
    now = "; ".join(d["now"]) if d.get("now") else ".byte " + ",".join(d["after"])
    return f"{d['start']}: was {_was(d)}, is {now}  (written by {', '.join(d['by'])})  [{c.id}]"


def routine_lines(facts: Any, rid: str, ins: set[int]) -> list[str]:
    """For one routine: that it was added, and its instructions that were changed."""
    out = [
        f";     this routine was added: only {', '.join(c.data['via'])} leads to it  "
        f"[{c.id}, {c.authority}]"
        for c in facts.of("added_code") if rid in c.data["routines"]
    ]  # fmt: skip
    out += [f";     {_change(c)}" for c in facts.of("earlier_change")
            if parse_hex(c.data["start"]) in ins]  # fmt: skip
    return [f";   --- not the program's own: {WHO}", *out] if out else []


def program_lines(facts: Any) -> list[str]:
    """For a whole-program packet."""
    out = [f"  changed {_change(c)}" for c in facts.of("earlier_change")]
    for c in facts.of("added_code"):
        spans = ", ".join(f"{a}-{b}" for a, b in c.data["ranges"])
        out.append(f"  added {', '.join(c.data['routines']) or c.data['entry']}: {spans}, entered "
                   f"from {', '.join(c.data['via'])}  [{c.id}, {c.authority}]")  # fmt: skip
    if not out:
        return []
    return [f"## not the program's own: what {WHO} changed and added (describe none of it as the "
            "program's design; cite the ids)", *out]  # fmt: skip

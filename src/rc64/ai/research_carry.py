"""The research carry: a moved brief keeps its research while the
identification stands.

The research key is the whole brief, which also holds the overview's summary, terms and phases
(so a page can be judged to describe this program). A reworded overview moves the key, but what
the research rests on is the identification: the basis, title, author, publisher, year and the
program's own strings the overview cites. When those are the same as in the brief the latest
accepted research was asked on (read from the packet archive), that answer is stored again
under today's key as `carried`, with where it came from. Nothing here calls a model or the web.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from rc64.ai import answers, packet_archive
from rc64.ai.research_packet import PROMPT_VERSION, SUBJECT, TASK

FIELDS = ("title", "author", "publisher", "year")
_STRING = re.compile(r"^- [^\s:]+:\S*: (.*)$")


def identity(brief: str) -> dict[str, Any]:
    """What the research rests on, read from a brief's text: basis, title, author, publisher,
    year, and the sorted texts of the strings cited (without their fact ids, which move)."""
    out: dict[str, Any] = {"basis": None, **dict.fromkeys(FIELDS), "strings": []}
    section = ""
    strings: list[str] = []
    for line in brief.splitlines():
        if line.startswith("Basis: "):
            out["basis"] = line.split()[1].rstrip(".")
        elif line.startswith("## "):
            section = line[3:].strip().lower()
        elif section == "identification" and line.startswith("- "):
            name, _, value = line[2:].partition(": ")
            if name in FIELDS:
                out[name] = value.strip()
        elif section.startswith("the program's own strings") and line.startswith("- "):
            m = _STRING.match(line)
            if m:
                strings.append(m.group(1).strip())
    out["strings"] = sorted(strings)
    return out


def latest_accepted(store: answers.Store, key: str) -> dict[str, Any] | None:
    """The last accepted research answer under another key (live or carried)."""
    got = None
    for r in store.records():
        if (r.get("task") == TASK and r.get("subject") == SUBJECT and r.get("key") != key
                and r.get("outcome") == "accepted"):  # fmt: skip
            got = r
    return got


def carry(ws_root: Path, store: answers.Store, key: str, brief: str) -> dict[str, Any] | None:
    """The carried record now stored under `key`, or None (no earlier answer, its brief not
    archived, or another identification)."""
    prev = latest_accepted(store, key)
    if prev is None:
        return None
    old = packet_archive.load(ws_root, prev["key"])
    if old is None:
        return None
    was, now = identity(old), identity(brief)
    if was != now:
        return None
    rec = answers.make(TASK, SUBJECT, brief, prev["answer"], prompt_version=PROMPT_VERSION,
                       actions=[["ai", "research", "write"]], model=prev.get("model"),
                       tier=prev.get("tier"), effort=prev.get("effort"),
                       source="carried")  # fmt: skip
    rec["carried"] = {
        "from": prev["key"], "decision": "carry",
        "reasons": ["the identification is unchanged (basis, title, author, publisher, year, "
                    "strings cited); only the overview's wording moved the brief"],
    }  # fmt: skip
    store.put(rec, brief)
    packet_archive.save(ws_root, key, brief)
    return rec

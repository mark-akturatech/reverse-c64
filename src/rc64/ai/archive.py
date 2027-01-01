"""Where the original program is kept: `_program.archive`, and the README's line.

One page of a well-known archive that has this publisher's version for this machine, so that a
visitor can play it. Always the page, never the file behind it. An original comes before a cracked
copy, which counts when there is no other: that is for the record only, a release names no crack.
"""

from __future__ import annotations

import re
from typing import Any

from rc64.ai.overview import Finding, S, schema_findings
from rc64.ai.scores import BAD, DATE
from rc64.store.workspace import Workspace

# the archives in the order they are looked at, with the address of a program's page
PAGES = {
    "the Internet Archive": re.compile(r"https://archive\.org/details/[\w.-]+"),
    "c64g.com": re.compile(r"https://c64g\.com/games/[\w.-]+"),
}
COPIES = ("original", "cracked")
SCHEMA = {
    "by": ("enum", tuple(PAGES)),
    "copy": ("enum", COPIES),
    "url": S,
    "accessed": S,
    "version": S,
}
# a copy somebody changed, as the file names of the collections mark it: cracked, trained, hacked
CHANGED = re.compile(r"_(?:cr|t|h)_")


def check(rec: Any, ov: dict[str, Any] | None, match: str | None) -> list[Finding]:
    out: list[Finding] = []
    schema_findings(rec, SCHEMA, "archive", out)
    if out:
        return out
    if ((ov or {}).get("identification") or {}).get("status") != "identified":
        out.append(Finding("not_identified", "archive", "no page for a program only guessed"))
    if match != "confirmed":
        out.append(Finding("latched", "archive", f"the match is {match}: it may be another's"))
    if not PAGES[rec["by"]].fullmatch(rec["url"]):
        out.append(Finding("bad_url", "archive.url", "the program's page there "
                           "(https://archive.org/details/<id>, https://c64g.com/games/<name>), "
                           "never a download"))  # fmt: skip
    elif rec["copy"] == "original" and CHANGED.search(rec["url"]):
        out.append(Finding("changed_copy", "archive.copy", "its name says cracked or changed"))
    if not DATE.match(rec["accessed"]):
        out.append(Finding("schema", "archive.accessed", "a date YYYY-MM-DD"))
    if not rec["version"].strip() or BAD.search(rec["version"]):
        out.append(Finding("bad_text", "archive.version", "one line with no markup"))
    return out


def write(ws: Workspace, rec: dict[str, Any]) -> None:
    from rc64.ai.answers import now  # noqa: PLC0415
    from rc64.semantics.lock import locked  # noqa: PLC0415
    from rc64.semantics.lock import write as write_semantics  # noqa: PLC0415

    with locked(ws):
        sem = ws.semantics()
        sem["_program"] = {**sem.get("_program", {}), "archive": {"written": now(), **rec}}
        write_semantics(ws, sem)


def lines(program: dict[str, Any]) -> list[str]:
    rec = program.get("archive")
    if not rec or rec["copy"] != "original":
        return []
    return [f"The original is kept at [{rec['by']}]({rec['url']}).", ""]

"""What reviewers and players gave a program: `_program.scores`, and the README's lines.

A score is copied from the page that prints it, on the scale it was given in, with who gave it,
when, and the day it was read. It is for this program on this machine in this publisher's version,
which the entry has to show; an average over machines is no score of it. Nothing found is nothing
said.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from rc64.ai.overview import SN, Finding, S, schema_findings
from rc64.store.workspace import Workspace

KINDS = ("magazine", "site", "players")
ENOUGH = 10  # votes from which the players' score counts for something
# per machine, the magazines that come before any other one
FIRST = {"c64": ("zzap!64", "zzap64", "zzap! 64", "zzap 64")}
SCHEMA = {"by": S, "kind": ("enum", KINDS), "score": S, "when": SN, "votes": "int?", "url": S,
          "accessed": S, "version": S}  # fmt: skip
SCORE = re.compile(r"^(\d{1,3}(?:\.\d{1,2})?)(%|/(\d{1,3}))$")
DATE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])-\d{2}$")
BAD = re.compile(r"[\n\r`<>|\[\]\x00-\x08]")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December")  # fmt: skip


def check(rows: Any, ov: dict[str, Any] | None, match: str | None) -> list[Finding]:
    """`match`: what the research said of the pages it found."""
    out: list[Finding] = []
    schema_findings(rows, [SCHEMA], "scores", out)
    if out or not rows:
        return out
    if ((ov or {}).get("identification") or {}).get("status") != "identified":
        out.append(Finding("not_identified", "scores", "no score for a program only guessed"))
    if match != "confirmed":
        out.append(Finding("latched", "scores", f"the match is {match}: it may be another's"))
    for i, r in enumerate(rows):
        p = f"scores[{i}]"
        got = SCORE.match(r["score"].strip())
        if got is None or float(got[1]) > float(got[3] or 100) or got[3] == "0":
            out.append(Finding("score", f"{p}.score", "as it is printed: 97%, 8/10, 4.5/5"))
        u = urlparse(r["url"])
        if u.scheme not in ("http", "https") or not u.netloc or re.search(r"[\s()<>]", r["url"]):
            out.append(Finding("bad_url", f"{p}.url", "http(s) with a host; ( and ) as %28 %29"))
        if not DATE.match(r["accessed"]):
            out.append(Finding("schema", f"{p}.accessed", "a date YYYY-MM-DD"))
        if r["kind"] == "magazine" and r["when"] is None:
            out.append(Finding("score", f"{p}.when", "a magazine's issue or month"))
        if r["kind"] == "players" and (r["votes"] or 0) < 1:
            out.append(Finding("score", f"{p}.votes", "how many players voted"))
        out += [Finding("bad_text", f"{p}.{k}", "one line with no markup")
                for k in ("by", "when", "version") if r[k] and BAD.search(r[k])]  # fmt: skip
    return out


def write(ws: Workspace, rows: list[dict[str, Any]]) -> None:
    from rc64.ai.answers import now  # noqa: PLC0415
    from rc64.semantics.lock import locked  # noqa: PLC0415
    from rc64.semantics.lock import write as write_semantics  # noqa: PLC0415

    with locked(ws):
        sem = ws.semantics()
        sem["_program"] = {**sem.get("_program", {}), "scores": {"written": now(), "rows": rows}}
        write_semantics(ws, sem)


def ranked(rows: list[dict[str, Any]], machine: str = "c64") -> list[dict[str, Any]]:
    """Most important first: the machine's own magazine, the players, other magazines, sites, and
    last a vote of a few players."""
    first = FIRST.get(machine, ())

    def rank(r: dict[str, Any]) -> tuple[int, int]:
        votes = int(r["votes"] or 0)
        if r["by"].lower() in first:
            return 0, 0
        if r["kind"] == "players":
            return (1 if votes >= ENOUGH else 4), -votes
        return (2 if r["kind"] == "magazine" else 3), 0

    return sorted(rows, key=rank)


def said(r: dict[str, Any]) -> str:
    """One score as a sentence."""
    by, score = f"[{r['by']}]({r['url']})", r["score"].strip()
    if r["kind"] != "players":
        return f"{by} gave it {score}" + (f" ({r['when']})." if r["when"] else ".")
    year, month, _day = r["accessed"].split("-")
    votes = f"{r['votes']:,} vote" + ("s" if r["votes"] != 1 else "")
    return f"Players at {by} give it {score} ({votes}, read in {MONTHS[int(month) - 1]} {year})."


def lines(program: dict[str, Any]) -> list[str]:
    """The README's part: one score as a sentence, more as a list, [] when there is none."""
    got = [said(r) for r in ranked((program.get("scores") or {}).get("rows") or [])]
    if len(got) < 2:
        return [*got, ""] if got else []
    return ["What reviewers and players thought of it:", "", *(f"- {x}" for x in got), ""]

"""Who wrote a program's music, and the known tunes it borrows: `_program.music`.

Only what a page (or the program itself) says of this version of the program. Nobody named is
nothing said: many simple tunes are the programmer's own, and no one wrote that down.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from rc64.ai.overview import SN, Finding, S, schema_findings
from rc64.ai.scores import BAD, DATE
from rc64.store.workspace import Workspace

SOURCE = {"url": S, "accessed": S, "says": S}
SCHEMA: dict[str, Any] = {
    "composer": SN,
    "source": ("obj?", SOURCE),  # of the composer
    "borrowed": [{"tune": S, "by": SN, "where": S, **SOURCE}],
}


def check(rec: Any, ov: dict[str, Any] | None, match: str | None) -> list[Finding]:
    out: list[Finding] = []
    schema_findings(rec, SCHEMA, "music", out)
    if out:
        return out
    if (rec["composer"] is None) != (rec["source"] is None):
        out.append(Finding("music", "music.source", "a composer has a source, and no other"))
    rows = [("music.source", rec["source"])] if rec["source"] else []
    rows += [(f"music.borrowed[{i}]", r) for i, r in enumerate(rec["borrowed"])]
    if rows and ((ov or {}).get("identification") or {}).get("status") != "identified":
        out.append(Finding("not_identified", "music", "no credit for a program only guessed"))
    if rows and match != "confirmed":
        out.append(Finding("latched", "music", f"the match is {match}: it may be another's"))
    for p, r in rows:
        u = urlparse(r["url"])
        if u.scheme not in ("http", "https") or not u.netloc or set(r["url"]) & set(" ()<>"):
            out.append(Finding("bad_url", f"{p}.url", "http(s) with a host; ( and ) as %28 %29"))
        if not DATE.match(r["accessed"]):
            out.append(Finding("schema", f"{p}.accessed", "a date YYYY-MM-DD"))
        out += [Finding("bad_text", f"{p}.{k}", "one line with no markup")
                for k in ("tune", "by", "where") if r.get(k) and BAD.search(r[k])]  # fmt: skip
    if rec["composer"] and BAD.search(rec["composer"]):
        out.append(Finding("bad_text", "music.composer", "one line with no markup"))
    return out


def write(ws: Workspace, rec: dict[str, Any]) -> None:
    from rc64.ai.answers import now  # noqa: PLC0415
    from rc64.semantics.lock import locked  # noqa: PLC0415
    from rc64.semantics.lock import write as write_semantics  # noqa: PLC0415

    with locked(ws):
        sem = ws.semantics()
        sem["_program"] = {**sem.get("_program", {}), "music": {"written": now(), **rec}}
        write_semantics(ws, sem)


def row(program: dict[str, Any]) -> tuple[str, str, str] | None:
    """The README's table row (what, value, where it comes from), None when nobody is named."""
    rec = program.get("music") or {}
    if not rec.get("composer"):
        return None
    return "Music", rec["composer"], f"[published]({rec['source']['url']})"


def lines(program: dict[str, Any]) -> list[str]:
    """What the README says beside the sound file: the composer and the borrowed tunes."""
    rec = program.get("music") or {}
    out = [f"- Music by {rec['composer']}"] if rec.get("composer") else []
    for r in rec.get("borrowed") or []:
        by = f" by {r['by']}" if r["by"] else ""
        out.append(f"- {r['where'][:1].upper()}{r['where'][1:]}: [{r['tune']}]({r['url']}){by}")
    return out

"""Hosts and pages a run must not open or cite.

`.rc64/ai/deny.json` (`{"deny": ["github.com/owner/repo", "example.org"]}`) keeps a
scoring reference from leaking into the answers being scored. rc64 holds no list of its own. A
pattern matches a URL, case-insensitively and after its scheme, when the URL's `host/path`
starts with it (a bare host also matches its subdomains).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

URL = re.compile(r"https?://[^\s\"'<>)\]]+", re.IGNORECASE)


def path(ws_root: Path) -> Path:
    return ws_root / ".rc64" / "ai" / "deny.json"


def load(ws_root: Path | None) -> list[str]:
    if ws_root is None:
        return []
    p = path(ws_root)
    if not p.is_file():
        return []
    data = json.loads(p.read_text(encoding="utf-8"))
    return [str(x).lower().strip("/") for x in data.get("deny", []) if str(x).strip()]


def _bare(url: str) -> str:
    u = re.sub(r"^[a-z]+://", "", url.strip().lower())
    return u.removeprefix("www.")


def denied(url: str, patterns: list[str]) -> str | None:
    """The first pattern `url` falls under, or None."""
    u = _bare(url)
    host = u.split("/", 1)[0]
    for p in patterns:
        p = p.removeprefix("www.")
        if "/" in p:
            if u == p or u.startswith(p + "/") or u.startswith(p + ".git") or u.startswith(p + "?"):
                return p
        elif host == p or host.endswith("." + p):
            return p
    return None


def urls_in(value: Any) -> list[str]:
    """Every http(s) URL in any string inside `value`."""
    out: list[str] = []
    if isinstance(value, str):
        out += [u.rstrip(".,;:") for u in URL.findall(value)]
    elif isinstance(value, dict):
        for v in value.values():
            out += urls_in(v)
    elif isinstance(value, list):
        for v in value:
            out += urls_in(v)
    return out


def fetched(transcript: Path) -> list[str]:
    """The URLs a subagent's transcript fetched (WebFetch `url` inputs), in order."""
    out: list[str] = []
    for line in transcript.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        msg = rec.get("message") if isinstance(rec, dict) else None
        content = msg.get("content") if isinstance(msg, dict) else None
        if not isinstance(content, list):
            continue
        for c in content:
            if not isinstance(c, dict) or c.get("type") != "tool_use":
                continue
            inp = c.get("input") or {}
            if c.get("name") == "WebFetch" and isinstance(inp.get("url"), str):
                out.append(inp["url"])
    return out

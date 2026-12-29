"""`rc64 review`: what a human should look at after the facts moved. Reads the store only.

Listed, grouped and in address order: semantics records that are stale, absorbed, orphaned or
unstamped (with the reason and the id each now follows), new unnamed pieces left by splits,
deferred proposals, and refused and lapsed proposals with their reason codes.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from rc64.analyze.util import parse_hex
from rc64.facts import Facts
from rc64.semantics import naming
from rc64.store.workspace import Workspace

STATUSES = ("current", "stale", "absorbed", "orphaned", "unstamped")
OUTCOMES = ("accepted", "refused", "lapsed", "superseded", "deferred")


def _addr(key: str) -> int:
    try:
        return parse_hex(key.split(":", 1)[1][:5])
    except (ValueError, IndexError):
        return 0x10000


def collect(ws: Workspace) -> dict[str, Any]:
    from rc64.proposals import filing  # noqa: PLC0415

    facts = Facts.load(ws)
    records: list[dict[str, Any]] = []
    pieces: list[dict[str, str]] = []
    for s in sorted(facts.of("semantic_status"), key=lambda s: (_addr(s.data["key"]), s.id)):
        d = s.data
        if d["status"] == "current":
            continue
        row: dict[str, Any] = {
            k: d[k] for k in ("key", "status", "reason", "detail", "follows", "was") if k in d
        }
        records.append(row)
        pieces += [{"id": p, "from": d["key"]} for p in d.get("new_pieces", [])]
    records += refused_labels(facts)
    rows = filing.listing(ws)
    return {
        "records": records,
        "new_pieces": sorted(pieces, key=lambda p: _addr(p["id"])),
        "deferred": [r for r in rows if r["outcome"] == "deferred"],
        "refused": [r for r in rows if r["outcome"] in ("refused", "lapsed")],
    }


def refused_labels(facts: Facts) -> list[dict[str, Any]]:
    """Labels in `semantics.json` that the prefix rules now refuse (the cell profile changed,
    or the label predates the rule), as `stale` with the rule."""
    out = []
    for key, rec in sorted(facts.semantics.items(), key=lambda kv: (_addr(kv[0]), kv[0])):
        if key.startswith("_") or not isinstance(rec, dict) or not rec.get("label"):
            continue
        addr = naming.target_addr(facts, key)
        why = None if addr is None else naming.prefix_refusal(str(rec["label"]), addr, facts)
        if why is not None:
            out.append(
                {"key": key, "status": "stale", "reason": "prefix_unsupported", "detail": why}
            )
    return out


def lines(found: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for status in STATUSES[1:]:
        rows = [r for r in found["records"] if r["status"] == status]
        if not rows:
            continue
        out.append(f"{status} ({len(rows)}):")
        for r in rows:
            line = f"  {r['key']} {status}"
            if r.get("reason"):
                line += f" {r['reason']}"
            if r.get("detail"):
                line += f" ({r['detail']})"
            if r.get("follows") and r["follows"] != r["key"]:
                line += f", {'into' if status == 'absorbed' else 'follows'} {r['follows']}"
            if r.get("was"):
                line += f", was {r['was']}"
            out.append(line)
    if found["new_pieces"]:
        out.append(f"new unnamed pieces ({len(found['new_pieces'])}):")
        out += [f"  {p['id']} split from {p['from']}" for p in found["new_pieces"]]
    for title, key in (
        ("deferred proposals", "deferred"),
        ("refused and lapsed proposals", "refused"),
    ):
        rows = found[key]
        if not rows:
            continue
        out.append(f"{title} ({len(rows)}):")
        for r in rows:
            detail = f" [{r['detail']}]" if r.get("detail") else ""
            out.append(f"  {r['id']}  {r['text']}  {r['outcome']}: {r.get('reason')}{detail}")
    return out or ["nothing to review"]


def status_lines(ws: Workspace, facts: Facts) -> list[str]:
    """The semantics and proposals lines of `rc64 status` (none when there is neither)."""
    from rc64.proposals import filing  # noqa: PLC0415

    out = []
    for r in facts.of("packed_input"):
        d = r.data
        how = f"{d['packer']} signature" if d["packer"] else f"entropy {d['entropy']} bits/byte"
        out.append(
            f"packed: {r.authority}, {how}, payload {d['payload'][0]}-{d['payload'][1]}, "
            "unpack with rc64 unpack"
        )
    sigs = facts.of("signature_match")
    if sigs:
        fam: dict[str, list[str]] = {}
        for m in sigs:
            fam.setdefault(m.data["family"], []).append(m.data["name"])
        out.append(
            "signatures: "
            + ", ".join(
                f"{len(v)} {k} ({', '.join(sorted(set(v)))})" for k, v in sorted(fam.items())
            )
        )
    machines = facts.of("state_machine")
    if machines:
        parts = []
        for form in sorted({m.data["form"] for m in machines}):
            ms = [m for m in machines if m.data["form"] == form]
            inf = sum(1 for m in ms if m.authority == "inferred")
            parts.append(f"{len(ms)} {form} (derived {len(ms) - inf}, inferred {inf})")
        out.append("state machines: " + ", ".join(parts))
    tables = facts.of("command_table")
    if tables:
        cmds = [c for t in tables for c in t.data["commands"]]
        known = sum(1 for c in cmds if c["args"] is not None)
        out.append(f"command tables: {len(tables)} ({known} of {len(cmds)} commands counted)")
    offs = [a for a in facts.of("accessor") if a.data["size_evidence"] == "offset_table"]
    if offs:
        size = sum(parse_hex(a.data["end"]) - parse_hex(a.data["start"]) for a in offs)
        out.append(f"offset tables: {len(offs)} extents, {size} bytes")
    streams = facts.of("stream_object")
    conflicts = facts.of("stream_conflict")
    if streams or conflicts:
        size = sum(parse_hex(s.data["end"]) - parse_hex(s.data["start"]) for s in streams)
        out.append(f"streams: {len(streams)} objects, {size} bytes, {len(conflicts)} conflicts")
    by = Counter(s.data["status"] for s in facts.of("semantic_status"))
    if by:
        out.append("semantics: " + ", ".join(f"{k} {by[k]}" for k in STATUSES if by[k]))
    rows = filing.listing(ws)
    if rows:
        oc = Counter(r["outcome"] for r in rows)
        beaten = sum(1 for r in rows if r.get("claim") == "beaten")
        parts = []
        for k in (*OUTCOMES, "unchecked"):
            if oc[k]:
                parts.append(f"{k} {oc[k]}" + (f" (beaten {beaten})" if k == "accepted" else ""))
        out.append("proposals: " + ", ".join(parts))
    return out

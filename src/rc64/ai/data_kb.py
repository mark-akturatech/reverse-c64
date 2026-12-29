"""The KB layer of a data packet (ai-data, coordinator addition): what the knowledge base says
about the routines that read or write a group's objects, computed by rc64, never by a model.

For each accessor routine: its strong technique matches (kb-patterns: topic and the snippets or
patterns that carry it, with their strength) and the weak topics as links, and its
`algorithm_match` records. Then the known formats those strong topics document (the topic's
`variants`: tracker pattern bytes, sequence bytes, packer streams ...) and the snippets that
carry them, so a known player's command bytes are decoded from the KB rather than guessed.

The descriptive text sits between the routine packet's technique markers, which the answer key
leaves out; the key keeps one line instead, the KB entries the layer rests on with their grades
and content hashes (as the routine key keeps `Digest.match_entries` and its hashes), so a data
group is asked again only when a match it rests on, or that entry's text, changes."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from rc64.ai import routine_packet
from rc64.facts import Facts

HEAD = (
    "KB layer: the KB's technique matches and known algorithms of the routines that read or "
    "write these objects, and the formats those techniques document; strength 0-1 computed by "
    "rc64 (strong >= 0.6), never a model. A strong topic's formats are the first reading of a "
    "stream's bytes; cite kb:topic:<id> or kb:snippet:<ref> for what you take from them, and "
    "say so when the bytes do not fit any)"
)
# a topic variant that describes a byte format (rather than a recipe or a design choice)
FORMAT_WORDS = frozenset({"byte", "bytes", "pattern", "patterns", "sequence", "seqs", "track",
                          "stream", "streams", "command", "commands", "cmd", "cmds", "note",
                          "notes", "rest", "rests", "end", "ends", "format", "codes", "token",
                          "tokens", "opcode", "terminator"})  # fmt: skip


def _digest(facts: Facts, rid: str) -> Any:
    from rc64.ai import routines  # noqa: PLC0415

    return routines.routine_digest(facts, rid)


def _kb() -> Any:
    from rc64.kb.store import KB, KBError  # noqa: PLC0415
    from rc64.style.terms import _kb_dir  # noqa: PLC0415

    root = _kb_dir()
    try:
        return KB(root) if root is not None else None
    except (KBError, OSError):
        return None


def _sha(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:12]


def _shows(kb: Any, ref: str) -> str:
    try:
        return str(kb.snippet(ref).get("shows") or "").strip()
    except Exception:  # noqa: BLE001  (a dangling link)
        return ""


def lines(facts: Facts, users: list[str], sem: dict[str, Any], tool: dict[int, str]) -> list[str]:
    """The KB layer for a group whose objects `users` read or write (routine ids)."""
    from rc64.ai import var_packet  # noqa: PLC0415

    out = [f"{routine_packet.TECH_START}; {HEAD}"]
    entries: dict[str, str] = {}
    strong_topics: list[str] = []
    algos = {m.data["routine"]: m for m in facts.of("algorithm_match")}
    kb = _kb()
    for rid in sorted(users):
        dg = _digest(facts, rid)
        m = dg.matched if dg is not None else None
        name = var_packet.routine_name(sem, tool, rid)
        rows = []
        for tq in m.topics if m is not None else []:
            if tq.grade != "strong":
                continue
            rows.append(f"  strong {tq.strength:.2f} {tq.topic}: {tq.title}")
            if tq.topic not in strong_topics:
                strong_topics.append(tq.topic)
            for c in tq.candidates:
                if c.grade == "strong" and c.kind == "snippet" and kb is not None:
                    rows.append(f"    {c.strength:.2f} snippet {c.ref}: {_shows(kb, c.ref)}")
                elif c.grade == "strong":
                    rows.append(f"    {c.strength:.2f} {c.kind} {c.ref}")
        weak = [
            f"{tq.topic} {tq.strength:.2f}"
            for tq in (m.topics if m else [])
            if tq.grade != "strong"
        ]
        if weak:
            rows.append("  weak links: " + ", ".join(weak))
        for c in m.signals if m is not None else []:
            if c.grade == "strong":
                rows.append(f'  signal {c.strength:.2f} {c.ref}: "{c.text}"')
        if rid in algos:
            a = algos[rid]
            rows.append(f"  {a.id}: {a.data.get('algorithm')} "
                        f"{a.data.get('variant') or ''}".rstrip() + f" [{a.id}]")  # fmt: skip
        if m is not None:
            entries.update(m.entries())
        out += [f"{rid} {name}:", *(rows or ["  no strong match, no known algorithm"])]
    if not users:
        out.append("no routine is seen to read or write these objects")
    fmt = _formats(kb, strong_topics, entries)
    out += fmt or ["known formats: none from a strong topic"]
    out += [routine_packet.TECH_END, "## kb entries", _entries_line(kb, entries)]
    return out


def _formats(kb: Any, topics: list[str], entries: dict[str, str]) -> list[str]:
    """The byte formats the strong topics document (their `variants` that speak of bytes,
    patterns, streams or commands), each topic once."""
    out: list[str] = []
    for t in topics:
        try:
            rec = kb.topic(t)[0] if kb is not None else None
        except Exception:  # noqa: BLE001
            rec = None
        vs = [str(v) for v in (rec or {}).get("variants") or []
              if FORMAT_WORDS & set(re.findall(r"[a-z]+", str(v).lower()))]  # fmt: skip
        if not vs:
            continue
        entries[f"kb:topic:{t}"] = "format"  # (a strong topic that documents byte formats)
        if not out:
            out.append("known formats (from the strong topics; rc64 kb topic <id> for the rest):")
        out.append(f"  kb:topic:{t}:")
        out += [f"    - {v}" for v in vs]
    return out


def _entries_line(kb: Any, entries: dict[str, str]) -> str:
    """The entries the layer rests on, with grade and a hash of each entry's text (the key)."""
    if not entries:
        return "kb entries this rests on: none"
    parts = []
    for e, grade in sorted(entries.items()):
        kind, _, ref = e[3:].partition(":")
        try:
            obj = (kb.topic(ref)[0] if kind == "topic" else kb.snippet(ref) if kind == "snippet"
                   else ref) if kb is not None else None  # fmt: skip
        except Exception:  # noqa: BLE001
            obj = "missing"
        parts.append(f"{e} {grade} #{_sha(obj)}")
    return "kb entries this rests on: " + ", ".join(parts)

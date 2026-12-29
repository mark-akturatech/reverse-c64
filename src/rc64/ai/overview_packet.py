"""The whole-program packet for the overview pass.

One deterministic text built from facts only: the program digest's sections with the fact ids
each row rests on, every decoded string (identical texts grouped, readable ones first), the
profile pictures with the SHA-256 of each image and a short list to view, one line per routine
and the open questions by kind. It never prints the workspace's name, the input's file name or
an absolute path: identification must rest on the program's own text and screens.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Iterable
from typing import Any

from rc64 import earlier
from rc64.analyze.util import parse_hex as h
from rc64.facts import Facts
from rc64.store.workspace import Workspace

TASK = "overview"
PROMPT_VERSION = "overview/1"
SUBJECT = "program"
DIGEST_ORDER = ("input", "control", "irq", "video", "input_devices", "system_calls", "memory")
ESCAPE = re.compile(r"\{\$[0-9A-Fa-f]{2}\}")
VOWELS = set("AEIOUY")


def plain(text: str) -> str:
    """The string's text with `{$XX}` escapes dropped."""
    return ESCAPE.sub(" ", text)


def alternate(text: str) -> str | None:
    """The string with its `{$XX}` escapes read as ASCII letters, when at least four of them are
    letters (a table that mixes PETSCII letter codes into screen codes, such as credits)."""
    codes = [int(m.group(0)[2:4], 16) for m in ESCAPE.finditer(text)]
    if sum(1 for c in codes if 0x41 <= c <= 0x5A) < 4:
        return None
    alt = ESCAPE.sub(
        lambda m: chr(int(m.group(0)[2:4], 16)) if 0x20 <= int(m.group(0)[2:4], 16) <= 0x5A
        else ".", text
    )  # fmt: skip
    return alt.replace("@", " ")  # screen code 0 is a space


def readable(text: str) -> bool:
    """A string a person would read: mostly letters and spaces, with at least one word of three
    or more letters that has a vowel and is not one letter repeated."""
    raw = text.strip()
    if not raw:
        return False
    letters = sum(1 for c in plain(raw) if c.isalpha() or c == " ")
    if letters < 4 or letters / len(raw) < 0.6:
        return False
    for w in re.findall(r"[A-Za-z]{3,15}", plain(raw)):
        up = w.upper()
        if up[0] * 3 in up:
            continue
        if VOWELS & set(up) and len(set(up)) * 2 >= len(up):
            return True
    return False


def strings(facts: Facts) -> list[dict[str, Any]]:
    """Every decoded string: `{text, ids, starts, encoding, readable}` grouped by text, in
    address order of their first copy."""
    by_text: dict[str, dict[str, Any]] = {}
    for tv in facts.of("text_value"):
        for s in tv.data.get("strings", []):
            text = s.get("text") or ""
            if not text.strip():
                continue
            alt = alternate(text)
            g = by_text.setdefault(
                text,
                {"text": text, "alt": alt, "ids": [], "starts": [], "encoding": s.get("encoding"),
                 "readable": readable(text) or (alt is not None and readable(alt)),
                 "rendered": s.get("rendered")},
            )  # fmt: skip
            if tv.id not in g["ids"]:
                g["ids"].append(tv.id)
            g["starts"].append(s["start"])
    return sorted(by_text.values(), key=lambda g: min(h(a) for a in g["starts"]))


def readable_count(facts: Facts) -> int:
    return sum(1 for g in strings(facts) if g["readable"])


def _sha(path: Any) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def pictures(ws: Workspace, facts: Facts) -> list[dict[str, Any]]:
    """Distinct profile pictures (a picture equal to an earlier one is dropped), each with its
    fact id, script, frame, mode, workspace-relative file, SHA-256 and `view` (per script the
    first, middle and last distinct picture: the distinct screens of each run, by relevance,
    not by count)."""
    rows = sorted(
        facts.of("run_picture"), key=lambda r: (str(r.data["script"]), int(r.data["frame"]))
    )
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for r in rows:
        d = r.data
        sha = _sha(ws.root / d["file"])
        if sha is None or sha in seen:
            continue
        seen.add(sha)
        out.append(
            {"id": r.id, "script": d["script"], "frame": d["frame"], "mode": d.get("mode"),
             "file": d["file"], "sha256": sha, "routines": d.get("routines", []), "view": False}
        )  # fmt: skip
    by_script: dict[str, list[dict[str, Any]]] = {}
    for p in out:
        by_script.setdefault(p["script"], []).append(p)
    picks: list[dict[str, Any]] = []
    for ps in by_script.values():
        for i in sorted({0, len(ps) // 2, len(ps) - 1}):
            if ps[i] not in picks:
                picks.append(ps[i])
    # spread the view list over the scripts: first pictures first, then the rest
    order = sorted(picks, key=lambda p: (ps_index(by_script, p), p["script"]))
    for p in order:
        p["view"] = True
    return out


def ps_index(by_script: dict[str, list[dict[str, Any]]], p: dict[str, Any]) -> int:
    return by_script[p["script"]].index(p)


def _supports(row: dict[str, Any]) -> str:
    ids = [str(x) for x in row.get("supports") or []]
    return f"  [{', '.join(ids)}]" if ids else ""


def _digest(facts: Facts) -> list[str]:
    from rc64 import show_program  # noqa: PLC0415

    recs = {r.data["section"]: r for r in facts.of("program_digest")}
    out: list[str] = []
    for name in DIGEST_ORDER:
        rec = recs.get(name)
        if rec is None:
            continue
        rows = rec.data["rows"]
        shown = rows
        out.append(f"## {name} [{rec.authority}] (cite {rec.id} or the ids in brackets)")
        if not rows:
            out.append("  none")
        for r in shown:
            tag = "" if r.get("authority") == rec.authority else f" [{r.get('authority')}]"
            out.append("  " + show_program.FORMAT[name](r) + tag + _supports(r))
        if len(shown) < len(rows):
            out.append(f"  +{len(rows) - len(shown)} smaller rows")
    return [*out, *earlier.program_lines(facts)]


def _text_lines(groups: list[dict[str, Any]]) -> list[str]:
    good = [g for g in groups if g["readable"]]
    other = [g for g in groups if not g["readable"]]
    out = [f"## strings: {len(good)} readable, {len(other)} other (cite the text_value ids)"]
    for g in good + other:
        text = g["text"]
        mark = "" if g["readable"] else " (other)"
        out.append(f'  "{text}" {g["encoding"]}{mark}  [{", ".join(g["ids"])}]')
        if g["alt"]:
            out.append(f'    escapes read as ASCII: "{g["alt"]}"')
    return out


def _picture_lines(pics: list[dict[str, Any]], labels: dict[int, str]) -> list[str]:
    out = [
        f"## pictures: {len(pics)} distinct screens from the profile (rc64's timed machine); "
        "view the ones marked VIEW with the Read tool (paths are relative to the workspace)"
    ]
    for p in pics:
        ran = ", ".join(_name(labels, r) for r in p["routines"])
        out.append(
            f"  {'VIEW ' if p['view'] else ''}{p['id']} {p['mode']} {p['file']} "
            f"sha256 {p['sha256'][:16]}  ran since the last: {ran}"
        )
    if not pics:
        out.append("  none (no profile)")
    return out


def _name(labels: dict[int, str], rid: str) -> str:
    a = h(rid.split("$")[-1]) if "$" in rid else None
    return labels.get(a, rid) if a is not None else rid


def routine_rows(facts: Facts) -> list[dict[str, Any]]:
    """Per routine: id, label, instructions, calls, side, frames seen, strings read."""
    nins = {b.data["start"]: len(b.data.get("ins", [])) for b in facts.of("block")}
    owner: dict[int, str] = {}
    blocks = {b.data["start"]: b.data for b in facts.of("block")}
    for r in facts.of("routine"):
        for b in r.data["blocks"]:
            for a in blocks.get(b, {}).get("ins", []):
                owner.setdefault(h(a), r.id)
    text_at: list[tuple[int, int, str]] = []
    for tv in facts.of("text_value"):
        for s in tv.data.get("strings", []):
            t = s.get("text") or ""
            alt = alternate(t)
            if readable(t) or (alt is not None and readable(alt)):
                text_at.append((h(s["start"]), h(s["end"]), s["start"]))
    reads: dict[str, set[str]] = {}
    for x in facts.of("xref") if text_at else []:
        xd = x.data
        rid = owner.get(h(xd["site"]))
        if rid is None or xd.get("mode") in ("imm", "rel") or not xd.get("bounded"):
            continue
        for lo, hi in xd.get("ranges", []):
            a, b = h(lo), h(hi)
            for s, e, start in text_at:
                if a < e and s < b:
                    reads.setdefault(rid, set()).add(start)
    ctx = {c.data["routine"]: c.data for c in facts.of("routine_context")}
    run = {r.data["routine"]: r.data for r in facts.of("run_profile")}
    labels = facts.labels()
    out = []
    for r in sorted(facts.of("routine"), key=lambda r: h(r.data["entry"])):
        d = r.data
        scripts = run.get(r.id, {}).get("scripts", {})
        frames = max((s.get("frames_active", 0) for s in scripts.values()), default=None)
        out.append(
            {"id": r.id, "label": labels.get(h(d["entry"])), "kind": d.get("kind"),
             "ins": sum(nins.get(b, 0) for b in d["blocks"]),
             "calls": sorted(set(d.get("calls", [])) | set(d.get("tail_calls", []))),
             "side": ctx.get(r.id, {}).get("side"), "frames": frames,
             "texts": sorted(reads.get(r.id, ()), key=h)}
        )  # fmt: skip
    return out


def _routine_lines(rows: list[dict[str, Any]], labels: dict[int, str]) -> list[str]:
    out = [
        f"## routines: {len(rows)} (id label kind, instructions, side, frames seen in the "
        "profile, calls, readable strings read)"
    ]
    for r in rows:
        calls = ",".join(_name(labels, c if c.startswith("r:") else f"r:{c}") for c in r["calls"])
        parts = [f"{r['id']} {r['label'] or '-'} {r['kind']}", f"ins {r['ins']}"]
        if r["side"]:
            parts.append(f"side {r['side']}")
        if r["frames"] is not None:
            parts.append(f"frames {r['frames']}")
        if calls:
            parts.append(f"calls {calls}")
        if r["texts"]:
            parts.append(f"reads text {','.join(r['texts'])}")
        out.append("  " + "  ".join(parts))
    return out


def _unknown_lines(unknowns: Iterable[dict[str, Any]]) -> list[str]:
    items = list(unknowns)
    by = Counter(str(u.get("kind")) for u in items)
    out = [f"## open questions: {len(items)} (cite their ids)"]
    for kind, n in sorted(by.items(), key=lambda kv: (-kv[1], kv[0])):
        ex = [u for u in items if str(u.get("kind")) == kind]
        out.append(f"  {kind} {n}: {ex[0].get('why', '')}" if ex else f"  {kind} {n}")
        for u in ex:
            out.append(f"    {u.get('id')} at {u.get('where')}")
    return out


def build(ws: Workspace, facts: Facts | None = None) -> str:
    """The packet text (deterministic for the same facts and picture files)."""
    facts = facts if facts is not None else Facts.load(ws)
    labels = facts.labels()
    lines = [
        f"# rc64 whole-program packet ({PROMPT_VERSION})",
        "Every fact id in brackets can be cited; cite only ids printed here or shown by rc64.",
        "",
    ]
    lines += _digest(facts) + [""]
    lines += _text_lines(strings(facts)) + [""]
    lines += _picture_lines(pictures(ws, facts), labels) + [""]
    lines += _routine_lines(routine_rows(facts), labels) + [""]
    lines += kb_lines(ws, facts) + [""]
    lines += _unknown_lines(ws.read_unknowns())
    text = "\n".join(lines) + "\n"
    return _scrub(text, ws)


def kb_lines(ws: Workspace, facts: Facts) -> list[str]:
    """The program's KB layer per subsystem: the text between the
    technique markers the key leaves out, then the entries it rests on (in the key), so the
    overview moves only when a strong match or an entry's text changes, not when the grouping
    does (the architect's modules, once written, else the overview's own subsystems)."""
    from rc64.ai import program_kb, routine_packet  # noqa: PLC0415

    got = program_kb.lines(facts, ws.semantics(), by="modules")
    return [f"{routine_packet.TECH_START}; the program's KB layer per subsystem: " + got[0][3:],
            *got[1:-1], routine_packet.TECH_END, "## kb entries", got[-1]]  # fmt: skip


def keyed(text: str) -> str:
    """The packet as the answer key sees it: without the KB layer's text (its entries stay)."""
    from rc64.ai import routine_packet  # noqa: PLC0415

    return routine_packet._cut(text, routine_packet.TECH_START, routine_packet.TECH_END)


def _scrub(text: str, ws: Workspace) -> str:
    """Drop anything that names the workspace or the input file."""
    root = str(ws.root.resolve())
    text = text.replace(root + "/", "").replace(root, ".")
    return text


def view_list(ws: Workspace, facts: Facts) -> list[str]:
    return [p["file"] for p in pictures(ws, facts) if p["view"]]

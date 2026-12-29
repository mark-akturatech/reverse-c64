"""Compact text (default), full text and JSON views of KB query results.

The compact view is sized for a model's context: the fields a reverse engineer needs first,
long strings cut, at most three gotchas and signals, and snippets as references with titles.
`full` shows every field; `snippets` inlines code. JSON carries the same selection.
"""

from __future__ import annotations

import json
from typing import Any

from rc64.kb.store import KB, Hit, Record

MAX_ITEMS = 3
MAX_STR = 200
MAX_REFS = 8  # snippet refs listed in the compact view; the rest via --snippets or --full
COMPACT_SKIP = {"key", "space", "group", "subgroup", "extent", "keywords", "authority", "basis"}


def _cut(s: object, n: int = MAX_STR) -> str:
    text = " ".join(str(s).split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def _h(n: int) -> str:
    return f"${n:04X}"


def _related(rec: Record) -> list[str]:
    out = []
    for r in rec.get("related") or []:
        if isinstance(r, dict):
            out.append(f"{r.get('addr')}" + (f" ({_cut(r['why'], 28)})" if r.get("why") else ""))
        else:
            out.append(str(r))
    return out


def _note(x: object) -> str:
    """A gotcha or timing note: plain text, or the text of a tagged note `{text, when}`."""
    if isinstance(x, dict) and "text" in x:
        return str(x["text"])
    return str(x)


def _bit_line(fields: list[dict[str, Any]]) -> str:
    """One line for a register's write or read bit table: `7-6 -, 5 RES, 4 MCM, ...`."""
    parts = []
    for f in sorted(fields, key=lambda f: -int(str(f.get("bits", "0")).split("-")[-1])):
        what = f.get("source") or f.get("name") or f.get("kind")
        if f.get("ddr"):
            what = f"{what} ({f['ddr']})"
        if f.get("strobe"):
            what = f"{what} strobe"
        parts.append(f"{f.get('bits')} {what}")
    return ", ".join(parts)


def _snip_refs(kb: KB, refs: list[str]) -> list[dict[str, str]]:
    return [{"ref": r, "title": kb.snippet_title(r)} for r in refs]


def _inline(kb: KB, refs: list[str], n: int | None) -> list[Record]:
    out = []
    for r in refs[: n if n else None]:
        try:
            out.append(kb.snippet(r))
        except Exception:  # noqa: BLE001  (a dangling ref is shown as missing, not fatal)
            out.append({"ref": r, "missing": True})
    return out


def address_view(kb: KB, hit: Hit, full: bool = False, snippets: int | None = -1) -> dict[str, Any]:
    """The selection shown for one address hit. snippets: -1 refs only, 0 all code, N first N."""
    rec = hit.record
    view: dict[str, Any] = {
        "space": hit.space,
        "key": rec["key"],
        "range": f"{_h(hit.lo)}-{_h(hit.hi)}" if hit.hi > hit.lo else _h(hit.lo),
        "name": rec.get("name"),
        "symbol": rec.get("symbol"),
    }
    if hit.alias_from:
        view["alias_from"] = hit.alias_from
    if hit.offset:
        view["offset"] = f"+${hit.offset:02X}"
    if hit.role:
        view["role"] = hit.role
    if full:
        view |= {
            k: v
            for k, v in rec.items()
            if k not in view and k != "snippets" and v not in (None, "", [], {})
        }
    else:
        view["summary"] = _cut(rec.get("summary", ""), 400)
        if rec.get("card"):
            view["card"] = rec["card"]
        if rec.get("write_mode"):
            view["write_mode"] = rec["write_mode"]
        for f in ("bits_write", "bits_read"):
            if rec.get(f):
                view[f] = _bit_line(rec[f])
        if isinstance(rec.get("access"), dict):
            view["access"] = {k: _cut(v, 160) for k, v in rec["access"].items()}
        for f in ("gotchas", "re_signals"):
            items = rec.get(f) or []
            if items:
                view[f] = [_cut(_note(x)) for x in items[:MAX_ITEMS]]
                if len(items) > MAX_ITEMS:
                    view[f + "_more"] = len(items) - MAX_ITEMS
        rel = _related(rec)
        if rel:
            view["related"] = rel[:6]
        if rec.get("topics"):
            view["topics"] = rec["topics"]
    if hit.parents:
        view["part_of"] = [f"{k} {n}".strip() for k, n in hit.parents]
    if hit.other_layers:
        view["also_in"] = hit.other_layers
    refs = [str(r) for r in rec.get("snippets") or []]
    if refs:
        if snippets is not None and snippets >= 0:
            view["snippets"] = _inline(kb, refs, snippets or None)
        else:
            shown = refs if full else refs[:MAX_REFS]
            view["snippets"] = _snip_refs(kb, shown)
            if len(refs) > len(shown):
                view["snippets_more"] = len(refs) - len(shown)
    return view


def topic_view(
    kb: KB, rec: Record, alias_from: str | None, full: bool = False, snippets: int | None = -1
) -> dict[str, Any]:
    view: dict[str, Any] = {"id": rec.get("id"), "title": rec.get("title")}
    if alias_from:
        view["alias_from"] = alias_from
    if full:
        view |= {
            k: v
            for k, v in rec.items()
            if k not in view and k != "snippets" and v not in (None, "", [], {})
        }
    else:
        view["summary"] = _cut(rec.get("summary", ""), 500)
        for f, n in (("steps", 8), ("gotchas", MAX_ITEMS), ("re_signals", MAX_ITEMS)):
            items = rec.get(f) or []
            if items:
                view[f] = [_cut(_note(x)) for x in items[:n]]
                if len(items) > n:
                    view[f + "_more"] = len(items) - n
        if rec.get("related_topics"):
            view["related_topics"] = rec["related_topics"]
        if rec.get("addresses"):
            view["addresses"] = [str(a) for a in rec["addresses"][:16]]
    tid = str(rec.get("id"))
    refs = [
        str(s["ref"]) if "ref" in s else f"{tid}/{s['id']}"
        for s in rec.get("snippets") or []
        if "ref" in s or s.get("id")
    ]
    if refs:
        if snippets is not None and snippets >= 0:
            view["snippets"] = _inline(kb, refs, snippets or None)
        else:
            view["snippets"] = _snip_refs(kb, refs)
    return view


# ---- text --------------------------------------------------------------------------------


def _text_value(v: object, indent: str) -> list[str]:
    if isinstance(v, list):
        out = []
        for x in v:
            if isinstance(x, dict):
                out.append(indent + "- " + ", ".join(f"{k}: {_cut(y, 200)}" for k, y in x.items()))
            else:
                out.append(indent + "- " + str(x))
        return out
    if isinstance(v, dict):
        return [indent + f"{k}: {_cut(y, 400)}" for k, y in v.items()]
    return [indent + str(v)]


def _snippet_text(s: Record) -> list[str]:
    if s.get("missing"):
        return [f"  [{s['ref']}] (missing)"]
    out = [f"  [{s.get('ref')}] {s.get('title', '')}"]
    if s.get("ocr_fixed"):
        out.append("    source: a printed book, OCR-fixed against the page images")
    if s.get("shows"):
        out.append(f"    shows: {_cut(s['shows'], 300)}")
    if s.get("notes"):
        out.append(f"    notes: {_cut(s['notes'], 400)}")
    for f in ("addresses", "drive"):
        if s.get(f):
            out.append(f"    {f}: {' '.join(map(str, s[f]))}")
    out.append("    ```")
    out += ["    " + line for line in str(s.get("code", "")).splitlines()]
    out.append("    ```")
    return out


def _snippets_text(items: list[dict[str, Any]]) -> list[str]:
    if items and "code" not in items[0] and not items[0].get("missing"):
        width = max(len(i["ref"]) for i in items)
        return ["snippets:"] + [
            f"  {i['ref']:{width}}  {_cut(i.get('title', ''), 60)}" for i in items
        ]
    out = [f"snippets ({len(items)}):"]
    for i in items:
        out += _snippet_text(i)
    return out


def address_text(view: dict[str, Any]) -> str:
    head = f"{view['space']} {view['range']}"
    if view.get("symbol"):
        head += f" {view['symbol']}"
    if view.get("name"):
        head += f" - {view['name']}"
    lines = [head]
    notes = []
    if view.get("alias_from"):
        notes.append(f"alias {view['alias_from']} -> {view['key']}")
    if view.get("offset"):
        notes.append(f"query is {view['offset']} into {view['key']}")
    if view.get("role"):
        notes.append(f"role: {view['role']}")
    if notes:
        lines.append("  (" + "; ".join(notes) + ")")
    shown = {"space", "range", "symbol", "name", "alias_from", "offset", "role", "key", "snippets"}
    for k, v in view.items():
        if k in shown or k.endswith("_more") or k in COMPACT_SKIP:
            continue
        more = view.get(k + "_more")
        label = f"{k} (+{more} more)" if more else k
        if isinstance(v, str):
            lines.append(f"{label}: {v}")
        elif (
            isinstance(v, list)
            and all(isinstance(x, str) for x in v)
            and k in ("related", "topics", "also_in", "part_of", "related_topics", "addresses")
        ):
            lines.append(f"{label}: {', '.join(v)}")
        else:
            lines.append(f"{label}:")
            lines += _text_value(v, "  ")
    if view.get("snippets"):
        lines += _snippets_text(view["snippets"])
        if view.get("snippets_more"):
            lines.append(f"  (+{view['snippets_more']} more: --snippets or --full)")
    return "\n".join(lines)


def topic_text(view: dict[str, Any]) -> str:
    lines = [f"topic {view['id']} - {view.get('title', '')}"]
    if view.get("alias_from"):
        how = view["alias_from"]
        note = how if how.startswith("matched") else f"alias {how} -> {view['id']}"
        lines.append(f"  ({note})")
    for k, v in view.items():
        if k in ("id", "title", "alias_from", "snippets") or k.endswith("_more"):
            continue
        more = view.get(k + "_more")
        label = f"{k} (+{more} more)" if more else k
        if isinstance(v, str):
            lines.append(f"{label}: {v}")
        elif (
            isinstance(v, list)
            and all(isinstance(x, str) for x in v)
            and k in ("related_topics", "addresses", "keywords")
        ):
            lines.append(f"{label}: {', '.join(v)}")
        else:
            lines.append(f"{label}:")
            lines += _text_value(v, "  ")
    if view.get("snippets"):
        lines += _snippets_text(view["snippets"])
    return "\n".join(lines)


def snippet_text(s: Record) -> str:
    return "\n".join(_snippet_text(s)).replace("\n    ", "\n").lstrip()


def to_json(x: object) -> str:
    return json.dumps(x, indent=1, ensure_ascii=False)

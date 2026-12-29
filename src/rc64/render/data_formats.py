"""`DATA_FORMATS.md`: every data object's layout row by row, and the stream grammars.

Layouts come from the splitters (`layout` records) or from `semantics.json` (a `layout` on an
object, written by a model or a person). A layout whose rows do not sum to the object's extent
is listed under "Still open" with the difference and is not shown as a description. Objects
with only fill rows (no splitter described them) are listed there too, as are previews drawn
with a colour or charset the program did not give.
"""

from __future__ import annotations

from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.render import reader, splits
from rc64.render.memory_map import EVIDENCE
from rc64.semantics.shown import shown


def _rows_sum(rows: list[dict[str, Any]]) -> int:
    return sum(int(r["bytes"]) * int(r.get("repeat", 1)) for r in rows)


def layouts(
    facts: Facts, names: dict[int, str] | None = None
) -> tuple[list[dict[str, Any]], list[str]]:
    """(described objects, "Still open" lines). A semantics layout replaces the tool's when it
    sums to the extent; when it does not, the tool's stays and the mismatch is listed. `names`:
    the names the source gives (`render/reader.py`); an object without one is described."""
    read = splits.read(facts)
    tool = read.layouts
    labels = names if names is not None else facts.labels()
    out: list[dict[str, Any]] = []
    still: list[str] = []
    objects = sorted(facts.of("object"), key=lambda o: parse_hex(o.data["start"]))
    for o in objects:
        if o.data["class"] != "data":
            continue
        s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"])
        name = labels.get(s) or (reader.describe(o) if names is not None else o.id)
        said = f"`{name}`" if s in labels or names is None else name
        where = f"{said} {hx(s)}-{hx(e - 1)} ({e - s} bytes, {o.data.get('kind') or 'bytes'})"
        rec = tool.get(o.id)
        rows: list[dict[str, Any]] | None = list(rec.rows) if rec is not None else None
        authority = rec.authority if rec is not None else "inferred"
        source = rec.source if rec is not None else "none"
        sem = facts.semantics.get(o.id)
        mine = sem.get("layout") if isinstance(sem, dict) else None
        if isinstance(mine, list) and mine:
            # (a layout a model or a person wrote: rows of bytes, repeat, label, kind, comment)
            theirs = [
                {**r, "format": r.get("kind", "hex"), "sub_label": r.get("label", "")} for r in mine
            ]
            total = _rows_sum(theirs)
            if total == e - s:
                rows, authority, source = theirs, "inferred", "semantics.json"
            else:
                still.append(
                    f"{where}: the layout in semantics.json sums to {total} bytes, "
                    f"{total - (e - s):+d} against the object; not used"
                )
        if rows is None or source == "none":
            still.append(f"{where}: no layout (bytes only)")
            continue
        out.append(
            {"object": o.id, "name": said, "start": s, "end": e, "kind": o.data.get("kind"),
             "rows": rows, "authority": authority, "source": source}
        )  # fmt: skip
    still += [f"{line}; not used" for line in read.problems]
    for _oid, p in sorted(read.previews.items(), key=lambda kv: parse_hex(kv[1]["offset"])):
        cols = [k for k, v in (p.get("colours") or {}).items() if v.get("assumed")]
        other = list(p.get("assumed") or [])
        if cols or other:
            s = parse_hex(p["offset"])
            what = ", ".join([*(f"{c} colour" for c in sorted(cols)), *other])
            still.append(
                (f"`{labels[s]}` " if s in labels else "")
                + f"{hx(s)}: the preview is drawn with a default "
                f"for {what} (not from the program)"
            )
    return out, still


def streams(facts: Facts) -> list[str]:
    tables = {r.id: r for r in facts.of("command_table")}
    by: dict[str, list[Any]] = {}
    for s in facts.of("stream_object"):
        by.setdefault(str(s.data.get("table", "")), []).append(s)
    out: list[str] = []
    for tid in sorted(by):
        t = tables.get(tid)
        site = t.data["site"] if t is not None else tid
        out += [
            "",
            f"### Interpreter at {site} ({EVIDENCE[t.authority] if t else 'Conclusion'})",
            "",
        ]
        if t is not None:
            out += ["| command byte | arguments | handler | then |", "|---|---:|---|---|"]
            for c in t.data.get("commands", []):
                v = c.get("value")
                byte = f"${int(v):02X}" if isinstance(v, int) else "any other"
                out.append(
                    f"| {byte} | {c.get('args', 0)} | {c.get('handler', '')} | "
                    f"{', '.join(c.get('continues', []))} |"
                )
            out.append("")
        out += ["| stream | end | bytes | evidence |", "|---|---|---:|---|"]
        for s in sorted(by[tid], key=lambda r: parse_hex(r.data["start"])):
            a, b = parse_hex(s.data["start"]), parse_hex(s.data["end"])
            out.append(f"| {hx(a)} | {hx(b - 1)} | {b - a} | {EVIDENCE[s.authority]} |")
    formats = shown(facts).get("_formats")  # (meanings with today's names)
    if isinstance(formats, dict):
        for name in sorted(formats):
            f = formats[name]
            if isinstance(f, dict):  # (structured, from the data pass)
                out += ["", f"### Format `{name}` of `{f.get('object')}` ({f.get('by')}, "
                        f"{f.get('status', 'draft')})", "", "| value | mask | args | meaning |",
                        "|---|---|---:|---|"]  # fmt: skip
                for v in f.get("values") or []:
                    meaning = str(v.get("meaning", "")).replace("|", "\\|")
                    out.append(
                        f"| {v.get('value')} | {v.get('mask', '$FF')} | "
                        f"{v.get('args', '')} | {meaning} |"
                    )
                continue
            out += ["", f"### Format `{name}` (semantics.json, Conclusion)", ""]
            out.append(f"```\n{f}\n```")
    return out


def markdown(title: str, facts: Facts, names: dict[int, str] | None = None) -> str:
    described, still = layouts(facts, names)
    out = [
        f"# Data formats: {title}",
        "",
        "Generated by `rc64 docs`. One section per data object that has a layout; every "
        "section's rows sum to the object's size.",
        "",
        f"{len(described)} objects described, {len(still)} items still open.",
    ]
    for d in described:
        out += [
            "",
            f"## {d['name']} {hx(d['start'])}-{hx(d['end'] - 1)}",
            "",
            f"{d['end'] - d['start']} bytes, kind {d['kind'] or 'bytes'}, layout from "
            f"`{d['source']}` ({EVIDENCE[d['authority']]}).",
            "",
            "| offset | bytes | repeat | format | sub-label | comment |",
            "|---:|---:|---:|---|---|---|",
        ]
        at = 0
        for r in d["rows"]:
            n, rep = int(r["bytes"]), int(r.get("repeat", 1))
            fmt = str(r["format"]) + (f" ({r['encoding']})" if r.get("encoding") else "")
            fmt += f" ({r['mode']})" if r.get("mode") else ""
            out.append(
                f"| +{at} | {n} | {rep} | {fmt} | {r.get('sub_label', '')} | "
                f"{r.get('comment', '')} |"
            )
            at += n * rep
        out += ["", f"Check: rows sum to {at} bytes, the object is {d['end'] - d['start']}."]
    st = streams(facts)
    if st:
        out += ["", "## Streams", *st]
    out += ["", "## Still open", ""]
    out += [f"- {ln}" for ln in still] or ["Nothing."]
    return "\n".join(out) + "\n"

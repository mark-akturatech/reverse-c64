"""`tables` in a rewrite answer: the free checks on bytes an answer says
are one table, though the facts hold them as several objects. The view that joins them is
`semantics/tables.py`; the byte gate assembles it before anything is written, and `lost` proves
that every instruction and address word that named a piece names the table. No model calls."""

from __future__ import annotations

import re
from typing import Any

from rc64.ai import data_check
from rc64.ai.overview import Finding
from rc64.ai.rewrite_select import Scene
from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.render import output
from rc64.semantics import naming, rewritten, tables
from rc64.style import names, tool_names, wording

HEX = re.compile(r"^\$[0-9A-F]{4}$")


def pieces(s: Scene, t: dict[str, Any]) -> list[Any]:
    """The objects a table takes bytes of, by address."""
    a, b = tables.span(t)
    got = [o for o in s.facts.of("object")
           if parse_hex(o.data["start"]) < b and parse_hex(o.data["end"]) > a]  # fmt: skip
    return sorted(got, key=lambda o: parse_hex(o.data["start"]))


def covers(tabs: list[dict[str, Any]], subject: str) -> bool:
    """The subject is a name for a place in one of the tables."""
    a = parse_hex(subject[2:7])
    return subject[0] in "duvcl" and any(x <= a < y for x, y in map(tables.span, tabs))


def of_others(sem: dict[str, Any], ctx: str, layer: str = "rewrite") -> list[dict[str, Any]]:
    """The tables the other contexts' answers have made."""
    done = ((sem.get("_program") or {}).get(layer) or {}).get("contexts") or {}
    return [t for c, r in done.items() if c != ctx for t in r.get("tables") or []]


def shape(answer: dict[str, Any]) -> list[Finding]:
    out = []
    for i, t in enumerate(answer["tables"]):
        if not (HEX.match(t["start"]) and HEX.match(t["end"])
                and parse_hex(t["start"]) < parse_hex(t["end"])):  # fmt: skip
            out.append(Finding("table_span", f"tables[{i}]", "start and end as $XXXX, end the "
                               "first byte after the table"))  # fmt: skip
    return out


def check(s: Scene, ctx: str, answer: dict[str, Any], sem: dict[str, Any]) -> list[Finding]:
    """`sem`: the semantics as they stand (the other contexts' tables)."""
    out: list[Finding] = []
    seen: list[tuple[int, int]] = [tables.span(t) for t in of_others(sem, ctx, s.layer)]
    held = {str(r.data["name"]).lower(): parse_hex(r.data["addr"]) for r in s.facts.of("label")}
    new: set[str] = set()
    for i, t in enumerate(answer["tables"]):
        p = f"tables[{i}]"
        a, b = tables.span(t)
        bad = [(x, y) for x, y in seen if x < b and y > a]
        if bad:
            out.append(Finding("table_overlap", p, f"another table holds {hx(bad[0][0])}"))
        seen.append((a, b))
        objs = pieces(s, t)
        at = a
        for o in objs:
            if parse_hex(o.data["start"]) > at:
                break
            at = parse_hex(o.data["end"])
        if at < b:
            out.append(Finding("table_gap", p, f"nothing is loaded at {hx(at)}: a table lies in "
                               "one piece"))  # fmt: skip
        ran = [x for x in s.facts.ins() if a <= x < b]
        if ran or any(o.data["class"] == "code" for o in objs):
            out.append(Finding("table_code", p, f"{hx(ran[0]) if ran else 'part of it'} is code"))
        for o in objs:
            home = s.home.get(o.id)
            if home not in (None, ctx) and (s.facts.semantics.get(o.id) or {}).get("label"):
                out.append(Finding("outside", p, f"{o.id} is in `{home}`"))
        for k, rec in s.records.items():
            if k[:2] in ("v:", "d:") and a <= parse_hex(k[2:7]) < b and rec.get("web"):
                out.append(Finding("table_uses", p, f"{k} has a second name for a use"))
        if t["width"] is not None and not 0 < t["width"] <= b - a:
            out.append(Finding("table_width", p, f"a row of {t['width']} bytes in {b - a}"))
        if t["kind"] not in data_check.KINDS:
            out.append(Finding("kind_bad", p, f"one of {', '.join(data_check.KINDS)}"))
        low = t["label"].lower()
        if not naming.IDENT.match(t["label"]) or low in new or not a <= held.get(low, a) < b:
            out.append(Finding("duplicate_name", p, f"{t['label']!r} is taken or no identifier"))
        new.add(low)
        if hexed := tool_names.in_name(s.facts, t["label"], a):
            out.append(Finding("tool_name", p, f"{t['label']!r}: {hexed} is an address"))
        out += [Finding(r, p, d) for r, d in names.findings(t["label"], "variable")]
        for w in wording.second_spellings(t["label"]) + wording.tool_words(
                f"{t['header']} {t['purpose']}"):  # fmt: skip
            out.append(Finding("wording", p, f"{w!r}: not a word of this source"))
    for part in ("edits", "moves", "uses"):
        for i, e in enumerate(answer[part]):
            k = e["cell"] if part == "uses" else e["subject"]
            if covers(answer["tables"], k):
                out.append(Finding("in_table", f"{part}[{i}]", f"{k} is a place in a table of this "
                                   "answer: say it in the table's header"))  # fmt: skip
    return out


def _lines(out: output.Output) -> dict[tuple[int, int], str]:
    """The statements by their bytes, without file names: a picture's file is called after its
    label, which is no use of it."""
    return {
        (r.span[0], r.span[1]): output.QUOTED.sub("", r.orig.split("//")[0])
        for rows in out.rows.values()
        for r in rows
        if r.span is not None and r.orig
    }


def lost(facts: Facts, title: str) -> list[str]:
    """Statements that named a piece and name nothing in the joined view (the byte gate proves
    that what they do name is at the same address)."""
    from rc64.render.source import Renderer  # noqa: PLC0415

    plain = rewritten.relabel(tables.apart(facts), tables.apart(facts).semantics)
    spans = [tables.span(t) for t in tables.of(facts.semantics)]
    was = {str(r.data["name"]): parse_hex(r.data["addr"]) for r in plain.of("label")
           if r.data.get("internal")}  # fmt: skip
    was = {n: a for n, a in was.items() if any(x <= a < y for x, y in spans)}
    if not was:
        return []
    now = _lines(Renderer(facts).render(title, flat=True))
    labels = {str(n) for n in facts.labels().values()}
    out = []
    for sp, text in _lines(Renderer(plain).render(title, flat=True)).items():
        said = output.WORD.findall(now.get(sp, ""))
        if any(w in was for w in output.WORD.findall(text)) and not labels & set(said):
            out.append(f"{hx(sp[0])}: `{text.strip()}` is `{now.get(sp, '').strip()}` now: "
                       "it names nothing")  # fmt: skip
    return out

"""Tables the final rewrite joined.

The static pass cuts bytes where their look changes, so one table may stand in the facts as
several objects, with a border in the middle of an entry. A rewrite answer says what the program
has (`tables`: the bytes, one label, one header, the bytes of a row), kept in
`_program.rewrite.contexts.<context>.tables`. `joined` is the view of the facts the output side
reads: one object per table, the pieces' labels and records gone, what a border object has left
beside the table cut to size, and the names the pieces had kept as `label+offset` for the code and
the prose that used them (`inside`). Facts on disk never change, and without the rewrite
(`rewritten.base`) nothing is joined.

A label only an address half needed (`address_byte`) gives way in the same view: where a named
place comes before it in the same bytes it is `name+offset` too (`_places`), and in a finished
program `name-offset` where only one behind it has a name.
"""

from __future__ import annotations

import dataclasses
import re
from itertools import pairwise
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.semantics import layers
from rc64.store.records import Record

MEMO = "joined_tables"
PLACES = "address_places"  # the labels `_places` took out: as `inside` has them
KEYED = ("d:", "u:", "v:", "c:", "l:")
WORD = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")
NO_DATA = (None, "code", "unknown")  # what an answer calls bytes that are no data
OF_OBJECT = ("layout", "preview", "table_formula", "table_near", "text_value")


def contexts(sem: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """What the final rewrite wrote per context, with what the layers over it say (`layers`): their
    own file header, and none of the tool names they have named since."""
    prog = sem.get("_program") or {}
    first, *more = layers.order(sem)
    done = dict((prog.get(first) or {}).get("contexts") or {})
    for name in more:
        for c, r in ((prog.get(name) or {}).get("contexts") or {}).items():
            was = done.get(c) or {}
            kept = [k for k in was.get("keep") or []
                    if not (sem.get(k["subject"]) or {}).get("label")]  # fmt: skip
            done[c] = {**was, "keep": [*kept, *(r.get("keep") or [])],
                       "file_header": r.get("file_header") or was.get("file_header")}  # fmt: skip
    return done


def of(sem: dict[str, Any]) -> list[dict[str, Any]]:
    """The tables of every context, by address; one of a module's context says its module. A table
    of a later layer stands for every earlier one it shares a byte with."""
    prog = sem.get("_program") or {}
    mods = {str(m.get("name")) for m in (prog.get("architecture") or {}).get("modules") or []}
    out: list[dict[str, Any]] = []
    for name in layers.order(sem):
        done = (prog.get(name) or {}).get("contexts") or {}
        new = [{"module": c if c in mods else None, **t} for c, r in done.items()
               for t in r.get("tables") or []]  # fmt: skip
        spans = [span(t) for t in new]
        out = [t for t in out
               if not any(a < span(t)[1] and span(t)[0] < b for a, b in spans)] + new  # fmt: skip
    return sorted(out, key=lambda t: parse_hex(t["start"]))


def span(t: dict[str, Any]) -> tuple[int, int]:
    return parse_hex(t["start"]), parse_hex(t["end"])


def key(t: dict[str, Any]) -> str:
    return f"d:{hx(span(t)[0])}"


def width(facts: Facts, oid: str) -> int | None:
    """The bytes of a row of the joined table `oid` (None: no such table, or no row given)."""
    got: int | None = (facts.memo.get(MEMO) or {}).get("width", {}).get(oid)
    return got


def is_joined(facts: Facts, oid: str) -> bool:
    return oid in (facts.memo.get(MEMO) or {}).get("width", {})


def inside(facts: Facts) -> dict[int, tuple[int, int]]:
    """Address that had a name of its own -> (the table's address, the offset in it)."""
    return {
        **inside_places(facts),
        **(facts.memo.get(MEMO) or {}).get("inside", {}),
    }


def names(facts: Facts) -> dict[str, str]:
    """The name a piece had -> how the source says that place now."""
    got: dict[str, str] = (facts.memo.get(MEMO) or {}).get("names", {})
    return got


def joined(facts: Facts) -> Facts:
    """The facts with every table of their semantics as one object."""
    tabs = of(facts.semantics)
    tabs = sorted([*tabs, *_pictures(facts, tabs)], key=lambda t: parse_hex(t["start"]))
    memo = facts.memo.get(MEMO)
    if memo is not None:
        if memo["keys"] <= facts.semantics.keys():
            return facts
        facts = memo["from"].with_semantics(facts.semantics)  # (joined, then given new semantics)
    return _places(_join(facts, tabs) if tabs else facts)


def _pictures(facts: Facts, tabs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Bytes nothing runs that happen to read as instructions, which an answer calls data (a
    picture of a few rows): one table for each place in them that has a name."""
    sem, out = facts.semantics, []
    for o in facts.of("object"):
        kind = ((sem.get(o.id) or {}).get("asset") or {}).get("kind")
        if o.data["class"] != "code" or not o.data.get("inferred_code") or kind in NO_DATA:
            continue
        s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"]) or 0x10000
        if any(a < e and s < b for a, b in map(span, tabs)):
            continue
        said = {a: r for a in range(s, e) for p in KEYED
                if (r := sem.get(f"{p}{hx(a)}") or {}).get("label")}  # fmt: skip
        if s not in said:
            continue
        for a, b in pairwise([*sorted(said), e]):
            r = said[a]
            out.append({"module": r.get("module"), "start": hx(a), "end": hx(b), "width": None,
                        "label": r["label"], "purpose": r.get("purpose"),
                        "header": r.get("header"),
                        "kind": kind if a == s else "table"})  # fmt: skip
    return out


def inside_places(facts: Facts) -> dict[int, tuple[int, int]]:
    got: dict[int, tuple[int, int]] = (facts.memo.get(PLACES) or {}).get("inside", {})
    return got


def _places(facts: Facts) -> Facts:
    """No label with a tool's name for a byte only an address half names, where a place with a
    given name comes before it and nothing between them can move apart. Else the label stays."""
    ours = {
        parse_hex(r.data["addr"]): r
        for r in facts.of("label")
        if r.data["tier"] == "auto" and str(r.data["for"]).startswith("address_byte:")
    }
    if not ours:
        return facts
    from rc64.style import tool_names  # noqa: PLC0415 (it reads this module's names)

    given = {parse_hex(r.data["addr"]) for t in ("label", "label_under_io") for r in facts.of(t)
             if r.data["internal"] and r.data["tier"] not in ("auto", "derived")}  # fmt: skip
    edges = {parse_hex(r.data[k]) for t in ("pin", "free_space") for r in facts.of(t)
             for k in ("start", "end")}  # fmt: skip
    whole = not tool_names.partial(facts)
    held = sorted((parse_hex(o.data["start"]), parse_hex(o.data["end"]) or 0x10000)
                  for o in facts.of("object"))  # fmt: skip
    inside: dict[int, tuple[int, int]] = {}
    for a in ours:
        s = next((s for s, e in held if s <= a < e), a)
        for b in range(a - 1, -1, -1):
            if b + 1 in edges or not facts.image.loaded(b) or (b < s and not whole):
                break
            if b in given:
                inside[a] = (b, a - b)
                break
        for b in range(a + 1, 0x10000 if whole and a not in inside else 0):
            if b in edges or not facts.image.loaded(b):  # (nothing in front has a name)
                break
            if b in given:
                inside[a] = (b, a - b)
                break
    if not inside:
        return facts
    gone = {ours[a].id for a in inside}
    out = Facts([r for r in facts.records if r.id not in gone], facts.meta, facts.image,
                facts.semantics)  # fmt: skip
    if MEMO in facts.memo:
        out.memo[MEMO] = facts.memo[MEMO]
    out.memo[PLACES] = {"inside": {**inside_places(facts), **inside}, "from": facts}
    return out


def apart(facts: Facts) -> Facts:
    """The facts `joined` made its view from (`facts` itself when it is no view)."""
    memo = facts.memo.get(MEMO) or facts.memo.get(PLACES)
    got: Facts = memo["from"] if memo is not None else facts
    return got


def load(ws: Any, moves: bool = False) -> Facts:
    """The workspace's facts as the output side reads them; `moves`: as the source is written."""
    return joined(Facts.load(ws, moves))


def _object(like: Record | None, oid: str, s: int, e: int, **data: Any) -> Record:
    d = {**(like.data if like else {}), "start": hx(s), "end": hx(e), **data}
    if like is None:
        return Record(oid, "object", "inferred", d)
    return dataclasses.replace(like, id=oid, data=d)


def _layout(oid: str, n: int, row: int | None, source: str) -> Record:
    rows = [{"bytes": row or n, "repeat": n // (row or n), "format": "hex"}]
    if row and n % row:
        rows.append({"bytes": n % row, "repeat": 1, "format": "hex"})
    return Record(f"layout:{oid}", "layout", "inferred",
                  {"object": oid, "start": oid[2:], "end": hx(parse_hex(oid[2:]) + n),
                   "rows": rows, "source": source})  # fmt: skip


def _join(facts: Facts, tabs: list[dict[str, Any]]) -> Facts:
    spans = [span(t) for t in tabs]
    sem = dict(facts.semantics)
    named = {parse_hex(r.data["addr"]): str(r.data["name"]) for r in facts.of("label")
             if r.data.get("internal")}  # fmt: skip
    tools = {parse_hex(r.data["addr"]): str(r.data["tool_name"]) for r in facts.of("label")
             if r.data.get("internal") and r.data.get("tool_name")}  # fmt: skip
    inner: dict[int, tuple[int, int]] = {}
    said: dict[str, str] = {}
    for t, (s, e) in zip(tabs, spans, strict=True):
        inner |= {a: (s, a - s) for a in named if s < a < e}
        for m in (tools, named):
            said |= {n: f"{t['label']}+{a - s}" if a > s else t["label"]
                     for a, n in m.items() if s <= a < e and n != t["label"]}  # fmt: skip
        for a in range(s, e):
            for pre in KEYED:
                sem.pop(f"{pre}{hx(a)}", None)
        sem[key(t)] = {"label": t["label"], "purpose": t["purpose"], "header": t["header"],
                       "status": "final", 
                       "asset": {"by": "ai-data", "kind": t["kind"]},
                       **({"module": t["module"]} if t["module"] else {})}  # fmt: skip

    objects, gone = _objects(facts, tabs, spans, sem)
    cut = {o.id for o in objects}
    recs: list[Record] = []
    for r in facts.records:
        if r.type == "object":
            continue
        if r.type in ("label", "label_under_io"):
            a = parse_hex(r.data["addr"])
            if any(s <= a < e for s, e in spans) and r.data.get("internal"):
                continue
            if r.data.get("for") in gone and r.data["for"] not in cut:
                continue  # (blank bytes that joined the blank bytes before them)
        elif r.type in OF_OBJECT and r.data.get("object") in gone:
            continue
        elif r.type in ("annotation", "note") and r.data.get("text"):
            text = WORD.sub(lambda m: said.get(m.group(0), m.group(0)), str(r.data["text"]))
            if text != r.data["text"]:
                r = dataclasses.replace(r, data={**r.data, "text": text})
        recs.append(r)
    recs += objects
    by = {key(t): t for t in tabs}
    for o in objects:
        if o.id in gone or o.id in by:
            s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"])
            row = by[o.id].get("width") if o.id in by else None
            recs.append(_layout(o.id, e - s, row, "table" if o.id in by else "none"))
    recs += [Record(f"label:{t['start']}", "label", "derived",
                    {"addr": hx(span(t)[0]), "name": t["label"], "tier": "human", "for": key(t),
                     "internal": True, "tool_name": None}) for t in tabs]  # fmt: skip
    # (what a table leaves of an object may have had a name of its own)
    there = {r.data["addr"] for r in recs if r.type == "label"}
    recs += [Record(f"label:{o.id[2:]}", "label", "derived",
                    {"addr": o.id[2:], "name": sem[o.id]["label"], "tier": "human", "for": o.id,
                     "internal": True, "tool_name": None}) for o in objects
             if o.id not in by and o.id[2:] not in there and facts.by_id().get(o.id) is None
             and (sem.get(o.id) or {}).get("label")]  # fmt: skip
    out = Facts(recs, facts.meta, facts.image, sem)
    out.memo[MEMO] = {"width": {key(t): t.get("width") for t in tabs}, "inside": inner,
                      "names": said, "from": facts, "keys": {key(t) for t in tabs}}  # fmt: skip
    return out


def _objects(facts: Facts, tabs: list[dict[str, Any]], spans: list[tuple[int, int]],
             sem: dict[str, Any]) -> tuple[list[Record], set[str]]:  # fmt: skip
    """The objects with each table as one, and the ids of those that changed or went. What is left
    of an object at a table's border joins the blank bytes beside it when it is as blank."""
    out: list[Record] = []
    gone: set[str] = set()
    for o in sorted(facts.of("object"), key=lambda r: parse_hex(r.data["start"])):
        s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"])
        left = [(s, e)]
        for ts, te in spans:
            left = [p for a, b in left for p in ((a, min(b, ts)), (max(a, te), b)) if p[0] < p[1]]
        if left == [(s, e)]:
            out.append(o)
            continue
        gone.add(o.id)
        out += [_object(o, o.id[:2] + hx(a), a, b) for a, b in left]
    edges = {x for sp in spans for x in sp}
    out.sort(key=lambda r: parse_hex(r.data["start"]))
    merged: list[Record] = []
    grown: set[str] = set()
    for o in out:
        s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"])
        last = merged[-1] if merged else None
        if last is not None and parse_hex(last.data["end"]) == s and (
                parse_hex(last.data["start"]) in edges or e in edges or last.id in grown) \
                and _blank(facts, sem, last, o):  # fmt: skip
            pad = o if o.data["class"] == "data" else last
            gone |= {last.id, o.id}
            start = parse_hex(last.data["start"])
            merged[-1] = _object(pad, last.id, start, e)
            grown.add(last.id)
            continue
        merged.append(o)
    have = {t["start"] for t in tabs}
    merged += [_object(None, key(t), *span(t),
                      **{"class": "data", "kind": t["kind"], "joined": True})
               for t in tabs]  # fmt: skip
    assert len(have) == len(tabs)
    return sorted(merged, key=lambda r: parse_hex(r.data["start"])), gone


def _blank(facts: Facts, sem: dict[str, Any], a: Record, b: Record) -> bool:
    """Two neighbours nobody named that hold one value throughout."""
    if any(o.data["class"] == "code" or (sem.get(o.id) or {}).get("label") for o in (a, b)):
        return False
    s, e = parse_hex(a.data["start"]), parse_hex(b.data["end"])
    v = facts.image.read(s)
    return all(facts.image.read(x) == v for x in range(s, e))

"""The free checks on an answer to the numbers packet, and its record (`_program.values`)."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from rc64 import kbdata
from rc64.ai.answers import now
from rc64.ai.overview import SN, Finding, schema_findings
from rc64.analyze.util import hx, parse_hex
from rc64.render.constant_names import CONST
from rc64.semantics.lock import locked
from rc64.semantics.lock import write as write_semantics
from rc64.store.workspace import Workspace
from rc64.style import wording
from rc64.values import drawn, packed, pictures, places, record, strips, tunes, written
from rc64.values.packet import PROMPT_VERSION, Desk

S = "str"
SCHEMA: dict[str, Any] = {
    "groups": [{
        "what": S, "base": ("enum", ("decimal", "hex")),
        "names": [{"name": S, "value": "int"}],
        "uses": [{"at": S, "as": S}],
        "bytes": [{"from": S, "to": S}],
        "cells": [S],
    }],
    "also": [{"at": S, "as": S}],
    "functions": [{"name": S, "params": [S], "gives": S}],
    "letters": [{"name": S, "letters": S, "first": "int"}],
    "tables": [{"at": S, "count": SN, "rows": [S]}],
    "pictures": [{"at": S, "what": S, "back": "int", "pixels": ("enum?", ("hires", "multicolor")),
                  "rows": [S]}],
    "strips": [{"at": S, "what": S, "back": "int", "turned": ("enum?", ("v", "h", "vh"))}],
    "packed": [{"at": S, "what": S, "empty": "int", "bytes": "int", "wide": "int",
                "pixels": ("enum?", ("hires", "multicolor"))}],
    "drawn": [{"at": S, "what": S, "bytes": "int", "wide": "int", "cells": "bool", "back": "int",
               "pixels": ("enum?", ("hires", "multicolor"))}],
    "labels": [{"at": S, "name": S}],
    "records": [{"at": S, "what": S, "size": {"name": S, "value": "int"}, "entries": [S],
                 "fields": [{"at": "int", "name": S}]}],
    "scales": [{"at": S, "high": SN, "entries": "int", "what": S, "prefix": S, "first": "int",
                "step": "int"}],
    "tunes": [{"from": S, "to": S, "scale": SN, "events": [
        {"first": S, "low": "int?", "high": "int?", "then": [S]}]}],
    "kept": [{"at": [S], "why": S}],
    "left": [{"cell": S, "why": S}],
    "note": SN,
}  # fmt: skip
LATER = ("pictures", "strips", "packed", "drawn", "labels", "records", "scales", "tunes")
ADDRESS = re.compile(r"\$[0-9A-F]{4}")
LOWER = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)+$")
RESERVED = {written.FINDER, *written.STANDARD, "charset_bits", "sprite_shape"}
# the number again, or a word that says nothing of it
SAYS_VALUE = re.compile(
    r"(?:^|_)(?:VALUE|NUMBER|CONST|CONSTANT|BYTE|HEX|DEC)_|_(?:0X)?[0-9A-F]*\d[0-9A-F]*H$"
)


def whole(answer: dict[str, Any]) -> dict[str, Any]:
    """An answer from before some of its lists were asked, in today's form."""
    return {**{k: [] for k in LATER}, **answer}


def check(answer: Any, d: Desk) -> list[Finding]:
    """Every finding on an answer (empty: accepted)."""
    out: list[Finding] = []
    schema_findings(answer, SCHEMA, "", out)
    if out:
        return out
    taken = d.taken | {str(r["name"]) for r in kbdata.records() if r.get("name")}
    all_names = Counter(n["name"] for g in answer["groups"] for n in g["names"])
    seen: dict[int, str] = {}
    told_there = written.said(answer)
    for i, g in enumerate(answer["groups"]):
        out += _group(g, f"groups[{i}]", d, taken, all_names, seen, told_there)
    for i, u in enumerate(answer["also"]):
        at = parse_hex(u["at"]) if ADDRESS.fullmatch(u["at"]) else -1
        if at not in d.immediates:
            out.append(Finding("no_number", f"also[{i}]", f"{u['at']}: no plain number there"))
        elif (got := record.value(u["as"], d.values)) != d.immediates[at]:
            out.append(Finding("wrong_value", f"also[{i}]", f"{u['at']} holds "
                               f"${d.immediates[at]:02X}, {u['as']!r} gives {got}"))  # fmt: skip
        elif seen.setdefault(at, u["as"]) != u["as"]:
            out.append(Finding("twice", f"also[{i}]", f"{u['at']} is `{seen[at]}` in a group"))
    out += packed.check(answer, d, seen)
    mine = {n["name"]: int(n["value"]) for g in answer["groups"] for n in g["names"]}
    out += tunes.check(answer, d, {**d.values, **mine}, taken | set(all_names), seen)
    out += _tables(answer, d, taken | set(all_names), seen)
    out += drawn.check(answer, d, seen)
    out += places.check(answer, d, taken | set(all_names))
    out += _unsaid(answer, d, seen)
    out += pictures.check(answer, d.shapes)
    out += strips.check(answer, d.strips)
    told = Counter(c for g in answer["groups"] for c in g["cells"])
    told += Counter(x["cell"] for x in answer["left"])
    out += [Finding("not_answered", c, f"{x['name']} takes several numbers: name them, or say in "
                    "`left` why they need no names")
            for c, x in d.asked.items() if c not in told]  # fmt: skip
    out += [Finding("empty", f"left[{i}]", "no reason")
            for i, x in enumerate(answer["left"]) if not x["why"].strip()]  # fmt: skip
    return out


def _tables(answer: dict[str, Any], d: Desk, taken: set[str], seen: dict[int, str]
            ) -> list[Finding]:  # fmt: skip
    """The lines written for tables: each gives the bytes that are there."""
    out = []
    mine = Counter(x["name"] for k in ("functions", "letters") for x in answer[k])
    for kind in ("functions", "letters"):
        for x in answer[kind]:
            n = x["name"]
            if not LOWER.match(n) or n in RESERVED or n in taken or mine[n] > 1:
                out.append(Finding("name", kind, f"{n}: lower_snake of two words or more that "
                                   "nothing else has"))  # fmt: skip
            if kind == "letters":
                if not n.endswith("_text"):
                    out.append(Finding("name", kind, f"{n}: ends in `_text`"))
                if '"' in x["letters"] or "\\" in x["letters"]:
                    out.append(Finding("letters", kind, f"{n}: write `~` for a quote or backslash"))
                if not 0 <= x["first"] <= 0x100 - len(x["letters"]):
                    out.append(Finding("letters", kind, f"{n}: its codes pass $FF"))
    inside = {x["name"]: parse_hex(x["at"]) for x in answer["labels"] if ADDRESS.fullmatch(x["at"])}
    mine_ = {**d.places, **inside}
    t = written.terms(answer, {**d.values, **inside})
    for i, x in enumerate(answer["tables"]):
        where = f"tables[{i}]"
        if not ADDRESS.fullmatch(x["at"]):
            out.append(Finding("no_number", where, "`at` is an address like $A059"))
            continue
        try:
            got = written.read(x, t, d.facts.image)
        except written.RowError as exc:
            out.append(Finding("wrong_value", where, f"{x['at']}: {exc}"))
            continue
        o = next(
            (
                o
                for o in d.facts.of("object")
                if o.data["class"] == "data"
                and parse_hex(o.data["start"]) <= got.start < parse_hex(o.data["end"])
            ),
            None,
        )
        if o is None or got.end > parse_hex(o.data["end"]):
            says = "no data there" if o is None else f"the table ends before {o.data['end']}"
            out.append(Finding("no_number", where, f"{x['at']}: {says}"))
            continue
        starts = {got.start} if got.count else {r.start for r in got.rows}
        names = {v: k for k, v in mine_.items() if got.start < v < got.end and v not in starts}
        if names:
            a, name = min(names.items())
            out.append(Finding("label_inside", where, f"{name} begins at {hx(a)}: begin a line "
                               "there (and no loop over it)"))  # fmt: skip
        for r in got.rows:
            if (m := places.BY_NUMBER.search(r.text)) and m[1] in mine_:
                out.append(Finding("place_by_number", where, f"{m[0].strip()}: name the place in "
                                   "`labels`, begin a line there and use the name"))  # fmt: skip
                break
        lost = written.lost(d.facts, t, got, mine_)
        if lost is not None:
            out.append(Finding("address_lost", where, f"{hx(lost)} is half of an address: write "
                               "it from the label"))  # fmt: skip
        for a in range(got.start, got.end):
            if seen.setdefault(a, where) != where:
                out.append(Finding("twice", where, f"{hx(a)} is in a group's `bytes` or another "
                                   "table: `tables` alone is enough"))  # fmt: skip
                break
    return out


def _unsaid(answer: dict[str, Any], d: Desk, seen: dict[int, str]) -> list[Finding]:
    """Numbers and tables the answer passes over in silence."""
    kept: set[int] = set()
    out = []
    for i, x in enumerate(answer["kept"]):
        if bad := [a for a in x["at"] if not ADDRESS.fullmatch(a)]:
            out.append(Finding("no_number", f"kept[{i}]", f"{bad[0]}: an address like $A059"))
            continue
        kept |= {parse_hex(a) for a in x["at"]}
    if both := sorted(kept & set(seen) & d.must):
        out.append(Finding("twice", "kept", f"{hx(both[0])} has a name: not in `kept`"))
    if open_ := sorted(d.must - set(seen) - kept):
        out.append(Finding("not_answered", "code", f"{len(open_)} number(s) with neither a name "
                           "nor a reason: " + ", ".join(hx(a) for a in open_)))  # fmt: skip
    for a, (e, name) in sorted(d.tables.items()):
        if a not in kept and not any(b in seen for b in range(a, e)):
            out.append(Finding("not_answered", name, f"the table at {hx(a)}: name its values, "
                               "write its lines, or say in `kept` why not"))  # fmt: skip
    return out


def _group(g: dict[str, Any], path: str, d: Desk, taken: set[str], every: Counter[str],
           seen: dict[int, str], there: set[str]) -> list[Finding]:  # fmt: skip
    out = []
    names: dict[str, int] = {}
    if not g["what"].strip() or "\n" in g["what"]:
        out.append(Finding("empty", f"{path}.what", "one line: what the names of the group are"))
    out += [Finding("tool_word", f"{path}.what", f"{w!r} speaks of the tool, not the program")
            for w in wording.tool_words(g["what"])]  # fmt: skip
    for n in g["names"]:
        name, v = n["name"], n["value"]
        if not CONST.match(name):
            out.append(Finding("name", path, f"{name}: two words or more in UPPER_SNAKE"))
        if SAYS_VALUE.search(name):
            out.append(Finding("name", path, f"{name}: says the number, not what it is"))
        if name in taken or every[name] > 1:
            out.append(Finding("name_taken", path, f"{name} is the name of something else"))
        if not 0 <= v <= 0xFF:
            out.append(Finding("value", path, f"{name}: {v} is no byte"))
        if v in names.values():
            out.append(Finding("value", path, f"{name}: another name of the group has {v}"))
        names[name] = v
    if not g["names"]:
        out.append(Finding("empty", path, "a group with no names"))
    used = there & set(names)
    for j, u in enumerate(g["uses"]):
        at = parse_hex(u["at"]) if ADDRESS.fullmatch(u["at"]) else -1
        where = f"{path}.uses[{j}]"
        if at not in d.immediates:
            out.append(
                Finding("no_number", where, f"{u['at']}: no instruction with a plain number")
            )
            continue
        got = record.value(u["as"], names)
        if got != d.immediates[at]:
            out.append(Finding("wrong_value", where, f"{u['at']} holds {d.immediates[at]} "
                               f"(${d.immediates[at]:02X}), {u['as']!r} gives {got}"))  # fmt: skip
        if seen.setdefault(at, u["as"]) != u["as"]:
            out.append(Finding("twice", where, f"{u['at']} is `{seen[at]}` in another group"))
        used |= {n for n in names if re.search(rf"\b{n}\b", u["as"])}
    for j, b in enumerate(g["bytes"]):
        where = f"{path}.bytes[{j}]"
        if not all(ADDRESS.fullmatch(b[k]) for k in ("from", "to")):
            out.append(Finding("no_number", where, "from and to are addresses like $A059"))
            continue
        span = range(parse_hex(b["from"]), parse_hex(b["to"]) + 1)
        if not span or any(a not in d.data for a in span):
            out.append(Finding("no_number", where, "not all of it is written as plain bytes"))
            continue
        hit = {n for n, v in names.items() if v in {d.data[a] for a in span}}
        if not hit:
            out.append(Finding("wrong_value", where, "no byte of it has a value of the group"))
        for a in span:
            if seen.setdefault(a, path) != path:
                out.append(Finding("twice", where, "another group names these bytes"))
                break
        used |= hit
    if g["names"] and not used:
        out.append(Finding("unused", path, "no use and no byte takes one of its names"))
    return out


def current(ws: Workspace) -> dict[str, Any] | None:
    rec = (ws.semantics().get("_program") or {}).get("values")
    return rec if isinstance(rec, dict) else None


def write(ws: Workspace, answer: dict[str, Any], key: str) -> dict[str, Any]:
    """`_program.values` (a draft, versioned with its history)."""
    with locked(ws):
        sem = ws.semantics()
        program = dict(sem.get("_program", {}))
        prev = program.get("values")
        same = isinstance(prev, dict) and all(prev.get(k) == answer[k] for k in SCHEMA)
        if isinstance(prev, dict) and prev.get("answer_key") == key and same:
            return prev
        history: list[dict[str, Any]] = []
        if isinstance(prev, dict):
            history = [*prev.get("history", []), {k: v for k, v in prev.items() if k != "history"}]
        rec = {"version": len(history) + 1, "status": "draft", "prompt_version": PROMPT_VERSION,
               "answer_key": key, "written": now(), **{k: answer[k] for k in SCHEMA},
               "history": history}  # fmt: skip
        program["values"] = rec
        sem["_program"] = program
        write_semantics(ws, sem)
    return rec

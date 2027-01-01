"""Places inside a table, by name (`labels` and `records` of `_program.values`).

`labels`: a table that leads into other tables, or into itself, says `player_animation_list` and
not `animation_ptr_list+16`. `records`: the entries of a table that code reaches one by one say
which entry and which field, `movement_record_list+SPRITE_BRUSH*SPRITE_RECORD_SIZE+RECORD_CONTROL`
and not `movement_record_list+82`.

Texts asked about (`flat`, `packet`) never show them: no earlier question moves.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

from rc64.ai.overview import Finding
from rc64.analyze.data import io_view
from rc64.analyze.util import hx, parse_hex
from rc64.render.constant_names import CONST
from rc64.semantics import tables

LABEL = re.compile(r"^[a-z][a-z0-9_]*__[a-z][a-z0-9_]+$")
OFFSET = re.compile(r"([A-Za-z_][\w.]*)\+(\d+)\b")
BY_NUMBER = re.compile(r"\b([a-z]\w*__\w+)\s*\+\s*\d+(?!\s*[*\w])")  # `.word table+16`
SOME = 3  # different places in one table, from which on they are asked about
LARGEST = 256


def values(facts: Any) -> dict[str, Any]:
    rec = (facts.semantics.get("_program") or {}).get("values") or {}
    return rec if isinstance(rec, dict) else {}


# ---- what the source says ------------------------------------------------------------------------


def name(r: Any) -> None:
    """Give the renderer the labels an answer made, where the bytes have none."""
    if r.flat or r.packet or r.drop:
        return
    taken = {*r.labels.values(), *r.named.values()}
    told = [
        *(x["at"] for x in values(r.f).get("tables") or []),
        *(x["from"] for x in values(r.f).get("tunes") or []),
    ]
    for x in values(r.f).get("labels") or []:
        a, n = parse_hex(x["at"]), x["name"]
        o = r.obj_at(a)
        if a in r.named or n in taken or o is None or o.data["class"] != "data":
            continue
        s, row = parse_hex(o.data["start"]), tables.width(r.f, o.id) or 1
        if (a - s) % row and not any(s <= parse_hex(t) <= a for t in told):
            continue  # (in the middle of a line: nothing would define it)
        r.named[a] = r.labels[a] = n
        r.internal.add(a)
        r.inside.pop(a, None)
    r.label_addrs = sorted(r.named)


def constants(facts: Any) -> Iterator[tuple[str, dict[str, int]]]:
    """The names each record brings: its size and its fields."""
    for x in values(facts).get("records") or []:
        yield x["what"], {x["size"]["name"]: int(x["size"]["value"]),
                          **{f["name"]: int(f["at"]) for f in x["fields"]}}  # fmt: skip


def words(facts: Any) -> set[str]:
    return {n for x in values(facts).get("records") or [] for n in x["entries"]}


def offset(r: Any, base: int, text: str, off: int) -> str:
    """The place `off` bytes behind the table at `base`, which the file calls `text`."""
    plain = io_view.operand_text(text, off)
    if r.flat or r.packet or r.constants is None or off <= 0:
        return plain
    known = r.constants.values
    x = next((x for x in values(r.f).get("records") or [] if parse_hex(x["at"]) == base), None)
    if x is None or known.get(x["size"]["name"]) != x["size"]["value"]:
        return plain
    n, at = divmod(off, int(x["size"]["value"]))
    entry = x["entries"][n] if n < len(x["entries"]) else ""
    field = next((f["name"] for f in x["fields"] if f["at"] == at), "")
    entry, field = (w if known.get(w) == v else "" for w, v in ((entry, n), (field, at)))
    which = f"+{entry or n}*{x['size']['name']}" if n else ""
    return text + which + (f"+{field or at}" if at else "")


# ---- the question --------------------------------------------------------------------------------


def offsets(r: Any, items: Any) -> dict[int, dict[int, list[int]]]:
    """Table -> place in it -> the instructions that name it as the table and a distance."""
    got: dict[int, dict[int, list[int]]] = {}
    by = {n: a for a, n in r.named.items()}
    for a, i in items.items():
        if i.get("op") is None or i["mode"] in ("imm", "rel", "imp", "acc"):
            continue
        m = OFFSET.fullmatch(r.ref(int(i["op"]), a)[0])
        base = by.get(m[1].rpartition(".")[2]) if m else None
        o = r.obj_at(base) if base is not None else None
        if m and base is not None and o is not None and o.data["class"] == "data":
            got.setdefault(base, {}).setdefault(int(m[2]), []).append(a)
    return {b: x for b, x in sorted(got.items()) if len(x) >= SOME}


def aims(facts: Any, r: Any) -> dict[int, list[int]]:
    """Places inside a table that a table of addresses leads to -> the bytes that say so. A place
    with a name is none."""
    out: dict[int, list[int]] = {}
    for d in facts.of("address_byte"):
        at, to = parse_hex(d.data["at"]), parse_hex(d.data["target"])
        here, there = r.obj_at(at), r.obj_at(to)
        if d.data["half"] != "lo" or d.data.get("plus") or here is None or there is None:
            continue
        if here.data["class"] == there.data["class"] == "data" and to not in r.named:
            out.setdefault(to, []).append(at)
    return dict(sorted(out.items()))


def question(d: Any) -> list[str]:
    out = []
    if d.offsets:
        out += [
            "",
            f"## Tables reached by the distance from their start ({len(d.offsets)}): say in "
            "`records` how an entry is made, or in `kept` why it has no entries and fields",
        ]
        for b, x in d.offsets.items():
            said = [f"+{n} at {', '.join(hx(a) for a in at)}" for n, at in sorted(x.items())]
            out.append(f"- {hx(b)} {d.labels.get(b, '')}: {'; '.join(said)}")
    if d.aims:
        out += [
            "",
            f"## Places in a table that an address leads to ({len(d.aims)}): each gets a name in "
            "`labels`, or is in `kept` with the reason",
            *(f"- {hx(to)}, from {', '.join(hx(a) for a in at)}" for to, at in d.aims.items()),
        ]
    return out


def check(answer: dict[str, Any], d: Any, taken: set[str]) -> list[Finding]:
    out: list[Finding] = []
    told = {parse_hex(a) for x in answer["kept"] for a in x["at"] if a.startswith("$")}
    names: set[str] = set()
    at_: set[int] = set()
    for i, x in enumerate(answer["labels"]):
        where, n = f"labels[{i}]", x["name"]
        a = parse_hex(x["at"]) if re.fullmatch(r"\$[0-9A-F]{4}", x["at"]) else -1
        o = next((o for o in d.facts.of("object") if o.data["class"] == "data"
                  and parse_hex(o.data["start"]) < a < parse_hex(o.data["end"])), None)  # fmt: skip
        if o is None or a in d.places.values():
            says = f"{x['at']}: no place inside a table, or it has a name"
            out.append(Finding("no_number", where, says))
        if not LABEL.match(n) or n in taken or n in names:
            out.append(Finding("name", where, f"{n}: `data__what_it_is`, a name nothing else has"))
        names.add(n)
        at_.add(a)
    for i, x in enumerate(answer["records"]):
        out += _record(x, f"records[{i}]", d, answer, taken, names)
    recs = {parse_hex(x["at"]) for x in answer["records"] if x["at"].startswith("$")}
    for b, x in d.offsets.items():
        if b not in recs and b not in told:
            says = f"code reaches {len(x)} places in it by their distance: say in `records` how an "
            says += "entry is made, or in `kept` why not"
            out.append(Finding("not_answered", f"{hx(b)} {d.labels.get(b, '')}", says))
    if left := [a for a in d.aims if a not in at_ and a not in told]:
        says = f"{len(left)} place(s) an address leads to with neither a name nor a reason: "
        out.append(Finding("not_answered", "labels", says + ", ".join(hx(a) for a in left)))
    return out


def _record(x: dict[str, Any], where: str, d: Any, answer: dict[str, Any], taken: set[str],
            names: set[str]) -> list[Finding]:  # fmt: skip
    out = []
    size, fields = x["size"], x["fields"]
    if parse_hex(x["at"]) not in d.places.values():
        out.append(Finding("no_number", where, f"{x['at']}: no table begins there"))
    if not 1 < size["value"] <= LARGEST:
        out.append(Finding("value", where, f"an entry of {size['value']} bytes"))
    for n, v in [(size["name"], None), *((f["name"], f["at"]) for f in fields)]:
        if not CONST.match(n) or n in taken or n in names:
            out.append(Finding("name", where, f"{n}: two words or more in UPPER_SNAKE that nothing "
                               "else has"))  # fmt: skip
        if v is not None and not 0 <= v < size["value"]:
            out.append(Finding("value", where, f"{n}: {v} is not in an entry"))
        names.add(n)
    if len({f["at"] for f in fields}) < len(fields):
        out.append(Finding("value", where, "two names for one field"))
    known = {**d.values, **{n["name"]: n["value"] for g in answer["groups"] for n in g["names"]}}
    for i, n in enumerate(x["entries"]):
        if n and known.get(n) != i:
            out.append(Finding("wrong_value", where, f"entries: {n} is {known.get(n)}, not {i}"))
    used = (
        {n % size["value"] for n in d.offsets.get(parse_hex(x["at"]), {})}
        if size["value"]
        else set()
    )
    if lost := sorted(used - {f["at"] for f in fields} - {0}):
        out.append(Finding("not_answered", where, "the code reaches these fields: "
                           + ", ".join(f"+{n}" for n in lost)))  # fmt: skip
    return out

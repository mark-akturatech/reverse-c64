"""The `names wanted` section of a data packet and the checks on the names an answer gives:
the values the code selects entries of the group's tables with, which no
fact names, so the source keeps them as numbers until the data pass says what they stand for.

The list rests on the facts alone: it never looks at what the group's own answer named, or
answering would change the question. A set is asked for once, in the group that holds its first
table. A packet with the section carries its own prompt version (`data/2`); every other packet is
the one it was before, so its answers stand."""

from __future__ import annotations

import bisect
import re
from typing import Any

from rc64.analyze.util import parse_hex
from rc64.facts import Facts
from rc64.render import constants
from rc64.render.constant_names import CONST, tool_name

HEAD = "## names wanted"
VERSION = "data/2"
SAID = {"call": "passed to a routine", "jump": "passed to a routine", "branch": "passed to a "
        "routine", "fallthrough": "passed to a routine", "direct": "reads the entry",
        "store": "kept as the index", "compare": "compared with it",
        "first": "the first of a run"}  # fmt: skip


def _by_object(facts: Facts) -> dict[int, list[dict[str, Any]]]:
    """Object start -> the unnamed entries of the sets that object owns."""
    got: dict[int, list[dict[str, Any]]] | None = facts.memo.get("names_wanted")
    if got is not None:
        return got
    got = facts.memo["names_wanted"] = {}
    bare = facts.with_semantics({})
    named = {parse_hex(r.data["addr"]): str(r.data["name"])
             for r in facts.of("label") if r.data["internal"]}  # fmt: skip
    wanted = constants.build(bare, bare.labels(), named).wanted
    sets = {r.id: r.data for r in facts.of("index_set")}
    objects = sorted((parse_hex(o.data["start"]), parse_hex(o.data["end"]))
                     for o in facts.of("object") if o.data["class"] == "data")  # fmt: skip
    starts = [s for s, _e in objects]
    streams: dict[str, list[int]] = {}
    for s in facts.of("stream_object"):
        streams.setdefault(str(s.data.get("table")), []).append(parse_hex(s.data["start"]))
    for w in wanted:
        d = sets[w["set"]]
        bases = [parse_hex(t["base"]) for t in d["tables"]]
        bases += [parse_hex(a) for a in d.get("elements_of", [])]
        bases += [a for t in d.get("command_tables", []) for a in streams.get(t, [])]
        # (a table read only at constant entries is cut there: the object that holds the entry)
        at = [parse_hex(t["base"]) + int(t["scale"]) * w["value"] for t in d["tables"]]
        for b in [*sorted(b for b in bases if b in starts), *sorted(at), *sorted(bases)]:
            i = bisect.bisect_right(starts, b) - 1
            if i >= 0 and b < objects[i][1]:
                hows = {m["site"]: m["how"] for m in d["members"] if m["value"] == w["value"]}
                got.setdefault(starts[i], []).append({**w, "hows": hows})
                break
    return got


def lines(facts: Facts, group: Any, owners: Any, name: Any) -> list[str]:
    """The section for one group, empty when the facts want nothing of it. `owners`: the routines
    of a site; `name`: a routine's draft name."""
    out: list[str] = []
    by = _by_object(facts)
    for ob in group.objects:
        for w in by.get(ob.start, []):
            sites = []
            for s in w["sites"]:
                who = ", ".join(name(r) for r in owners(parse_hex(s))) or "no routine"
                sites.append(f"{s} in {who} ({SAID[w['hows'][s]]})")
            more = f"; reaches {w['reaches']}" if w.get("reaches") else ""
            out.append(f"{ob.oid} value {w['value']} (${w['value']:02X}): "
                       f"{'; '.join(sites)}{more}")  # fmt: skip
    if not out:
        return []
    return [
        f"{HEAD} (values the code selects entries of these tables with, or compares their bytes "
        "with, that nothing names: a name for each goes in `elements.entries` or "
        "`format.values[].name`)",
        *out,
    ]


def asked(facts: Facts, group: Any) -> bool:
    """The group's packet has the section (`facts`: the tool-named facts a packet is made of)."""
    by = _by_object(facts)
    return any(ob.start in by for ob in group.objects)


def version(text: str, plain: str) -> str:
    """The prompt version a packet is asked under."""
    return VERSION if f"\n{HEAD} " in text else plain


def faults(o: dict[str, Any], used: dict[str, int]) -> list[tuple[str, str]]:
    """(field, what is wrong) of the names one object of an answer gives; `used`: the names the
    answer gave so far."""
    out: list[tuple[str, str]] = []
    given: list[tuple[str, Any, Any]] = []
    e = o.get("elements")
    if isinstance(e, dict) and e.get("entries") is not None:
        if not isinstance(e["entries"], list):
            return [("elements.entries", "a list of {value, name}")]
        for j, x in enumerate(e["entries"]):
            value, name = (x.get("value"), x.get("name")) if isinstance(x, dict) else (None, None)
            where = f"elements.entries[{j}]"
            if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 255:
                out.append((where, "value: the number the code uses, 0 to 255"))
            else:
                given.append((where, value, name))
    f = o.get("format")
    if isinstance(f, dict):
        for j, v in enumerate(f.get("values") or []):
            if isinstance(v, dict) and v.get("name") is not None:
                value = str(v.get("value") or "")
                if re.fullmatch(r"\$[0-9A-Fa-f]{2}", value):
                    given.append((f"format.values[{j}]", parse_hex(value), v["name"]))
    for where, value, name in given:
        if not isinstance(name, str) or not CONST.match(name) or tool_name(name):
            out.append((where, f"{name!r}: two or more words in upper snake case, none of them "
                        "a tool name"))  # fmt: skip
        elif _restates(name, value):
            out.append((where, f"{name}: only says the value again"))
        elif used.setdefault(name, value) != value or list(
            n for _w, _v, n in given
        ).count(name) > 1:  # fmt: skip
            out.append((where, f"{name}: names two values"))
    return out


def _restates(name: str, value: int) -> bool:
    """`CONST_05`, `VALUE_5`, `ENTRY_0A`: a generic word and the number."""
    head, _, last = name.rpartition("_")
    generic = {"CONST", "VALUE", "NUMBER", "ENTRY", "INDEX", "ITEM", "BYTE", "CODE", "TYPE", "ID"}
    same = last in {str(value), f"{value:02d}", f"{value:02X}", f"{value:X}"}
    return same and all(w in generic for w in head.split("_"))

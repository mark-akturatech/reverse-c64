"""Where a record comes from when its pass gives no `supports`: `via` ids and named roots.

One rule per record type, read from the final records only (`Index`). A rule returns the ids
the record follows from; a type in `ROOTS` is where a chain starts. Records with `supports`
keep them: the rules are for the rest.
"""

from __future__ import annotations

import bisect
import re
from collections.abc import Callable, Iterable, Iterator
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.store.records import Record

# where a chain starts, by record type (`trace_*` types are `trace` as well)
ROOTS = {
    "image": "load",
    "region": "load",
    "cart": "load",
    "disk": "load",
    "disk_file": "load",
    "part_context": "load",
    "part_entry": "load",
    "part_load": "load",
    "seed_state": "seed",
    "rom_set": "kb",
    "region_class": "kb",
    "signature_match": "kb",
    "pinned": "directive",
    "profile_run": "trace",
    "call_graph": "summary",
    "keep_set": "summary",
    "irq_sources": "summary",
    "program_digest": "summary",
}
VIA_CAP = 8  # ids kept in `via` (the rest counted in `via_more`)
_HEX = re.compile(r"^\$[0-9A-F]{4}$")
_ID = re.compile(r"^[a-z_.]+:")
_HEX_IN = re.compile(r"\$[0-9A-F]{4}\b")


class Index:
    """The final records, indexed for the rules."""

    def __init__(self, recs: Iterable[Record]) -> None:
        self.by_id: dict[str, Record] = {}
        self.ins_at: dict[int, str] = {}
        self.ins_end: dict[int, str] = {}  # the instruction ending at an address
        self.into: dict[int, list[str]] = {}  # address -> edges into it
        self.leader: dict[int, int] = {}  # instruction -> its block's first instruction
        self.xref_to: dict[int, list[str]] = {}
        self.operand: dict[int, list[str]] = {}  # address -> instructions naming it
        self.vic_bank: dict[str, list[str]] = {}
        objs: list[tuple[int, int, str]] = []
        for r in recs:
            self.by_id[r.id] = r
            try:
                self._take(r, objs)
            except (KeyError, ValueError, TypeError):
                continue  # (a record without its type's fields: a synthetic pass's)
        objs.sort()
        self.obj_starts = [o[0] for o in objs]
        self.objs = objs

    def _take(self, r: Record, objs: list[tuple[int, int, str]]) -> None:
        d = r.data
        if r.type == "ins":
            a = parse_hex(d["addr"])
            self.ins_at[a] = r.id
            self.ins_end[a + int(d["len"])] = r.id
            if isinstance(d.get("op"), int) and d.get("mode") not in ("imm", "rel", "imp"):
                self.operand.setdefault(d["op"], []).append(r.id)
        elif r.type == "edge":
            self.into.setdefault(parse_hex(d["dst"]), []).append(r.id)
        elif r.type == "block":
            lead = parse_hex(d["start"])
            for a in d["ins"]:
                self.leader[parse_hex(a)] = lead
        elif r.type == "xref":
            self.xref_to.setdefault(parse_hex(d["base"]), []).append(r.id)
        elif r.type == "vic_layout_fact":
            self.vic_bank.setdefault(d["bank"], []).append(r.id)
        elif r.type == "object":
            objs.append((parse_hex(d["start"]), parse_hex(d["end"]), r.id))

    def object_at(self, a: int) -> str | None:
        i = bisect.bisect_right(self.obj_starts, a) - 1
        if i >= 0 and self.objs[i][0] <= a < self.objs[i][1]:
            return self.objs[i][2]
        return None

    def objects_over(self, s: int, e: int) -> list[str]:
        i = max(bisect.bisect_right(self.obj_starts, s) - 1, 0)
        out = []
        while i < len(self.objs) and self.objs[i][0] < e:
            if self.objs[i][1] > s:
                out.append(self.objs[i][2])
            i += 1
        return out

    def has(self, rid: str) -> bool:
        return rid in self.by_id

    def entry(self, a: int) -> list[str]:
        e = f"entry:{hx(a)}"
        return [e] if e in self.by_id else []


def _addr(text: str) -> int | None:
    head = text.split(":")[0]
    return parse_hex(head) if _HEX.match(head) else None


def _named(ix: Index, data: Any, limit: int = 32) -> list[str]:
    """Record ids and instruction addresses named anywhere in `data` (depth first)."""
    out: list[str] = []
    stack = [data]
    while stack and len(out) < limit:
        v = stack.pop()
        if isinstance(v, dict):
            stack.extend(reversed(list(v.values())))
        elif isinstance(v, list):
            stack.extend(reversed(v))
        elif isinstance(v, str):
            if _ID.match(v) and v in ix.by_id:
                out.append(v)
            elif _HEX.match(v) and parse_hex(v) in ix.ins_at:
                out.append(ix.ins_at[parse_hex(v)])
    return out


def _ins(ix: Index, r: Record) -> list[str]:
    # code because its block is reached: the entry there and the edges into its first instruction
    a = parse_hex(r.data["addr"])
    lead = ix.leader.get(a, a)
    return ix.entry(lead) + sorted(ix.into.get(lead, []))


def _state(ix: Index, r: Record) -> list[str]:
    a = parse_hex(r.data["addr"])
    out = [ix.ins_at[a]] if a in ix.ins_at else []
    if ix.entry(a) and ix.has("seed:main"):
        out.append("seed:main")
    for e in sorted(ix.into.get(a, [])):
        src = f"state:{e.split(':', 1)[1].split('>')[0]}"
        if src in ix.by_id:
            out.append(src)
    return out


def _label(ix: Index, r: Record) -> list[str]:
    f = r.data.get("for")
    if isinstance(f, str) and f in ix.by_id:
        return [f]
    a = parse_hex(r.data["addr"])
    o = ix.object_at(a)
    out = ([o] if o else []) + sorted(ix.xref_to.get(a, []))
    # a cell outside the program: the instructions naming it, or it as a pointer's high byte
    return out or sorted(ix.operand.get(a, [])) or sorted(ix.operand.get(a - 1, []))


def _object(ix: Index, r: Record) -> list[str]:
    if r.data.get("routine") and r.data["routine"] in ix.by_id:
        return [r.data["routine"]]
    a = parse_hex(r.data["start"])
    return [ix.ins_at[a]] if r.data["class"] == "code" and a in ix.ins_at else []


def _lineage(ix: Index, r: Record) -> list[str]:
    return [r.data["id"]] if r.data["id"] in ix.by_id else []


def _shared_tail(ix: Index, r: Record) -> list[str]:
    b = f"block:{r.data['block']}"
    return ([b] if b in ix.by_id else []) + [x for x in r.data["shared_by"] if x in ix.by_id]


def _tail_call(ix: Index, r: Record) -> list[str]:
    ids = [f"ins:{r.data['src']}", f"r:{r.data['from']}", f"r:{r.data['to']}"]
    return [x for x in ids if x in ix.by_id]


def _extent(ix: Index, r: Record) -> list[str]:
    return ix.objects_over(parse_hex(r.data["start"]), parse_hex(r.data["end"]))


def _skipped(ix: Index, r: Record) -> list[str]:
    j = ix.ins_end.get(parse_hex(r.data["start"]))
    return [j] if j else []


def _sink(ix: Index, r: Record) -> list[str]:
    out = []
    for ev in r.data.get("evidence", []):
        if isinstance(ev, str) and ev.startswith("vic:"):
            out += ix.vic_bank.get(ev.split(":")[1], [])
    return out + _named(ix, r.data)


def _sys_entry(ix: Index, r: Record) -> list[str]:
    return [x for x in ("image:main",) if x in ix.by_id] + sorted(
        i for i in ix.by_id if i.startswith("basic_line:")
    )[:1]


def _scanned(ix: Index, r: Record) -> list[str]:
    # a guess from the loaded bytes
    return ["image:main"] if ix.has("image:main") else []


def _question(ix: Index, r: Record) -> list[str]:
    where = str(r.data.get("where", ""))
    if where in ix.by_id:
        return [where]
    if f"{where}:main" in ix.by_id:
        return [f"{where}:main"]  # (a question about a whole-program record: `rom_set`)
    a = _addr(where)
    out = [ix.ins_at[a]] if a is not None and a in ix.ins_at else []
    if not out and a is not None:
        o = ix.object_at(a)
        out = [o] if o else []
    out += _named(ix, r.data.get("detail", {}), 8)
    # the instructions its text names ("code at $0825 transfers to ...")
    out += [ix.ins_at[parse_hex(x)] for x in _HEX_IN.findall(r.data.get("why", ""))
            if parse_hex(x) in ix.ins_at]  # fmt: skip
    # else a question about the program as a whole (no entry, no ROM images)
    return out or (["image:main"] if ix.has("image:main") else [])


def _vic_layout(ix: Index, r: Record) -> list[str]:
    return _named(ix, {"sites": r.data.get("sites", []), "copies": r.data.get("copies", [])})


def _label_conflict(ix: Index, r: Record) -> list[str]:
    ids = [f"label:{r.data['addr']}", f"label:{r.data['taken_by']}"]
    return [x for x in ids if x in ix.by_id]


RULES: dict[str, Callable[[Index, Record], list[str]]] = {
    "ins": _ins,
    "state": _state,
    "label": _label,
    "label_conflict": _label_conflict,
    "object": _object,
    "lineage": _lineage,
    "shared_tail": _shared_tail,
    "tail_call": _tail_call,
    "extent": _extent,
    "skipped": _skipped,
    "sink": _sink,
    "sys_entry": _sys_entry,
    "basic_line": _scanned,
    "packed_input": _scanned,
    "cand": _scanned,
    "island": _scanned,
    "vic_layout_fact": _vic_layout,
}


def via_and_root(ix: Index, r: Record) -> tuple[list[str], str | None]:
    """(via ids, root) for a record with no supports."""
    root = ROOTS.get(r.type) or ("trace" if r.type.startswith("trace_") else None)
    rule = RULES.get(r.type)
    if rule is not None:
        via = rule(ix, r)
    elif r.type.startswith("unknown."):
        via = _question(ix, r)
    elif root is not None:
        via = []
    else:
        via = _named(ix, r.data)  # the records and instructions it names
    via = [v for v in dict.fromkeys(via) if v != r.id]
    if r.type == "vic_layout_fact" and r.data.get("seed"):
        root = "seed"
    if r.type == "object" and r.data["class"] == "unknown":
        root = "leftover"
    if r.type == "lineage" and not via:
        root = "history"
    if r.type == "rejected_target" and not via:
        root = "load"  # (a target the load does not cover, from no instruction: a vector)
    if r.type == "label" and r.data.get("tier") == "kb":
        root = "kb"  # a name from the knowledge base (a register, a ROM routine)
    if r.type == "extent" and not via:
        root = "kb"  # the memory map: zero page, stack, system area, I/O
    if r.type == "pin":  # the machine's own places, or what a run showed or compared
        root = "kb" if r.data["reason"] in ("low", "io", "vector", "cartridge") else "trace"
    if r.type in ("address_byte", "free_space") and not via:
        root = "trace"
    return via, root


def chain_ids(r: Record) -> Iterator[str]:
    """The links of a record: its supports, then its provenance `via`."""
    yield from r.supports
    if r.prov:
        yield from r.prov.get("via", ())

"""Data groups: the tasks of the data pass.

A task is a run of data objects a reader would describe together: consecutive objects of the
pass (no code object between them) of one family (graphics, text, tables, streams) that share an
accessor routine, or that no routine accesses (a block of sprite frames, a string table printed
through a pointer, a sound driver's state bytes, a set of parallel per-side tables). Objects
the other passes own are left out: kind `variable` and any object whose first byte is a
profiled cell (the variable pass names those), padding, the BASIC stub, unused screen bytes,
objects under a KB label and chip registers ($D000-$DFFF). A group is named by its first object
(`data:$XXXX`), members in address order. The accessors are the routines of the instructions
that land in the object (`direct_spans`: an indexed access with an unknown index counts for the
object its base is in) and of the immediate loads of its address (`imm_link`). Facts only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.store.records import Record

SKIP_KINDS = {"variable", "padding", "basic_stub", "screen_unused"}
FAMILY = {
    "sprites": "graphics", "charset": "graphics", "bitmap": "graphics",
    "screen_data": "graphics", "colours": "graphics", "sprite_pointers": "tables",
    "text": "text", "screen_text": "text",
    "command_stream": "stream", "music": "stream",
}  # fmt: skip
IO = range(0xD000, 0xE000)


@dataclass(frozen=True)
class Obj:
    oid: str  # the object id (`d:$XXXX`)
    start: int
    end: int
    kind: str
    users: frozenset[str]  # routine ids


@dataclass(frozen=True)
class Group:
    gid: str  # `data:$XXXX`, the first member's start
    objects: tuple[Obj, ...]

    @property
    def first(self) -> int:
        return self.objects[0].start

    @property
    def size(self) -> int:
        return sum(o.end - o.start for o in self.objects)


def family(kind: str) -> str:
    return FAMILY.get(kind, "tables")


def _owners(facts: Facts) -> dict[int, set[str]]:
    blocks = {b.data["start"]: b.data for b in facts.of("block")}
    out: dict[int, set[str]] = {}
    for r in facts.of("routine"):
        for b in r.data["blocks"]:
            for a in blocks.get(b, {}).get("ins", []):
                out.setdefault(parse_hex(a), set()).add(r.id)
    return out


def _code_spans(facts: Facts) -> list[tuple[int, int, str]]:
    return sorted((parse_hex(o.data["start"]), parse_hex(o.data["end"]), o.authority)
                  for o in facts.of("object") if o.data["class"] == "code")  # fmt: skip


def real_code(spans: list[tuple[int, int, str]], a: int) -> bool:
    """An instruction the program runs: inside a code object and not inferred code over I/O."""
    for s, e, auth in spans:
        if s <= a < e:
            return not (a in IO and auth == "inferred")
    return False


VALUES = re.compile(r"\$([0-9A-Fa-f]{2})")
INDEXED = ("abx", "aby", "zpx", "zpy")
INDIRECT = ("izy", "izx", "ind")


def index_values(facts: Facts, x: Record) -> set[int] | None:
    """The values the index register of one xref takes (`index_value`, else its loop's
    `index_range`), {0} with no index, None when unknown."""
    d = x.data
    if not d.get("index"):
        return {0}
    s = str(d.get("index_value") or "")
    if s and "?" not in s and "%" not in s:
        got = {int(m, 16) for m in VALUES.findall(s)}
        if got:
            return got
    r = records(facts).get(d["loop_index"]) if d.get("loop_index") else None
    if r is not None and r.data.get("values"):
        return {v for lo, hi in r.data["values"] for v in range(int(lo), int(hi) + 1)}
    return None


def direct_spans(facts: Facts, x: Record) -> list[tuple[int, int]]:
    """Where one access lands as far as the code says: an absolute or zero-page operand, an
    indexed operand plus each known index (the base element alone when the index is unknown:
    the instruction names the table its base is in), an indirect access only when bounded."""
    d = x.data
    mode = d["mode"]
    if mode in ("imm", "rel"):
        return []
    if mode in INDIRECT:
        if d.get("bounded"):
            return [(parse_hex(lo), parse_hex(hi)) for lo, hi in d.get("ranges") or []]
        # a pointer loaded from a table reads at its entries (`pointer_read`)
        pr = records(facts).get(f"pointer_read:{d['site']}")
        return [(parse_hex(lo), parse_hex(hi)) for lo, hi in pr.data["ranges"]] if pr else []
    if mode in INDEXED:
        base = parse_hex(d.get("base") or "$0000")
        vals = index_values(facts, x)
        if vals is None:
            return [(base, base + 1)]
        wrap = 0x100 if mode.startswith("zp") else 0x10000
        return sorted({((base + v) % wrap, (base + v) % wrap + 1) for v in vals})
    return [(parse_hex(lo), parse_hex(hi)) for lo, hi in d.get("ranges") or []]


def exact(facts: Facts, x: Record) -> bool:
    """Whether `direct_spans` is every place the access may land (an unknown index or an
    unbounded pointer may land anywhere in its ranges)."""
    mode = x.data["mode"]
    if mode in INDIRECT:
        return bool(x.data.get("bounded"))
    return mode not in INDEXED or index_values(facts, x) is not None


def access_sites(facts: Facts, s: int, e: int, maybe: bool = False) -> list[Record]:
    """The xrefs from real code that land in `s..e` (`direct_spans`); with `maybe`, those whose
    ranges may reach it but whose operand names another place and whose index is unknown."""
    spans = _code_spans(facts)
    out = []
    for x in facts.of("xref"):
        d = x.data
        if d["mode"] in ("imm", "rel") or not real_code(spans, parse_hex(d["site"])):
            continue
        hit = any(lo < e and s < hi for lo, hi in direct_spans(facts, x))
        may = (
            not hit
            and not exact(facts, x)
            and any(parse_hex(lo) < e and s < parse_hex(hi) for lo, hi in d.get("ranges") or [])
        )
        if may if maybe else hit:
            out.append(x)
    return sorted(out, key=lambda x: parse_hex(x.data["site"]))


def address_loads(facts: Facts, s: int, e: int) -> list[Record]:
    """The immediate loads of an address inside `s..e` (`imm_link`: a pointer set to it)."""
    return sorted((r for r in facts.of("imm_link") if s <= parse_hex(r.data["target"]) < e),
                  key=lambda r: parse_hex(r.data["site"]))  # fmt: skip


def skipped(facts: Facts) -> set[int]:
    """Starts of data objects another pass names or that hold nothing to describe."""
    prof = {parse_hex(p.data["cell"]) for p in facts.of("cell_profile")}
    kb = {parse_hex(r.data["addr"]) for r in facts.of("label") if r.data.get("tier") == "kb"}
    out = set()
    for o in facts.of("object"):
        if o.data["class"] != "data":
            continue
        s = parse_hex(o.data["start"])
        if o.data.get("kind") in SKIP_KINDS or s in prof or s in kb or s in IO:
            out.add(s)
    return out


def objects(facts: Facts) -> list[Obj]:
    """Every data object of the pass, with its accessor routines, in address order."""
    if "data_objects" not in facts.memo:
        facts.memo["data_objects"] = _objects(facts)
    return list(facts.memo["data_objects"])


def _read_unknown(facts: Facts, spans: list[tuple[int, int, str]]) -> set[int]:
    """Starts of unclassified bytes the program's code names as a table (how far it goes is what
    is not known): they are data with a name to be given (run-hardening 5a.4)."""
    from rc64.render import bases  # noqa: PLC0415

    moved = bases.operands(facts)
    at = {parse_hex(x.data["base"]) for x in facts.of("xref")
          if x.data["mode"] in INDEXED and parse_hex(x.data["site"]) not in moved
          and x.data.get("io") != "yes"
          and real_code(spans, parse_hex(x.data["site"]))}  # fmt: skip
    return at & {parse_hex(o.data["start"]) for o in facts.of("object")
                 if o.data["class"] == "unknown"}  # fmt: skip


def _objects(facts: Facts) -> tuple[Obj, ...]:
    owners = _owners(facts)
    skip = skipped(facts)
    spans = _code_spans(facts)
    named = _read_unknown(facts, spans)
    rows = sorted(((parse_hex(o.data["start"]), parse_hex(o.data["end"]), o)
                   for o in facts.of("object")
                   if o.data["class"] == "data" or parse_hex(o.data["start"]) in named),
                  key=lambda t: t[0])  # fmt: skip
    users: dict[int, set[str]] = {s: set() for s, _e, _o in rows}
    starts = [s for s, _e, _o in rows]
    import bisect  # noqa: PLC0415

    def hit(lo: int, hi: int) -> list[int]:
        i = max(0, bisect.bisect_right(starts, lo) - 1)
        got = []
        while i < len(rows) and rows[i][0] < hi:
            if rows[i][1] > lo:
                got.append(rows[i][0])
            i += 1
        return got

    for x in facts.of("xref"):
        d = x.data
        if d["mode"] in ("imm", "rel"):
            continue
        site = parse_hex(d["site"])
        own = owners.get(site)
        if not own or not real_code(spans, site):
            continue
        for lo, hi in direct_spans(facts, x):
            for s in hit(lo, hi):
                users[s] |= own
    for r in facts.of("imm_link"):
        t = parse_hex(r.data["target"])
        for s in hit(t, t + 1):
            users[s] |= owners.get(parse_hex(r.data["site"]), set())
    return tuple(Obj(o.id, s, e, str(o.data.get("kind") or "bytes"), frozenset(users[s]))
                 for s, e, o in rows if s not in skip)  # fmt: skip


def groups(facts: Facts) -> list[Group]:
    """Every data group, in address order: consecutive objects of the pass of one family that
    share an accessor (or have none) with no code between them (a string table split by
    terminators the tools left unclassified is one group; one cut by a routine is two)."""
    code = sorted(s for s, _e, _a in _code_spans(facts))
    import bisect  # noqa: PLC0415

    out: list[list[Obj]] = []
    alone = [[o] for o in objects(facts) if o.oid[0] == "u"]  # (unclassified: no neighbour's)
    for o in objects(facts):
        if o.oid[0] == "u":
            continue
        last = out[-1][-1] if out else None
        between = last is not None and bisect.bisect_left(code, last.end) < bisect.bisect_left(
            code, o.start)  # (a code object starts in the gap)  # fmt: skip
        if (last is not None and not between and family(last.kind) == family(o.kind)
                and (last.users & o.users or last.users == o.users)):  # fmt: skip
            out[-1].append(o)
        else:
            out.append([o])
    out = sorted([*out, *alone], key=lambda m: m[0].start)
    return [Group(f"data:{hx(m[0].start)}", tuple(m)) for m in out]


def records(facts: Facts) -> dict[str, Record]:
    return facts.by_id()


def key_of(facts: Facts, start: str) -> str:
    """The record key of the object at `$XXXX`: `d:`, or `u:` where no pass said what it is."""
    by = facts.by_id()
    return f"u:{start}" if f"u:{start}" in by and f"d:{start}" not in by else f"d:{start}"


def by_id(facts: Facts) -> dict[str, Group]:
    return {g.gid: g for g in groups(facts)}


def group_of(facts: Facts, target: str) -> Group:
    """The group named `data:$XXXX`, or the group holding the address `$XXXX` / `d:$XXXX`."""
    t = target.strip()
    for pre in ("data:", "d:"):
        t = t.removeprefix(pre)
    try:
        a = parse_hex(t)
    except ValueError:
        raise KeyError(f"{target!r} is not a data object or group id") from None
    for g in groups(facts):
        if any(o.start <= a < o.end for o in g.objects):
            return g
    raise KeyError(f"no data group holds {hx(a)} (not a data object, or one another pass names)")


def obj_of(facts: Facts, oid: str) -> Obj | None:
    return next((o for o in objects(facts) if o.oid == oid), None)


def as_dict(g: Group) -> dict[str, Any]:
    return {"group": g.gid, "objects": [{"object": o.oid, "start": hx(o.start), "end": hx(o.end),
            "kind": o.kind, "users": sorted(o.users)} for o in g.objects]}  # fmt: skip

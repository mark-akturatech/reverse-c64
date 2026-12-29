"""The admissible-evidence table: which cited records count as evidence for each command.

Provisional (design risk "the table is provisional"): an accepted claim is still only tier 3,
and `rc64 propose list` shows the citation kinds. Changing a row changes no interface.
`check` returns None when some cited record is admissible, else what was needed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from rc64.analyze.util import parse_hex
from rc64.proposals.touch import ins_successors
from rc64.store.records import Record

if TYPE_CHECKING:
    from rc64.proposals.guards import World

STACK_OPS = {"pla", "plp", "tsx", "txs"}


def _h(d: dict[str, Any], k: str) -> int | None:
    v = d.get(k)
    return parse_hex(v) if isinstance(v, str) and v.startswith("$") else None


def _lists(d: dict[str, Any], k: str, a: int) -> bool:
    return any(isinstance(v, str) and v.startswith("$") and parse_hex(v) == a for v in d.get(k, []))


def _span(d: dict[str, Any], lo: str = "start", hi: str = "end") -> tuple[int, int] | None:
    s, e = _h(d, lo), _h(d, hi)
    return (s, e) if s is not None and e is not None else None


def check(
    p: dict[str, Any], cited: list[Record], w: World, sub: dict[str, Any] | None
) -> str | None:
    fn = _RULES[p["command"]]
    return fn(p, cited, w, sub)


def _code(p: dict[str, Any], cited: list[Record], w: World, sub: Any) -> str | None:
    a = parse_hex(p["addr"])
    for r in cited:
        d, t = r.data, r.type
        if t == "edge" and _h(d, "dst") == a:
            return None
        if t in ("vector_value", "vector_candidate") and _h(d, "target") == a:
            return None
        if t in ("table_cand", "dispatch_table") and _lists(d, "targets", a):
            return None
        if t == "island_ref" and d.get("island") == f"island:${a:04X}":
            return None
        if t == "island" and _h(d, "start") == a:
            end = _h(d, "end")
            # it runs into proven code: it falls through into it, or calls or jumps to it
            if d.get("referenced") or d.get("calls") or (end in w.proven and w.proven[end] == end):
                return None
        if t == "ins" and a in ins_successors(d):
            return None
        if t == "entry" and _h(d, "addr") == a and r.authority == "observed":
            return None
        if t == "stack_return" and _h(d, "addr") == a:
            return None
        if t == "probe_result" and any(_lists(v, "starts", a) for v in d.get("variants", [])):
            return None
    return (
        "code needs an edge, vector value, table or island reference naming the address, an "
        "island there, an instruction that flows into it, or a probe that ran an instruction "
        "there"
    )


def _target(p: dict[str, Any], cited: list[Record], w: World, sub: Any) -> str | None:
    site, a = parse_hex(p["site"]), parse_hex(p["target"])
    has_site = any(r.type == "ins" and _h(r.data, "addr") == site for r in cited)
    i = w.ins.get(site)
    cell = int(i.data["op"]) if i is not None and i.data["mode"] == "ind" else None
    writer = False
    for r in cited:
        d = r.data
        if r.type == "xref" and d["kind"] != "read" and d["mn"] != "jmp":
            touches_cell = cell is None or any(
                parse_hex(lo) <= c < parse_hex(hi)
                for lo, hi in d["ranges"]
                for c in (cell, cell + 1)
            )
            writer = writer or touches_cell
        if r.type == "vector_candidate" and _h(d, "target") == a:
            writer = True
        if r.type == "table_cand" and _lists(d, "targets", a):
            writer = True
    if has_site and writer:
        return None
    if any(r.type == "probe_result" and _probe_went(r.data, site, a) for r in cited):
        return None
    return (
        "target needs the site's instruction and a writer of its cell, a vector candidate or a "
        "table naming the target, or a probe that saw the transfer"
    )


def _transfers(d: dict[str, Any]) -> list[dict[str, Any]]:
    return [t for v in d.get("variants", []) for t in v.get("transfers", [])]


def _probe_went(d: dict[str, Any], site: int, a: int) -> bool:
    return any(_h(t, "site") == site and _lists(t, "targets", a) for t in _transfers(d))


def _probe_selects(d: dict[str, Any], x: int) -> bool:
    """Two variants of the step that differ in `$X` (`--each`) ran different instructions."""
    seen: dict[str, frozenset[str]] = {}
    for v in d.get("variants", []):
        val = next((val for c, val in (v.get("each") or {}).items() if _cell_is(c, x)), None)
        if val is None:
            continue
        starts = frozenset(v.get("starts", []))
        if any(other != val and s != starts for other, s in seen.items()):
            return True
        seen.setdefault(val, starts)
    return False


def _cell_is(name: str, x: int) -> bool:
    try:
        return name.startswith("$") and parse_hex(name) == x
    except ValueError:
        return False


def _cell(p: dict[str, Any], cited: list[Record], w: World, sub: Any) -> str | None:
    x, role = parse_hex(p["cell"]), p["args"]["role"]
    reads: set[int] = set()
    for r in cited:
        d = r.data
        if r.type == "probe_result":
            if role == "vector" and any(
                t.get("kind") == "jmp_ind" and _h(t, "cell") == x for t in _transfers(d)
            ):
                return None
            if role == "pointer" and any(_lists(v, "pointers", x) for v in d.get("variants", [])):
                return None
            if role == "state" and _probe_selects(d, x):
                return None
            continue
        if role == "vector":
            if r.type == "xref" and d["mn"] == "jmp" and d["mode"] == "ind" and _h(d, "base") == x:
                return None
            sp = _span(d, "src", "src_end") if r.type == "copy" else None
            if sp and sp[0] <= x and x + 1 < sp[1]:
                return None
            if r.type == "xref" and d["kind"] == "read" and d["mn"] in ("lda", "ldx", "ldy"):
                reads |= {
                    c
                    for lo, hi in d["ranges"]
                    for c in (x, x + 1)
                    if parse_hex(lo) <= c < parse_hex(hi)
                }
        elif role == "state":
            if r.type == "compare":
                return None
            if r.type == "xref" and d["mn"] in ("cmp", "cpx", "cpy", "bit"):
                return None
        elif role == "pointer" and r.type == "pointer" and _h(d, "lo") == x:
            return None
    if role == "vector" and reads == {x, x + 1}:
        return None  # both bytes are loaded: the word is copied somewhere (to a jump vector)
    need = {
        "vector": "a `JMP ($X)` xref or probe transfer, a copy of the word, or loads of both its "
        "bytes",
        "state": "a compare on the cell, or a probe whose variants differ in it and ran "
        "different code",
        "pointer": "a pointer whose low byte is the cell, or a probe that used it as one",
    }
    return f"cell --role {role} needs {need[role]}"


DATA_TYPES = {
    "accessor", "copy", "sink", "pointer", "dispatch_table", "table_cand", "loop", "index_range",
}  # fmt: skip


def _data(p: dict[str, Any], cited: list[Record], w: World, sub: Any) -> str | None:
    s, e = parse_hex(p["start"]), parse_hex(p["end"])
    for r in cited:
        if r.type in DATA_TYPES:
            return None
        if r.type == "xref" and any(
            parse_hex(lo) < e and s < parse_hex(hi) for lo, hi in r.data["ranges"]
        ):
            return None
    return (
        "data needs an accessor, copy, sink, pointer, table, loop, index range or an xref "
        "into the range"
    )


def _kind(p: dict[str, Any], cited: list[Record], w: World, sub: Any) -> str | None:
    if any(r.type in ("sink", "role", "copy", "idiom_match", "xref") for r in cited):
        return None
    return "kind needs a sink, role, copy, idiom match or xref"


def _split(p: dict[str, Any], cited: list[Record], w: World, sub: Any) -> str | None:
    x = parse_hex(p["args"]["at"])
    for r in cited:
        d, t = r.data, r.type
        if t == "entry" and _h(d, "addr") == x:
            return None
        if t == "accessor" and _h(d, "start") == x:
            return None
        if t == "pointer" and (
            any(isinstance(wr, dict) and _h(wr, "target") == x for wr in d.get("writers", []))
            or x in [v for v in d.get("values", []) if isinstance(v, int)]
        ):
            return None
        if t == "copy" and x in (_h(d, "src"), _h(d, "src_end"), _h(d, "dst"), _h(d, "dst_end")):
            return None
        if t == "cand" and x in (_h(d, "start"), _h(d, "end")):
            return None
        if t == "xref" and _h(d, "base") == x:
            return None
        if t in ("table_cand", "dispatch_table") and _lists(d, "targets", x):
            return None
    return (
        "split needs an entry, accessor start, pointer target, copy end, candidate edge or "
        "xref base at the cut"
    )


def _merge(p: dict[str, Any], cited: list[Record], w: World, sub: Any) -> str | None:
    if sub is None:
        return "merge needs both objects"
    a_end, b = parse_hex(sub["end"]), parse_hex(sub["other_start"])
    for r in cited:
        sp = None
        if r.type == "accessor" or (r.type == "cand" and r.data.get("stride")):
            sp = _span(r.data)
        elif r.type == "copy":
            sp = _span(r.data, "src", "src_end")
        if sp and sp[0] < a_end and b < sp[1]:
            return None
    return "merge needs one accessor, copy or strided candidate that spans both objects"


def _extent(p: dict[str, Any], cited: list[Record], w: World, sub: Any) -> str | None:
    x = parse_hex(p["args"]["end"])
    for r in cited:
        d, t = r.data, r.type
        if t in ("loop", "index_range"):
            return None
        if t == "accessor" and x in (_h(d, "end"), _h(d, "start")):
            return None
        if t == "copy" and x in (_h(d, "src_end"), _h(d, "dst_end"), _h(d, "src")):
            return None
        if t == "cand" and _h(d, "end") == x:
            return None
        if t == "entry" and _h(d, "addr") == x and r.authority != "inferred":
            return None
        if t == "ins" and _h(d, "addr") == x and r.authority != "inferred":
            return None
    return (
        "extent needs a loop or index bound, an accessor, copy or candidate ending there, or "
        "a proven start there"
    )


def _stack(p: dict[str, Any], cited: list[Record], w: World, sub: Any) -> str | None:
    inside = {i.id for i in w.routine_ins(parse_hex(p["routine"]))}
    for r in cited:
        if r.type != "ins" or r.id not in inside:
            continue
        d = r.data
        op = d.get("op")
        on_stack = op is not None and d["mode"] in ("abs", "abx", "aby") and 0x100 <= op < 0x200
        if d["mn"] in STACK_OPS or on_stack:
            return None
    return "needs an instruction in the routine that pulls or adjusts the return address"


def _format(p: dict[str, Any], cited: list[Record], w: World, sub: Any) -> str | None:
    if any(r.type == "command_table" for r in cited):
        return None
    g = p["args"]["grammar"]
    handlers: set[int] = set()
    for cmd in (g.get("commands") or {}).values() if isinstance(g.get("commands"), dict) else []:
        if isinstance(cmd, dict) and isinstance(cmd.get("handler"), str):
            handlers.add(parse_hex(cmd["handler"]))
    have = {parse_hex(r.data["entry"]) for r in cited if r.type == "routine"}
    if handlers and handlers <= have:
        return None
    return "format needs the routine of each handler its grammar names, or a command table"


_RULES = {
    "code": _code,
    "target": _target,
    "cell": _cell,
    "data": _data,
    "kind": _kind,
    "split": _split,
    "merge": _merge,
    "extent": _extent,
    "no-return": _stack,
    "inline-args": _stack,
    "format": _format,
}

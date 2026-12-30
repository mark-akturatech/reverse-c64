"""Variable groups: the tasks of the variable pass.

Profiled cells are joined when they are 16-bit partners (`cell_profile.partner`) or used by
exactly the same non-empty set of routines (readers and writers): a score's digit cells, a
position's halves, a pointer pair are read together and named together. Cells with a KB name
(label tier `kb`) and the CPU port ($00/$01) are never renamed, and operand bytes of a rendered
instruction are named by its `smc__` label: none of them is in a group. A group is named by its
first cell (`cell:$XXXX`), members in address order. Facts only; no model.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.semantics import areas, system_cells
from rc64.store.records import Record


@dataclass(frozen=True)
class Group:
    gid: str  # `cell:$XXXX`, the first member
    cells: tuple[int, ...]

    @property
    def first(self) -> int:
        return self.cells[0]


CPU_PORT = {0x00, 0x01}  # the 6510's own port: a machine register, never a program variable


def kb_cells(facts: Facts) -> set[int]:
    """Cells never given to the namer: KB-named labels, the CPU port and the KB system cells the
    program uses as such (`system_cells`, named from the KB by `var_write.system_names`)."""
    kb = {parse_hex(r.data["addr"]) for r in facts.of("label") if r.data.get("tier") == "kb"}
    return kb | CPU_PORT | set(system_cells.system_cells(facts))


def profiles(facts: Facts) -> dict[int, Record]:
    """Cell -> its profile; a zero-page table the code only indexes has none of its own, so it
    gets its users and nothing else (run-hardening 5a.4): it has a name to be given too."""
    if "var_profiles" not in facts.memo:
        cells = {parse_hex(p.data["cell"]): p for p in facts.of("cell_profile")}
        facts.memo["var_profiles"] = _areas(facts, set(cells)) | _arrays(facts) | cells
    got: dict[int, Record] = facts.memo["var_profiles"]
    return got


def _arrays(facts: Facts) -> dict[int, Record]:
    from rc64.ai.data_groups import _code_spans, _owners, real_code  # noqa: PLC0415
    from rc64.render import bases  # noqa: PLC0415

    # (a label the pass has named is `for` its record: the table keeps its group)
    cells = {parse_hex(r.data["addr"]) for r in facts.of("label")
             if str(r.data["for"]).startswith(("cell", "v:"))}  # fmt: skip
    moved = bases.operands(facts)
    owners, spans = _owners(facts), _code_spans(facts)
    use: dict[int, dict[str, set[str]]] = {}
    for x in facts.of("xref"):
        d, site = x.data, parse_hex(x.data["site"])
        if d["mode"] not in ("zpx", "zpy", "abx", "aby") or site in moved:
            continue
        a = parse_hex(d["base"])
        if a < 0x100 and a in cells and real_code(spans, site):
            what = use.setdefault(a, {"readers": set(), "writers": set()})
            if d["kind"] != "write":
                what["readers"] |= owners.get(site, set())
            if d["kind"] != "read":
                what["writers"] |= owners.get(site, set())
    return {
        a: Record(f"label:{hx(a)}", "cell_profile", "inferred", {
            "cell": hx(a), "write_class": "table (every access is indexed)", "webs": [],
            **{k: sorted(v) for k, v in what.items()}})
        for a, what in use.items()
    }  # fmt: skip


def _areas(facts: Facts, cells: set[int]) -> dict[int, Record]:
    """A record of the users of each memory area outside the program (`semantics.areas`) whose
    first byte is no cell with a profile of its own."""
    from rc64.ai.data_groups import _owners  # noqa: PLC0415

    owners, kinds = _owners(facts), {x.data["site"]: x.data["kind"] for x in facts.of("xref")}
    objects = {parse_hex(o.data["start"]) for o in facts.of("object")}
    out: dict[int, Record] = {}
    for a in areas.read(facts):
        if a.start in cells or a.start in objects:
            continue
        use: dict[str, set[str]] = {"readers": set(), "writers": set()}
        for s in a.sites:
            kind = kinds.get(hx(s), "write") if facts.ins()[s]["mode"] != "imm" else "write"
            if kind != "write":
                use["readers"] |= owners.get(s, set())
            if kind != "read":
                use["writers"] |= owners.get(s, set())
        out[a.start] = Record(f"area:{hx(a.start)}", "cell_profile", "inferred", {
            "cell": hx(a.start), "write_class": "memory area", "webs": [], "area": True,
            **{k: sorted(v) for k, v in use.items()}})  # fmt: skip
    return out


def webs_of(d: dict[str, Any]) -> list[dict[str, Any]]:
    """A profile's lifetime webs as the variable pass names them: the instruction-level
    `site_webs`, or the routine-level `webs` of an older analysis."""
    return list(d.get("site_webs") or d.get("webs") or [])


def accessors(d: dict[str, Any]) -> frozenset[str]:
    return frozenset(d.get("readers", [])) | frozenset(d.get("writers", []))


def groups(facts: Facts) -> list[Group]:
    """Every variable group, in address order of its first cell (from the records alone)."""
    if "var_groups" not in facts.memo:
        facts.memo["var_groups"] = _groups(facts)
    return list(facts.memo["var_groups"])


def _groups(facts: Facts) -> list[Group]:
    from rc64.semantics.naming import inside_instruction  # noqa: PLC0415

    prof = profiles(facts)
    skip = kb_cells(facts) | {c for c in prof if inside_instruction(facts, c) is not None}
    cells = sorted(c for c in prof if c not in skip)
    parent = {c: c for c in cells}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def join(a: int, b: int) -> None:
        if a in parent and b in parent:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[max(ra, rb)] = min(ra, rb)

    for a, b in carry_links(facts):
        join(a, b)
    by_users: dict[frozenset[str], int] = {}
    for c in cells:
        d = prof[c].data
        part = (d.get("partner") or {}).get("cell")
        if part:
            join(c, parse_hex(part))
        users = accessors(d)
        if users and not d.get("area"):  # (an area is named by itself)
            if users in by_users:
                join(by_users[users], c)
            else:
                by_users[users] = c
    members: dict[int, list[int]] = {}
    for c in cells:
        members.setdefault(find(c), []).append(c)
    out = [Group(f"cell:{hx(min(m))}", tuple(sorted(m))) for m in members.values()]
    return sorted(out, key=lambda g: g.first)


CARRY_FLOW = {"lda", "ldx", "ldy", "sta", "stx", "sty", "tax", "tay", "txa", "tya", "inx", "dex",
              "iny", "dey", "and", "ora", "eor", "bit", "nop"}  # fmt: skip


def carry_links(facts: Facts) -> set[tuple[int, int]]:
    """Cells joined by a carry: an `ADC`/`SBC` result stored to one cell, then another add with
    that carry stored to the next (`cell_profile.partner` keeps one partner; a 24-bit value or a
    chain of three has more)."""
    ins = facts.ins()
    out: set[tuple[int, int]] = set()
    for b in facts.of("block"):
        added: int | None = None  # the cell the last add went to, its carry still live
        result = False  # A holds an add's result
        for a in b.data["ins"]:
            d = ins.get(parse_hex(a))
            if d is None:
                added, result = None, False
                continue
            mn = d["mn"]
            if mn in ("adc", "sbc"):
                result = True
                continue
            if mn == "sta" and d["mode"] in ("abs", "zp") and result:
                c = int(d.get("op") or 0)
                if added is not None and c != added:
                    out.add((added, c))
                added = c
                continue
            if mn not in CARRY_FLOW:
                added = None
            result = result and mn in ("sta", "stx", "sty", "nop")
    return out


def by_id(facts: Facts) -> dict[str, Group]:
    return {g.gid: g for g in groups(facts)}


def group_of(facts: Facts, target: str) -> Group:
    """The group named `cell:$XXXX`, or the group holding the cell `$XXXX` / `v:$XXXX`."""
    t = target.strip()
    for pre in ("cell:", "v:"):
        t = t.removeprefix(pre)
    try:
        a = parse_hex(t)
    except ValueError:
        raise KeyError(f"{target!r} is not a cell or group id") from None
    for g in groups(facts):
        if a in g.cells:
            return g
    raise KeyError(f"no variable group holds {hx(a)} (not a profiled cell, or a KB cell)")

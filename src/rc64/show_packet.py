"""The context packet of `rc64 show routine`.

After the listing: the profiled cells the routine reads and writes, its routine context, what
it was seen doing in the profile runs (`seen running`, `rc64.show_profile`), the arguments at
its own call sites and at its callers', its data neighbours, one-line callers and callees, the
other members of its shape family, the known algorithms it holds (`rc64.show_algorithms`) and
the open questions on it. Every line is a
fact record restated; where a question is handed to the AI (an ambiguous cell, a register
value that assumes an interrupt handler keeps it) the evidence prints with it. An empty
section prints `-`; nothing is cut for size.
"""

from __future__ import annotations

import bisect
from collections.abc import Iterable
from typing import Any

from rc64 import kbdata, show_algorithms, show_profile
from rc64.analyze.data import io_view
from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.store.records import Record
from rc64.store.workspace import Workspace, semantics_records

WRAP = 8  # addresses per printed line


def _wrap(items: list[str], lead: str, indent: str = ";       ") -> list[str]:
    """`items` after `lead`, `WRAP` to a line."""
    if not items:
        return [f"{lead}-"]
    out = []
    for i in range(0, len(items), WRAP):
        out.append((lead if i == 0 else indent) + " ".join(items[i : i + WRAP]))
    return out


def _ranges(rs: Iterable[list[str]]) -> list[str]:
    out = []
    for lo, hi in rs:
        a, b = parse_hex(lo), parse_hex(hi)
        out.append(hx(a) if b - a <= 1 else f"{hx(a)}-{hx(b - 1)}")
    return out


def section(name: str, body: list[str]) -> list[str]:
    return [f";   --- {name}", *body] if body else [f";   --- {name}  -"]


class Packet:
    """The facts the packet reads, indexed once per `show`."""

    def __init__(self, ws: Workspace, facts: Facts) -> None:
        self.ws = ws
        self.facts = facts
        self.labels = facts.labels()
        self.routines = {r.id: r for r in facts.of("routine")}
        self.blocks = {b.data["start"]: b.data for b in facts.of("block")}
        self.context = {c.data["routine"]: c for c in facts.of("routine_context")}
        self.profiles = {parse_hex(p.data["cell"]): p for p in facts.of("cell_profile")}
        self.args = facts.of("call_arg")
        self.sem = semantics_records(facts.semantics)
        self.owner: dict[int, set[str]] = {}
        for rid, r in self.routines.items():
            for b in r.data["blocks"]:
                for a in self.blocks.get(b, {}).get("ins", []):
                    self.owner.setdefault(parse_hex(a), set()).add(rid)
        # a shared tail is owned by no routine: the routines that reach it share it
        self.sharer: dict[int, set[str]] = {}
        for rid, r in self.routines.items():
            for b in r.data.get("shared", []):
                for a in self.blocks.get(b, {}).get("ins", []):
                    self.sharer.setdefault(parse_hex(a), set()).add(rid)

    def name(self, a: int | str) -> str:
        n = parse_hex(a) if isinstance(a, str) else a
        return self.labels.get(n, hx(n))

    def cell_name(self, a: int) -> str:
        """`$00FB zp_fb`, or `$00FC` alone when it has no label."""
        return hx(a) + (f" {self.labels[a]}" if a in self.labels else "")

    def owners(self, a: int) -> list[str]:
        """The routines whose blocks hold the instruction, else whose ranges hold it."""
        got = self.owner.get(a)
        if got:
            return sorted(got)
        return sorted(
            rid
            for rid, r in self.routines.items()
            if any(parse_hex(s) <= a < parse_hex(e) for s, e in r.data["ranges"])
        )

    def rname(self, rid: str) -> str:
        r = self.routines.get(rid)
        return self.name(r.data["entry"]) if r is not None else rid

    def mine(self, rid: str) -> set[int]:
        return {
            parse_hex(a)
            for b in self.routines[rid].data["blocks"]
            for a in self.blocks.get(b, {}).get("ins", [])
        }

    def one_line(self, rid: str) -> str:
        """D7: name, id, signature, phase and side, and a semantics purpose."""
        r = self.routines.get(rid)
        if r is None:
            return rid
        d = r.data
        c = self.context.get(rid)
        where = f"  {c.data['phase']} {c.data['side']}" if c is not None else ""
        purpose = (self.sem.get(rid) or {}).get("purpose") if isinstance(self.sem, dict) else None
        return (
            f"{self.rname(rid)}  {rid}  in {','.join(d['inputs']) or '-'}"
            f" out {','.join(d['outputs']) or '-'}{where}" + (f'  "{purpose}"' if purpose else "")
        )


# ---- cells ------------------------------------------------------------------------------


def _in(rs: list[list[str]], a: int) -> bool:
    return any(parse_hex(lo) <= a < parse_hex(hi) for lo, hi in rs)


def _shape(name: str, s: dict[str, Any]) -> str:
    n = len(s.get("sites", []))
    return f"{name}({s.get('rule')}, {n} site{'s' if n != 1 else ''})"


def cell_line(pk: Packet, p: Record, rw: str) -> list[str]:
    """D4: one cell's profile, then each open reading with its candidates."""
    d = p.data
    cell = parse_hex(d["cell"])
    shapes = d.get("shapes", {})
    parts = [pk.cell_name(cell), rw, d["write_class"]]
    parts.append("shapes " + (" ".join(_shape(k, v) for k, v in shapes.items()) or "-"))
    if d.get("stores"):
        parts.append("stores " + ",".join(d["stores"]))
    if d.get("unknown_stores"):
        parts.append(f"unknown stores {len(d['unknown_stores'])}")
    if d.get("steps"):
        parts.append("steps " + ",".join(d["steps"]))
    if d.get("compares"):
        parts.append("compares " + ",".join(d["compares"]))
    if d.get("tests"):
        parts.append(f"tests {len(d['tests'])}")
    if d.get("masks"):
        parts.append("masks " + ",".join(d["masks"]))
    if d.get("indexes"):
        parts.append("indexes " + ",".join(pk.name(b) for b in d["indexes"]))
    if d.get("copied_to"):
        parts.append("copied to " + ",".join(d["copied_to"]))
    if d.get("partner"):
        pt = d["partner"]
        parts.append(f"partner {pt['cell']} {pt['half']} {pt['basis']}")
    parts.append(f"readers {len(d['readers'])} writers {len(d['writers'])}")
    webs = d["webs"]
    if webs and webs[0].get("all"):
        parts.append("web all its readers and writers")
    else:
        parts.append(
            "webs "
            + "; ".join(
                ("local " if w["local"] else "") + ",".join(pk.rname(x) for x in w["routines"])
                for w in webs
            )
        )
    out = [";     " + "  ".join(parts)]
    for q in d.get("open", []):
        out += _open(pk, d, q)
    return out


def _open(pk: Packet, d: dict[str, Any], q: dict[str, Any]) -> list[str]:
    """An open reading (handed to the AI) with all of its evidence."""
    kind = q["q"]
    if kind == "shapes":
        out = [f";       open: which reading holds: {', '.join(q['shapes'])}"]
        for s in q["shapes"]:
            sh = d.get("shapes", {}).get(s, {})
            extra = f" {sh['pointer']}" if "pointer" in sh else ""
            out += _wrap(sh.get("sites", []), f";         {s} {sh.get('rule')}{extra} at ")
        return out
    if kind == "unknown_store":
        out = [f";       open: a {q['shape']} but for stores of unknown value"]
        out += _wrap(q.get("sites", []), ";         unknown stores at ")
        for v, sites in d.get("stores", {}).items():
            out += _wrap(sites, f";         stores {v} at ")
        out += _wrap(d.get("tests", []), ";         tests at ")
        return out
    rest = "  ".join(f"{k} {v}" for k, v in q.items() if k != "q")
    return [f";       open: {kind}  {rest}".rstrip()]


def cells(pk: Packet, rid: str) -> list[str]:
    c = pk.context.get(rid)
    if c is None:
        return section("cells", [])
    reads, writes = c.data["reads"], c.data["writes"]
    body: list[str] = []
    for cell in sorted(pk.profiles):
        r, w = _in(reads, cell), _in(writes, cell)
        if r or w:
            body += cell_line(pk, pk.profiles[cell], ("r" if r else "") + ("w" if w else ""))
    return section("cells", body)


def context(pk: Packet, rid: str) -> list[str]:
    c = pk.context.get(rid)
    if c is None:
        return section("context", [])
    d = c.data
    body = _wrap(_ranges(d["reads"]), ";     reads ")
    body += _wrap(_ranges(d["writes"]), ";     writes ")
    body.append(
        f";     side {d['side']}"
        + (f"  handlers {', '.join(d['handlers'])}" if d.get("handlers") else "")
    )
    for side, m in sorted((d.get("maybe") or {}).items()):
        body.append(
            f";     maybe also {side}: {m['site']} may jump to {m['target']} ({m['why']}), "
            f"via {' > '.join(m['via'])}"
        )
    why = d.get("why") or {}
    body.append(
        f";     phase {d['phase']}"
        + (f" ({', '.join(f'{k} {v}' for k, v in why.items())})" if why else "")
    )
    for s in d.get("states", []):
        vals = s["values"]
        shown = "all" if vals == "all" else ",".join(str(v) for v in vals)
        body.append(f";     state {s['machine']}  {s['key']} of {s['variable']}: {shown}")
    return section("context", body)


# ---- calls ------------------------------------------------------------------------------


def arg_lines(pk: Packet, c: Record, lead: str) -> list[str]:
    """D5: one `call_arg`: inputs, the values under an assumption and what it assumes, the
    reads the callee makes with their addresses, the words and what they reach."""
    d = c.data
    ins = "  ".join(f"{k}={v}" for k, v in d.get("inputs", {}).items()) or "no inputs"
    flags = "".join(f"  {k}" for k in ("capped", "partial") if d.get(k))
    out = [f"{lead}  {ins}  [{c.authority}]{flags}"]
    if d.get("written"):
        a = d.get("assumes", {})
        w = "  ".join(f"{k}={v}" for k, v in d["written"].items())
        out.append(
            f";       written {w}  if {', '.join(a.get('handlers', [])) or 'interrupts'}"
            f" keep {','.join(a.get('interrupts_keep', []))}"
            + (f"  (bytes as loaded: {','.join(a['as_loaded'])})" if a.get("as_loaded") else "")
        )
    sel = []
    for s in d.get("selects", []):
        at = ",".join(s["addresses"]) if "addresses" in s else str(s.get("count"))
        sel.append(f"{s['site']} {s['mode']} {s['base']}: {at}")
    if sel:
        out.append(";       selects " + "; ".join(sel))
    for r in d.get("reaches", []):
        text = f' "{r["text"]}"' if "text" in r else ""
        out.append(f";       reaches {r['word']} {r['object']} {r['kind']}{text}")
    if d.get("words_unknown"):
        out.append(f";       words unknown {d['words_unknown']}")
    return out


def calls(pk: Packet, rid: str, mine: set[int]) -> list[str]:
    body: list[str] = []
    for c in sorted(pk.args, key=lambda c: parse_hex(c.data["site"])):
        if parse_hex(c.data["site"]) in mine:
            body += arg_lines(pk, c, f";     {c.data['site']} -> {pk.rname(c.data['callee'])}")
    return section("calls", body)


def caller_text(pk: Packet, site: str) -> str:
    owners = pk.owners(parse_hex(site))
    if owners:
        return f"{site} in {', '.join(pk.rname(o) for o in owners)}"
    sharers = sorted(pk.sharer.get(parse_hex(site), ()))
    if not sharers:
        return f"{site} in no routine"
    more = f" and {len(sharers) - 3} more" if len(sharers) > 3 else ""
    return f"{site} in code shared by {', '.join(pk.rname(o) for o in sharers[:3])}{more}"


def called_with(pk: Packet, rid: str) -> list[str]:
    body: list[str] = []
    for c in sorted(pk.args, key=lambda c: parse_hex(c.data["site"])):
        if c.data["callee"] == rid:
            body += arg_lines(pk, c, f";     {caller_text(pk, c.data['site'])}")
    return section("called with", body)


# ---- data neighbours --------------------------------------------------------------------


def _size_evidence(pk: Packet, o: Record, acc: list[Record]) -> str:
    s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"])
    got = sorted({a.data["size_evidence"] for a in acc if s <= parse_hex(a.data["start"]) < e})
    if got:
        return ",".join(got)
    b = o.data.get("bounds", {})
    return f"bounds {b.get('start', {}).get('basis')}/{b.get('end', {}).get('basis')}"


def data_neighbours(pk: Packet, rid: str) -> list[str]:
    """D6: per data object the routine's own bounded xrefs touch, every other routine that
    touches it, with what it does there."""
    objs = sorted(
        (o for o in pk.facts.of("object") if o.data["class"] == "data"),
        key=lambda o: parse_hex(o.data["start"]),
    )
    objs = [o for o in objs if o.data.get("kind") != "variable"]
    starts = [parse_hex(o.data["start"]) for o in objs]
    users: dict[str, dict[str, set[str]]] = {}
    for x in pk.facts.of("xref"):
        xd = x.data
        if not xd.get("bounded") or xd["mode"] in ("imm", "rel"):
            continue
        owners = pk.owner.get(parse_hex(xd["site"]), set())
        if not owners:
            continue
        kind = "reads" if xd["kind"] == "read" else "writes"
        for lo, hi in xd["ranges"]:
            a, b = parse_hex(lo), parse_hex(hi)
            if xd.get("io") == "yes" and io_view.in_io(a):
                continue  # the chips, not the bytes beneath them (`chip_neighbours`)
            i = max(0, bisect.bisect_right(starts, a) - 1)
            while i < len(objs) and starts[i] < b:
                if parse_hex(objs[i].data["end"]) > a:
                    at = users.setdefault(objs[i].id, {})
                    for r in owners:
                        at.setdefault(r, set()).add(kind)
                i += 1
    byid = {o.id: o for o in objs}
    acc = pk.facts.of("accessor")
    body: list[str] = []
    for oid in sorted(users, key=lambda k: parse_hex(byid[k].data["start"])):
        if rid not in users[oid]:
            continue
        o = byid[oid]
        own = "+".join(sorted(users[oid][rid]))
        body.append(
            f";     {oid} {pk.name(o.data['start'])}  {o.data.get('kind') or 'bytes'}"
            f"  size {_size_evidence(pk, o, acc)}  (this routine {own})"
        )
        others = sorted(r for r in users[oid] if r != rid)
        for r in others:
            body.append(f";       {'+'.join(sorted(users[oid][r])):12} {pk.one_line(r)}")
        if not others:
            body.append(";       no other routine")
    return section("data neighbours", body)


def chip_neighbours(pk: Packet, rid: str) -> list[str]:
    """Per chip register this routine reaches, the other routines that reach it and how: by id and
    side alone, so a neighbour's new name does not change the packet. An index nobody knows counts
    for the register the operand names. No section when none is shared."""
    users: dict[int, dict[str, set[str]]] = {}
    for x in pk.facts.of("xref"):
        xd = x.data
        if not io_view.chip_site(xd) or not xd.get("bounded") or xd["mode"] in ("imm", "rel"):
            continue
        kind = "reads" if xd["kind"] == "read" else "writes"
        spans = xd["ranges"]
        if xd.get("index") and xd.get("index_value") == "?":
            spans = [[xd["base"], hx(parse_hex(xd["base"]) + 1)]]  # (the one it names, not a page)
        for lo, hi in spans:
            for a in range(parse_hex(lo), parse_hex(hi)):
                if io_view.in_io(a) and a in kbdata.symbols():
                    for r in pk.owner.get(parse_hex(xd["site"]), set()):
                        users.setdefault(a, {}).setdefault(r, set()).add(kind)
    body = []
    for a, by in sorted(users.items()):
        others = [r for r in sorted(by) if r != rid]
        if rid not in by or not others:
            continue
        said = []
        for r in others:
            c = pk.context.get(r)
            side = f" ({c.data['side']})" if c is not None else ""
            said.append(f"{r} {'+'.join(sorted(by[r]))}{side}")
        body.append(f";     {hx(a)} {kbdata.symbols()[a]}: {', '.join(said)}")
    return section("chip registers others use", body) if body else []


# ---- related routines -------------------------------------------------------------------


def related(pk: Packet, rid: str, callers: list[str]) -> list[str]:
    d = pk.routines[rid].data
    out = section("callers", [f";     {pk.one_line(c)}" for c in callers])
    callees = [f"r:{c}" for c in dict.fromkeys([*d["calls"], *d["tail_calls"]])]
    out += section("callees", [f";     {pk.one_line(c)}" for c in callees])
    fam = next((f for f in pk.facts.of("shape_family") if rid in f.data["members"]), None)
    body = []
    if fam is not None:
        body = [f";     {pk.one_line(m)}" for m in fam.data["members"] if m != rid]
        body.insert(0, f";     family {fam.data['hash']}, {len(fam.data['members'])} members")
    out += section("same shape", body)
    return out


def known_algorithms(pk: Packet, rid: str) -> list[str]:
    d = pk.routines[rid].data
    callees = [f"r:{c}" for c in dict.fromkeys([*d["calls"], *d["tail_calls"]])]
    return show_algorithms.section(pk.facts, rid, callees, pk.name)


def questions(pk: Packet, rid: str) -> list[str]:
    d = pk.routines[rid].data
    qs = [
        q
        for q in pk.ws.read_unknowns()
        if q.get("where", "").split(":")[0] == d["entry"]
        or q.get("where") in d["blocks"]
        or rid in q.get("id", "")
    ]
    body = [f";     {q['kind']} at {q['where']}: {q['why']}  (settle: {q['settle']})" for q in qs]
    return section("open questions", body)


def packet(ws: Workspace, facts: Facts, rid: str, callers: list[str]) -> list[str]:
    """The packet sections after the listing, in their fixed order."""
    pk = Packet(ws, facts)
    mine = pk.mine(rid)
    return [
        *cells(pk, rid),
        *context(pk, rid),
        *show_profile.seen_running(facts, rid),
        *calls(pk, rid, mine),
        *called_with(pk, rid),
        *data_neighbours(pk, rid),
        *chip_neighbours(pk, rid),
        *related(pk, rid, callers),
        *known_algorithms(pk, rid),
        *questions(pk, rid),
    ]

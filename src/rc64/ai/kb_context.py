"""The KB context builder: from a work item's facts and a profile to the KB text a model is sent.

    ctx = build(view, Scope.routine("r:$0810"), "routine_purpose", kb)

`build` is deterministic and read-only: it selects KB entries from what the instructions in
scope do (addresses read and written, ROM calls, vector writes, raster waits, illegal opcodes,
fact records that fire topic triggers), renders each at a fixed depth and returns the block,
the selection `(entry id, depth)`, the SHA-256 of each entry's sent text, the core sheet's hash
and a trace of why each entry is there. An AI plugin puts the selection in its packet hash and
keeps the entry hashes with the answer; `changed_since` names the entries whose text moved.
It writes nothing and calls no model.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field, replace
from typing import Any

from rc64.analyze.data.memory_roles import fold_io
from rc64.analyze.util import parse_hex
from rc64.kb import core
from rc64.kb.store import KB, KBError

from .kbctx import block, depth, profiles, triggers
from .kbctx.block import Entry
from .kbctx.normalise import FactsView, Found, Index, Touch, Use, lookup, resolve, section

VERSION = 1
Selection = tuple[tuple[str, str], ...]
_HEX = re.compile(r"\$([0-9A-F]{4})")


@dataclass(frozen=True)
class Scope:
    """What the context is for: a routine, a data object, a group of both, the whole program,
    or a claim (cited fact ids plus the addresses the claim names)."""

    kind: str
    ids: tuple[str, ...] = ()
    addrs: tuple[int, ...] = ()

    @staticmethod
    def routine(rid: str) -> Scope:
        return Scope("routine", (rid,))

    @staticmethod
    def object(oid: str) -> Scope:
        return Scope("object", (oid,))

    @staticmethod
    def group(ids: list[str] | tuple[str, ...]) -> Scope:
        return Scope("group", tuple(sorted(ids)))

    @staticmethod
    def program() -> Scope:
        return Scope("program")

    @staticmethod
    def claim(fact_ids: list[str] | tuple[str, ...], addrs: list[int] | tuple[int, ...]) -> Scope:
        return Scope("claim", tuple(sorted(fact_ids)), tuple(sorted(addrs)))


@dataclass(frozen=True)
class KbContext:
    block: str
    selection: Selection
    hashes: dict[str, str] = field(default_factory=dict)
    core_sha: str = ""
    version: int = VERSION
    trace: dict[str, list[str]] = field(default_factory=dict)

    def changed_since(self, hashes: dict[str, str]) -> list[str]:
        """Entries whose sent text differs from an earlier answer's (new entries included)."""
        return sorted(k for k, v in self.hashes.items() if hashes.get(k) != v)

    def to_json(self) -> str:
        return json.dumps(
            {
                "version": self.version,
                "core_sha": self.core_sha,
                "selection": [list(s) for s in self.selection],
                "hashes": self.hashes,
                "block": self.block,
                "trace": self.trace,
            },
            indent=1,
            sort_keys=True,
        )


_INDEX: list[Any] = [None, None]  # the last view and its index (the builder runs per routine)


def index_of(view: FactsView) -> Index:
    memo = getattr(view, "memo", None)
    if memo is not None:  # (loaded facts: the index is made from their records alone)
        if "kb_index" not in memo:
            memo["kb_index"] = Index(view)
        return memo["kb_index"]  # type: ignore[no-any-return]
    if _INDEX[0] is not view:
        _INDEX[0], _INDEX[1] = view, Index(view)
    return _INDEX[1]  # type: ignore[no-any-return]


def _object_sites(ix: Index, oid: str) -> list[int]:
    obj = next((r for r in ix.view.of("object") if r.id == oid), None)
    if obj is None:
        raise ValueError(f"no object {oid}")
    lo, hi = parse_hex(obj.data["start"]), parse_hex(obj.data["end"])
    sites = {
        s
        for s, x in ix.xref.items()
        if x.get("bounded") and any(parse_hex(a) < hi and lo < parse_hex(b) for a, b in x["ranges"])
    }
    # the instructions that say what it is (a sprite shape's pointer stores)
    for r in ix.view.of("sink"):
        if parse_hex(r.data["start"]) < hi and lo < parse_hex(r.data["end"]):
            for sup in r.supports:
                if sup.startswith("xref:$"):
                    sites.add(parse_hex(sup[5:]))
    return sorted(sites)


def sites_of(ix: Index, scope: Scope) -> list[int]:
    """The instructions in scope: the only sources of address, value, timing and opcode
    triggers."""
    if scope.kind == "program":
        return sorted({parse_hex(a) for b in ix.blocks.values() for a in b["ins"]})
    out: set[int] = set()
    for i in scope.ids:
        if scope.kind == "claim":
            if i in ix.routines:
                out.update(ix.routine_sites(i))
            out.update(a for a in (int(m, 16) for m in _HEX.findall(i)) if a in ix.ins)
        elif i.startswith("r:"):
            if i not in ix.routines:
                raise ValueError(f"no routine {i}")
            out.update(ix.routine_sites(i))
        else:
            out.update(_object_sites(ix, i))
    return sorted(out)


def _topic_lines(kb: KB, mnemonic: str) -> list[str]:
    """Items of the illegal-opcodes topic that name the mnemonic."""
    row = kb.db.execute("SELECT doc FROM topic WHERE id='illegal-opcodes'").fetchone()
    if row is None:
        return []
    t = json.loads(row[0])
    word = re.compile(rf"\b{re.escape(mnemonic)}\b", re.I)
    out = []
    for f in ("how_it_works", "gotchas", "re_signals", "variants"):
        for x in t.get(f) or []:
            text = x.get("text") if isinstance(x, dict) else x
            if isinstance(text, str) and word.search(text):
                out.append(" ".join(text.split()))
    return out


def _address_depth(e: Entry, p: profiles.Profile, covered: frozenset[str]) -> tuple[str, list[str]]:
    base, why = depth.base(e.record, e.id, covered)
    if base != "full":
        return base, why
    if any(u.access == "named" for u in e.uses):
        return "full", [*why, "full: the claim names it"]
    got, more = depth.by_use(e.record, e.uses)
    why = [*why, *more]
    called = any(u.access in ("call", "jump") for u in e.uses)
    if p.full_when == "base":
        return "full", [*why, "full: base depth (debug)"]
    if p.full_when == "never" and got == "full":
        return "card", [*why, f"card: the ceiling of {p.name}"]
    if p.full_when == "vic_layout":
        if e.id in profiles.VIC_LAYOUT:
            return "full", [*why, "full: a VIC layout register"]
        return "card", [*why, f"card: the ceiling of {p.name}"]
    if p.full_when == "written_chip" and got == "full" and not called:
        written = any("write" in u.tags() and (u.decoded or u.values) for u in e.uses)
        if not (e.section == "registers" and written and e.record.get("bits_write")):
            return "card", [*why, f"card: {p.name} sends only written chip registers in full"]
    return got, why


def build(
    view: FactsView,
    scope: Scope,
    profile: str,
    kb: KB,
    floor: Selection | None = None,
    with_core: bool = True,
) -> KbContext:
    """`with_core`: the call also carries the core sheet, so the entries it covers in full are
    left out; without it (a routine packet, ai-routines) they are sent like any other."""
    p = profiles.get(profile)
    ix = index_of(view)
    sites = sites_of(ix, scope)
    try:
        man = core.manifest(kb.root)
        covered = frozenset(e["id"] for e in man["entries"] if e["coverage"] == "full")
        core_sha = str(man["sha256"])
    except (KBError, OSError):
        covered, core_sha = frozenset(), ""
    if not with_core:
        covered, core_sha = frozenset(), ""
    trace: dict[str, list[str]] = {}
    entries: dict[str, Entry] = {}
    touched: list[Touch] = []
    unbounded = 0
    waits = triggers.raster_waits(ix)
    timed = triggers.timed_handlers(ix)
    replaced = triggers.irq_replaced(ix)

    def add(f: Found, why: str) -> None:
        reason = triggers.suppressed(ix, f, replaced)
        if reason:
            if reason not in trace.setdefault(f.id, []):
                trace[f.id].append(reason)
            return
        e = entries.setdefault(
            f.id, Entry(f.id, "addr", section(f.space, f.record), f.record, f.space)
        )
        e.uses.append(f.use)
        e.why.append(why)

    for s in sites:
        founds, unb, touches = resolve(ix, kb, s)
        unbounded += unb
        touched += touches
        for f in founds:
            use = f.use
            if s in waits or (s in timed and "write" in use.tags() and f.space == "c64"):
                use = replace(use, timing=True)
                f = Found(f.space, f.record, use)
            if p.addresses == "written" and "write" not in use.tags():
                continue
            if p.addresses != "none":
                add(f, use.text() + (" [raster wait]" if s in waits else ""))
            if p.vectors:
                target = triggers.vector_target(kb, f)
                if target is not None:
                    add(target, f"power-on target of the vector written at ${s:04X}")
        if p.rom:
            for f in triggers.rom_entry(ix, kb, s):
                add(f, f.use.text() + (f" (+${f.use.offset:02X})" if f.use.offset else ""))
    for a in scope.addrs:  # the addresses a claim names
        a = fold_io(a)[0] if 0xD000 <= a < 0xE000 else a
        got = lookup(kb, "c64", a, a)
        if got is not None:
            add(Found("c64", got[0], Use(site=0, access="named", addr=a, hi=a)), f"named ${a:04X}")
    for eid, _d in floor or ():  # what the worker saw
        space, _, key = eid.partition(":")
        if eid in entries or space not in kb.spaces():
            continue
        lo, _, hi = key.partition("-")
        try:
            got = lookup(kb, space, int(lo, 16), int(hi or lo, 16))
        except ValueError:
            continue
        if got is not None and got[0]["key"] == key:
            e = Entry(eid, "addr", section(space, got[0]), got[0], space)
            e.why.append("in the worker's selection")
            entries[eid] = e
    illegal = triggers.illegal(ix, kb, sites)
    classes: dict[str, list[int]] = {}
    for _byte, (row, where) in sorted(illegal.items()):
        cls = triggers.opcode_class(row) or ""
        classes.setdefault(cls, []).extend(where)
        if cls == "unstable":
            classes.setdefault("illegal", []).extend(where)
    for s in sites:
        if s in ix.ins:
            classes.setdefault(ix.ins[s]["mn"], []).append(s)
    if p.opcodes:
        for byte, (row, where) in sorted(illegal.items()):
            e = Entry(f"opcode:{byte:02X}", "opcode", "opcodes", row)
            e.extra = _topic_lines(kb, row["mnemonic"])
            e.why = [f"{row['mnemonic']} at " + ", ".join(f"${s:04X}" for s in where)]
            entries[e.id] = e
    if p.banking:
        rows = {
            int(r["port"][1:], 2): r
            for r in triggers.table(kb, "memory_config")["rows"]
            if (r["game"], r["exrom"]) == (1, 1)
        }
        for pat, where in sorted(triggers.banking_rows(ix, sites).items()):
            if pat in rows:
                e = Entry(f"banking:%{pat:03b}", "banking", "banking", rows[pat])
                e.why = ["$01 holds it at " + ", ".join(f"${s:04X}" for s in sorted(where))]
                entries[e.id] = e
    dormant: list[str] = []
    if p.topics:
        picked, dormant = triggers.topics(ix, kb, sites, scope.kind == "program", touched, classes)
        for t, why in picked:
            entries[f"topic:{t['id']}"] = Entry(f"topic:{t['id']}", "topic", "topics", t, why=why)

    floor_depth = dict(floor or ())
    texts: list[tuple[Entry, str]] = []
    selection: list[tuple[int, str, str]] = []
    hashes: dict[str, str] = {}
    for eid in sorted(entries):
        e = entries[eid]
        if e.kind == "addr":
            d, why = _address_depth(e, p, covered)
            if eid in floor_depth and depth.ORDER.get(floor_depth[eid], 0) > depth.ORDER[d]:
                d, why = floor_depth[eid], [*why, f"{floor_depth[eid]}: the worker's depth"]
            text = "" if d == "omit" else block.address(e, d, p.both_tables)
        elif e.kind == "topic":
            part = p.topics or "summary"
            d, why = ("full" if part == "how_it_works" else "card"), [f"topic {part}"]
            text = block.topic(e, part)
        else:
            d, why = "full", []
            text = block.opcode(e) if e.kind == "opcode" else block.banking(e)
        texts.append((e, text))
        selection.append((block.ORDER[e.section], eid, d))
        hashes[eid] = hashlib.sha256(text.encode()).hexdigest()
        trace.setdefault(eid, []).extend([*dict.fromkeys(e.why), *why])
    text = block.assemble(texts)
    note = [f"{len(sites)} instructions in scope", f"block: {len(text)} characters"]
    if unbounded:
        note.append(f"unbounded accesses: {unbounded}")
    loops = dict.fromkeys(triggers.delay_loops(ix, set(sites)))
    note += [f"cycle-counted loop at ${h:04X}" for h in loops]
    trace["_scope"] = note
    if dormant:
        trace["_dormant"] = sorted(set(dormant))
    return KbContext(
        block=text,
        selection=tuple((i, d) for _, i, d in sorted(selection)),
        hashes=hashes,
        core_sha=core_sha,
        trace={k: trace[k] for k in sorted(trace)},
    )

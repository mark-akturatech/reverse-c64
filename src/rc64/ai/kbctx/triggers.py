"""What fires besides a plain memory access: ROM entry points, vector targets, raster waits,
illegal opcodes, the banking configurations in use, the `rom_dependent` suppression and topics.

A topic is pushed only on two different entries of its `triggers` list, fired by different fact
records, at least one of them `strong` (two weak signs push nothing: on a whole program they
fired two dozen effect topics); or on one `strong` record trigger alone (a pass has already
established the concept: one strong address or opcode trigger is never enough). A `pull_only`
topic is never pushed, and an address record's `topics` link is never a trigger.
"""

from __future__ import annotations

import json
import re
from typing import Any

from rc64.analyze.data.memory_roles import fold_io
from rc64.analyze.state import banking
from rc64.analyze.util import parse_hex
from rc64.kb.store import KB
from rc64.store.records import Record

from .normalise import Found, Index, Rec, Use, lookup, section

AREA_MIN = 0x1000  # a record this wide is a memory area, not a routine
WALK_MAX = 32  # addresses: the most an indexed access may span and still name registers
RASTER = (0xD011, 0xD012)
COMPARES = ("cmp", "cpx", "cpy", "bit")
IRQ_EXITS = (0xEA31, 0xEA7E, 0xEA81)
IRQ_CELLS = (0x0314, 0x0315, 0xFFFE, 0xFFFF)
_ADDR = re.compile(r"^(?:r:)?\$([0-9A-F]{4})$")


def _size(rec: Rec) -> int:
    a, _, b = str(rec["key"]).partition("-")
    return int(b or a, 16) - int(a, 16)


def rom_entry(ix: Index, kb: KB, site: int) -> list[Found]:
    """The ROM routine an external call or jump at `site` enters."""
    out = []
    for e in ix.external.get(site, []):
        dst = parse_hex(e.data["dst"])
        space = "1541" if ix.in_drive(site) else "c64"
        got = lookup(kb, space, dst, dst)
        if got is None or _size(got[0]) >= AREA_MIN:
            continue
        use = Use(
            site=site,
            access="call" if e.data["kind"] == "call" else "jump",
            addr=dst,
            offset=got[1],
            in_irq=site in ix.irq_sites,
            banked_out=7 not in ix.patterns(site),
        )
        out.append(Found(space, got[0], use))
    return out


def vector_target(kb: KB, found: Found) -> Found | None:
    """The ROM routine a written vector points to after power-on."""
    if section(found.space, found.record) != "vectors" or "write" not in found.use.tags():
        return None
    default = found.record.get("default") or {}
    m = re.match(r"\$([0-9A-F]{4})\b", str(default.get("power_on") or default.get("kernal") or ""))
    if not m:
        return None
    target = int(m.group(1), 16)
    got = lookup(kb, "c64", target, target)
    if got is None or _size(got[0]) >= AREA_MIN:
        return None
    return Found("c64", got[0], Use(site=found.use.site, access="vector", addr=target))


def raster_waits(ix: Index) -> set[int]:
    """Instructions that read the raster inside a loop that compares and branches back."""
    out: set[int] = set()
    for r in ix.view.of("loop"):
        sites = [
            parse_hex(a)
            for b in r.data["blocks"]
            for a in (ix.blocks.get(parse_hex(b)) or {"ins": []})["ins"]
        ]
        reads = [
            s
            for s in sites
            if s in ix.xref
            and ix.xref[s]["kind"] in ("read", "modify")
            and ix.xref[s].get("bounded")
            and any(fold_io(parse_hex(lo))[0] in RASTER for lo, _ in ix.xref[s]["ranges"])
        ]
        if reads and any(ix.ins[s]["mn"] in COMPARES for s in sites if s in ix.ins):
            out.update(reads)
    return out


def timed_handlers(ix: Index) -> set[int]:
    """Instructions of handlers whose raster line the interrupt model knows (store at cycle)."""
    out: set[int] = set()
    for r in ix.view.of("irq_chain"):
        for row in r.data.get("schedule", []):
            if row.get("lines") and not row.get("line_unknown"):
                out.update(ix.routine_sites(f"r:{row['handler']}"))
    return out


def delay_loops(ix: Index, sites: set[int]) -> list[int]:
    """Headers of loops in scope with no memory access: cycle-counted delays."""
    out = []
    for r in ix.view.of("loop"):
        body = [
            parse_hex(a)
            for b in r.data["blocks"]
            for a in (ix.blocks.get(parse_hex(b)) or {"ins": []})["ins"]
        ]
        if body and set(body) <= sites and not any(s in ix.xref for s in body):
            out.append(parse_hex(r.data["header"]))
    return sorted(out)


def table(kb: KB, name: str) -> Any:
    """A table of the KB the builder was given (not the one the analysis reads)."""
    cache: dict[str, Any] = kb.__dict__.setdefault("_ctx_tables", {})
    if name not in cache:
        cache[name] = json.loads((kb.root / "tables" / f"{name}.json").read_text())
    return cache[name]


def opcode_rows(kb: KB) -> dict[int, Rec]:
    return {int(o["opcode"][1:], 16): o for o in table(kb, "opcodes")["opcodes"]}


def opcode_class(row: Rec) -> str | None:
    if row.get("jam"):
        return "jam"
    if row.get("documented"):
        return None
    return "illegal" if row.get("stable") else "unstable"


def illegal(ix: Index, kb: KB, sites: list[int]) -> dict[int, tuple[Rec, list[int]]]:
    """opcode byte -> (its table row, the sites in scope), for undocumented opcodes."""
    rows = opcode_rows(kb)
    by_shape: dict[tuple[str, str], int] = {}
    for b, r in sorted(rows.items()):  # with no image to read: the documented opcode of a shape
        key = (r["mnemonic"], r["mode"])
        if key not in by_shape or (r.get("documented") and not rows[by_shape[key]]["documented"]):
            by_shape[key] = b
    image = getattr(ix.view, "image", None)
    out: dict[int, tuple[Rec, list[int]]] = {}
    for s in sites:
        d = ix.ins.get(s)
        if d is None or s in ix.guessed:  # bytes only guessed to be code prove no opcode
            continue
        byte = image.read(s) if image is not None else by_shape.get((d["mn"], d["mode"]))
        if not isinstance(byte, int) or rows[byte]["mnemonic"] != d["mn"]:
            byte = by_shape.get((d["mn"], d["mode"]))
        row = rows.get(byte) if byte is not None else None
        if byte is None or row is None or opcode_class(row) is None:
            continue
        out.setdefault(byte, (row, []))[1].append(s)
    return out


def irq_replaced(ix: Index) -> bool:
    """The IRQ vector holds a handler outside ROM and nothing exits through the KERNAL's IRQ."""
    own = any(
        parse_hex(r.data["cell"]) in IRQ_CELLS and parse_hex(r.data["target"]) < 0xE000
        for r in ix.view.of("vector_value")
        if str(r.data["cell"]).startswith("$")  # (a return address pushed on the stack is none)
    )
    exits = any(parse_hex(e.data["dst"]) in IRQ_EXITS for es in ix.external.values() for e in es)
    return own and not exits


def suppressed(ix: Index, found: Found, replaced: bool) -> str | None:
    """Why a `rom_dependent` RAM record says nothing at this use, or None when it applies."""
    deps = found.record.get("rom_dependent") or []
    sec = section(found.space, found.record)
    if not deps or sec not in ("other", "vectors") or found.use.access in ("vector", "named"):
        return None
    probe = {"kernal": 0xE000, "basic": 0xA000}
    for dep in deps:
        a = probe.get(dep)
        pats = ix.patterns(found.use.site)
        if a is not None and all(banking.layer(p, a, "read", 1, 1) != dep for p in pats):
            vals = ", ".join(f"%{p:03b}" for p in sorted(pats))
            return (
                f"suppressed: rom_dependent ({dep}) and the {dep.upper()} ROM is banked out at "
                f"${found.use.site:04X} ($01 bits {vals})"
            )
    if "kernal" in deps and sec == "other" and replaced:
        return "suppressed: rom_dependent (kernal) and the KERNAL IRQ is replaced"
    return None


def banking_rows(ix: Index, sites: list[int]) -> dict[int, list[int]]:
    """Banking bits a `state_port` record in scope sets (other than the start-up value)."""
    out: dict[int, list[int]] = {}
    for s in sites:
        if s in ix.port:
            pats = ix.patterns(s)
            if len(pats) < 8:
                for p in pats:
                    out.setdefault(p, []).append(s)
    return out


# ---- topics ----------------------------------------------------------------------------------


_TOPICS: dict[int, tuple[KB, list[Rec]]] = {}


def all_topics(kb: KB) -> list[Rec]:
    """Every topic (parsed once per KB object in a process: a program-level packet asks for
    them once per routine; callers do not change them)."""
    hit = _TOPICS.get(id(kb))
    if hit is not None and hit[0] is kb:
        return hit[1]
    rows = kb.db.execute("SELECT doc FROM topic WHERE alias_of IS NULL ORDER BY id").fetchall()
    got = [json.loads(r[0]) for r in rows]
    if len(_TOPICS) > 8:
        _TOPICS.clear()
    _TOPICS[id(kb)] = (kb, got)
    return got


def _spans(addresses: list[str]) -> list[tuple[int, int]]:
    out = []
    for a in addresses:
        lo, _, hi = a.partition("-")
        out.append((parse_hex(lo), parse_hex(hi or lo)))
    return out


def _addresses(x: Any, out: set[int]) -> None:
    if isinstance(x, str):
        m = _ADDR.match(x)
        if m:
            out.add(int(m.group(1), 16))
    elif isinstance(x, dict):
        for v in x.values():
            _addresses(v, out)
    elif isinstance(x, list):
        for v in x:
            _addresses(v, out)


_NAMED: dict[int, tuple[Record, set[int]]] = {}


def in_scope(r: Record, sites: set[int], whole: bool) -> bool:
    """Whether a fact record belongs to the scope: it names an instruction of it, or its
    range holds one."""
    if whole:
        return True
    hit = _NAMED.get(id(r))
    if hit is not None and hit[0] is r:
        named = hit[1]
    else:  # (the addresses a record names, found once per record in a process)
        named = set()
        _addresses(r.data, named)
        _addresses(r.id.split(":"), named)
        if len(_NAMED) > 500_000:
            _NAMED.clear()
        _NAMED[id(r)] = (r, named)
    if named & sites:
        return True
    s, e = r.data.get("start"), r.data.get("end")
    if isinstance(s, str) and isinstance(e, str) and _ADDR.match(s) and _ADDR.match(e):
        lo, hi = parse_hex(s), parse_hex(e)
        return any(lo <= a < hi for a in sites)
    return False


# record types a pass writes once it has established a concept; a topic names them in its
# `triggers` (`strong`), and one in scope that no topic uses is listed as dormant
CONCEPT_RECORDS = ("command_table", "vic_layout_fact", "signature_match")
RANGED = ("signature_match",)  # in scope also when the scope calls into or accesses the range


def touches_range(
    ix: Index, r: Record, sites: set[int], touched: list[tuple[int, int, int, str, str]]
) -> bool:
    """Whether the scope calls, jumps into or accesses the record's `start`-`end` range."""
    s, e = r.data.get("start"), r.data.get("end")
    if not (isinstance(s, str) and isinstance(e, str)):
        return False
    lo, hi = parse_hex(s), parse_hex(e)
    for site in sites:
        x = ix.xref.get(site)
        call = x is not None and x["mn"] in ("jsr", "jmp") and x.get("mode") == "abs"
        if call and lo <= parse_hex(x.get("base") or x["ranges"][0][0]) < hi:  # type: ignore[union-attr,index]
            return True
    return any(space != "1541" and a <= hi - 1 and lo <= b for _, a, b, _, space in touched)


def topics(
    ix: Index,
    kb: KB,
    sites: list[int],
    whole: bool,
    touched: list[tuple[int, int, int, str, str]],
    classes: dict[str, list[int]],
) -> tuple[list[tuple[Rec, list[str]]], list[str]]:
    """(the topics pushed, each with the triggers that fired; dormant triggers of topics that
    had some trigger fire). `touched` is (site, lo, hi, access, space) per access in scope."""
    site_set = set(sites)
    picked: list[tuple[Rec, list[str]]] = []
    dormant: list[str] = []
    scoped: dict[str, list[Record]] = {}

    def records(rtype: str) -> list[Record]:
        if rtype not in scoped:
            scoped[rtype] = [
                r
                for r in ix.view.of(rtype)
                if in_scope(r, site_set, whole)
                or (rtype in RANGED and touches_range(ix, r, site_set, touched))
            ]
        return scoped[rtype]

    used = {
        tr["type"]
        for t in all_topics(kb)
        if not t.get("pull_only")
        for tr in t.get("triggers") or []
        if tr["kind"] == "record"
    }
    for rtype in CONCEPT_RECORDS:
        if rtype not in used and ix.has(rtype) and records(rtype):
            got = ", ".join(sorted(r.id for r in records(rtype)))
            dormant.append(f"record {rtype} is dormant (no topic triggers on it): {got}")

    for t in all_topics(kb):
        if t.get("pull_only") or not t.get("triggers"):
            continue
        fired: list[tuple[int, set[str], Rec, str]] = []
        asleep: list[str] = []
        for i, tr in enumerate(t["triggers"]):
            ids: set[str] = set()
            what = ""
            if tr["kind"] == "address":
                spans = _spans(tr["addresses"])
                want = tr.get("access", "any")
                for site, lo, hi, access, space in touched:
                    if space == "1541" or (space == "c64-ram" and 0xD000 <= lo < 0xE000):
                        continue
                    ok = want == "any" or access == want or access == "rmw"
                    # a walk over a page names no register: it fires only a trigger on an
                    # area that holds the whole walk
                    wide = hi - lo >= WALK_MAX
                    if ok and any(
                        (s <= lo and hi <= e) if wide else (lo <= e and s <= hi) for s, e in spans
                    ):
                        ids.add(f"xref:${site:04X}")
                what = f"{want} {', '.join(tr['addresses'])}"
            elif tr["kind"] == "record":
                where = tr.get("where") or {}
                what = f"record {tr['type']}"
                if not ix.has(tr["type"]):
                    asleep.append(
                        f"topic:{t['id']}: {what} is dormant (no such record in these facts)"
                    )
                    continue
                ids = {
                    r.id
                    for r in records(tr["type"])
                    if all(r.data.get(k) == v for k, v in where.items())
                }
            elif tr["kind"] == "opcode":
                cls = str(tr.get("class", "")).lower()
                ids = {f"ins:${s:04X}" for s in classes.get(cls, [])}
                what = f"opcode class {cls}"
            if ids:
                fired.append((i, ids, tr, what))
        if not fired:
            continue
        dormant += asleep
        pair = any(
            len(a[1] | b[1]) >= 2 and "strong" in (a[2].get("strength"), b[2].get("strength"))
            for a in fired
            for b in fired
            if a[0] < b[0]
        )
        single = any(f[2]["kind"] == "record" and f[2].get("strength") == "strong" for f in fired)
        if pair or single:
            why = [f"{w} ({tr['strength']}): {', '.join(sorted(ids))}" for _, ids, tr, w in fired]
            picked.append((t, why))
    return picked, dormant

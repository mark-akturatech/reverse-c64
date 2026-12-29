"""The KB digest: the compact KB layer of a routine packet (`rc64 kb digest`).

    dg = digest(view, kb, rid)           # a routine's accesses, from its facts
    dg = digest_accesses(kb, accesses)   # a list of {address, values, access}

Deterministic, no model. Every chip register, ROM/KERNAL entry and system vector the scope
touches gives one line per address and value: the register's name and the decoded meaning of its
bits from the KB's register sheet (the decoder `rc64 kb decode` and the annotate pass use), the
bits a read-modify-write sets and clears, or `value unknown at $XXXX`. Values are every value the
state facts say can reach the access (all known values, not only immediates). ROM entries are
named only where the banking state at the access maps the ROM (`normalise._spaces`).

After the lines: `concepts`, the KB topics whose triggers fire for these accesses (the trigger
rules `rc64 kb context` uses), and `leads`: the topics, `re_signals` and snippets the touched
address records link, deduplicated, each with a deterministic strength (how many touched
addresses link it; for a signal, whether a decoded value appears in its text), strongest first.
Nothing is capped: duplicates are merged instead. `hashes` maps every selected entry (address
record, topic, snippet) to the SHA-256 of its KB text, for the packet key and `changed_since`.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any

from rc64 import kbdata
from rc64.analyze.data.memory_roles import fold_io

# the decoder's field texts without its comment-length cut (that cut serves annotate's
# one-line comments; a digest line is not a comment)
from rc64.analyze.finish.decode import _mode_text, _one, _ordered, _plain
from rc64.analyze.util import parse_hex
from rc64.cpu import domain_abstract as d
from rc64.cpu.domain_abstract import AV
from rc64.kb.store import KB
from rc64.store.records import Record

from . import features as ft
from . import match, triggers
from .normalise import STORE_REG, Found, Index, Touch, lookup, resolve, section

KINDS = ("registers", "rom", "vectors")  # the record sections a digest line is made for
RMW_OPS = ("inc", "dec", "asl", "lsr", "rol", "ror")
_SYM = re.compile(r"^<\$([0-9A-F]{4})>(?:&\$([0-9A-F]{2})\|\$([0-9A-F]{2}))?(\?\$[0-9A-F]{2})?$")
_HEXV = re.compile(r"\$([0-9A-F]{2})(?![0-9A-F])", re.I)
_ADDR = re.compile(r"\$([0-9A-F]{4})(?![0-9A-F])", re.I)


class _Empty:
    def of(self, rtype: str) -> list[Record]:
        return []


@dataclass(frozen=True)
class Access:
    """One access: `values` are printed abstract values (`$18`, `{$18,$D8}`, `%xxx1xxxx`,
    `<$D016>&$EF|$10`), empty when nothing is known."""

    address: int
    access: str  # read | write | rmw | call | jump
    values: tuple[str, ...] = ()
    site: int | None = None
    mn: str = ""
    hi: int | None = None  # an indexed span's last address
    ops: tuple[tuple[str, int], ...] = ()  # `lda reg / and|ora|eor #n ... / sta reg`: the ops


@dataclass(frozen=True)
class Line:
    site: int | None
    address: int
    entry: str  # kb:<entry id> without the prefix (c64:D016)
    access: str
    value: str | None  # the byte written ($18), the pattern (%xxx1xxxx) or None
    text: str
    known: int = 0  # bits of the register known after the access
    bits: int = 0  # their values
    fields: tuple[tuple[str, int], ...] = ()  # (field, value) for every field fully known

    def render(self) -> str:
        at = f"${self.site:04X} " if self.site is not None else ""
        return f"{at}{self.access} {self.text} [kb:{self.entry}]"


@dataclass
class Lead:
    kind: str  # topic | signal | snippet
    ref: str  # topic id, snippet ref, or the signal text
    addrs: set[int] = field(default_factory=set)
    value_seen: bool = False

    @property
    def strength(self) -> tuple[int, int]:
        return (len(self.addrs), int(self.value_seen))

    def render(self) -> str:
        where = ", ".join(f"${a:04X}" for a in sorted(self.addrs))
        n = len(self.addrs)
        head = f"[{n} address{'es' if n > 1 else ''}{', value seen' if self.value_seen else ''}]"
        if self.kind == "signal":
            return f"{head} signal of {where}: {self.ref}"
        return f"{head} {self.kind} {self.ref} (linked from {where})"


@dataclass
class Digest:
    lines: list[Line]
    concepts: list[tuple[str, str, list[str]]]  # (topic id, title, triggers that fired)
    leads: list[Lead]
    hashes: dict[str, str]
    matched: match.Result | None = None  # the techniques the code features match (kb-patterns)
    symbols: dict[int, str] = field(default_factory=dict)

    def techniques_text(self) -> str:
        if self.matched is None:
            return "techniques: not matched"
        return "\n".join(self.matched.lines(self.symbols))

    def match_entries(self) -> dict[str, str]:
        """The KB entries the technique matches rest on, with their grades (routine key)."""
        return self.matched.entries() if self.matched is not None else {}

    @property
    def selection(self) -> list[str]:
        return sorted(self.hashes)

    def changed_since(self, hashes: dict[str, str]) -> list[str]:
        return sorted(k for k, v in self.hashes.items() if hashes.get(k) != v)

    def text(self) -> str:
        out = [ln.render() for ln in self.lines] or ["(no chip register, ROM entry or vector)"]
        out.append("concepts (topic triggers fired; rc64 kb topic <id>):")
        out += [f"  {t}: {title}" for t, title, _ in self.concepts] or ["  none"]
        out.append("leads (strongest first; rc64 kb topic <id> | rc64 kb snippet <id>):")
        out += [f"  {x.render()}" for x in self.leads] or ["  none"]
        return "\n".join(out)

    def to_json(self) -> dict[str, Any]:
        return {
            "lines": [
                {
                    "site": None if x.site is None else f"${x.site:04X}",
                    "address": f"${x.address:04X}",
                    "entry": x.entry,
                    "access": x.access,
                    "value": x.value,
                    "text": x.text,
                    "fields": dict(x.fields),
                }  # fmt: skip
                for x in self.lines
            ],
            "concepts": [{"topic": t, "title": n, "fired": w} for t, n, w in self.concepts],
            "leads": [
                {
                    "kind": x.kind,
                    "ref": x.ref,
                    "addresses": [f"${a:04X}" for a in sorted(x.addrs)],
                    "value_seen": x.value_seen,
                    "strength": list(x.strength),
                }  # fmt: skip
                for x in self.leads
            ],
            "techniques": self.matched.to_json() if self.matched is not None else None,
            "hashes": self.hashes,
        }


# ---- values ---------------------------------------------------------------------------------


def parse_value(text: str) -> tuple[AV | None, int | None]:
    """(the abstract value a printed state value stands for, the register it was read from
    when it is a read-modify-write of one) — (None, None) when nothing is known."""
    t = text.strip()
    if t.startswith("$") and len(t) == 3:
        return d.const(int(t[1:], 16)), None
    if t.startswith("{"):
        vals = {int(x.strip().lstrip("$"), 16) for x in t.strip("{}").split(",") if x.strip()}
        return (d.of(vals) if vals else None), None
    if t.startswith("%") and len(t) == 9:
        tm = sum(1 << (7 - i) for i, c in enumerate(t[1:]) if c not in "01")
        tv = sum(1 << (7 - i) for i, c in enumerate(t[1:]) if c == "1")
        return (d.tnum(tv, tm) if tm != 0xFF else None), None
    m = _SYM.match(t)
    if m:
        loc = int(m.group(1), 16)
        and_ = int(m.group(2), 16) if m.group(2) else 0xFF
        or_ = int(m.group(3), 16) if m.group(3) else 0
        unk = int(m.group(4)[2:], 16) if m.group(4) else 0
        known = ((~and_ | or_) & ~unk) & 0xFF
        if not known:
            return None, loc
        return d.tnum(or_ & known, 0xFF & ~known), loc
    return None, None


def _values_of(av: AV) -> list[int] | None:
    got = av.members()
    return sorted(got) if got is not None else None


def _sym(r: kbdata.Register | None, rec: dict[str, Any], a: int) -> str:
    name = (r.symbol if r else None) or rec.get("symbol") or ""
    return f"${a:04X}" + (f" {name}" if name else "")


def _decode_lines(
    acc: Access, entry: str, rec: dict[str, Any], r: kbdata.Register | None
) -> list[Line]:
    """One line per value of a write (or read-modify-write) to a register."""
    a, site = acc.address, acc.site
    sym = _sym(r, rec, a)
    unknown = f"value unknown at ${site:04X}" if site is not None else "value unknown"
    if acc.hi is not None and acc.hi != a:
        span = f"${a:04X}-${acc.hi:04X} {rec.get('symbol') or rec.get('name') or ''}".rstrip()
        vals = ", ".join(acc.values) or unknown
        return [Line(site, a, entry, acc.access, None, f"{span} (indexed): {vals}")]
    if r is None:
        what = ", ".join(acc.values) or unknown
        return [Line(site, a, entry, acc.access, None, f"{sym} = {what}")]
    if acc.access == "rmw" and r.write_mode == "ack_on_1":
        return [Line(site, a, entry, "rmw", None, f"{sym}: acknowledge the pending flags it read")]
    if acc.ops and r.write_mode == "plain":
        return [_ops_line(acc, entry, r, sym)]
    out: list[Line] = []
    for text in acc.values or ("",):
        av, src = parse_value(text) if text else (None, None)
        if av is None:
            op = f" ({acc.mn.upper()})" if acc.mn in RMW_OPS else ""
            out.append(Line(site, a, entry, acc.access, None, f"{sym}{op}: {unknown}"))
            continue
        members = _values_of(av)
        if members is not None:
            for b in members:
                fields = tuple((f.name, v) for f, v, _t in _plain(r, b))
                out.append(Line(site, a, entry, acc.access, f"${b:02X}",
                                f"{sym} = ${b:02X}: {', '.join(_one(r, b))}", 0xFF, b,
                                fields))  # fmt: skip
            continue
        tv, tm = d.as_tnum(av)
        known = 0xFF & ~tm
        pat = "%" + "".join("." if tm >> i & 1 else str(tv >> i & 1) for i in reversed(range(8)))
        rows = _plain(r, tv, known)
        fields = tuple((f.name, v) for f, v, _t in rows)
        if r.write_mode != "plain" and _mode_text(r, tv) is not None:
            parts = [f"the bits that decide it ({r.write_mode}) are not all known"]
        else:
            parts = [t for _f, _v, t in rows if t]
            rest = [f.name for f in _ordered(r) if f.mask & known != f.mask and f.label(0) != "-"]
            if rest:
                parts.append(f"{', '.join(rest)} {unknown}")
        if src == a:  # a read-modify-write of the register: say which bits it changes
            ones = [f"{i}" for i in range(8) if known >> i & 1 and tv >> i & 1]
            zeros = [f"{i}" for i in range(8) if known >> i & 1 and not tv >> i & 1]
            change = "; ".join(
                x
                for x in (
                    f"sets bit {','.join(ones)}" if ones else "",
                    f"clears bit {','.join(zeros)}" if zeros else "",
                )  # fmt: skip
                if x
            )
            parts.insert(0, f"{change}, keeps the rest")
        out.append(Line(site, a, entry, "rmw" if src == a else acc.access, pat,
                        f"{sym} = {pat}: {', '.join(parts)}", known, tv & known,
                        fields))  # fmt: skip
    return out


def _ops_line(acc: Access, entry: str, r: kbdata.Register, sym: str) -> Line:
    """A read-modify-write through A: the bits it sets, clears and flips, and what the fields
    wholly inside them now say."""
    state = ["keep"] * 8
    for mn, n in acc.ops:
        for i in range(8):
            bit = n >> i & 1
            if mn == "and" and not bit:
                state[i] = "0"
            elif mn == "ora" and bit:
                state[i] = "1"
            elif mn == "eor" and bit:
                state[i] = {"keep": "flip", "flip": "keep", "0": "1", "1": "0"}[state[i]]
    known = sum(1 << i for i in range(8) if state[i] in "01")
    tv = sum(1 << i for i in range(8) if state[i] == "1")
    words = []
    for verb, key in (("sets", "1"), ("clears", "0"), ("flips", "flip")):
        bits = [str(i) for i in range(8) if state[i] == key]
        if bits:
            words.append(f"{verb} bit {','.join(bits)}")
    rows = _plain(r, tv, known)
    parts = [*words, "keeps the rest", *(t for _f, _v, t in rows if t)]
    steps = " ".join(f"{mn} #${n:02X}" for mn, n in acc.ops)
    return Line(acc.site, acc.address, entry, "rmw", None, f"{sym} ({steps}): {', '.join(parts)}",
                known, tv, tuple((f.name, v) for f, v, _t in rows))  # fmt: skip


def _line(acc: Access, entry: str, rec: dict[str, Any], sec: str) -> list[Line]:
    a = acc.address
    if sec == "registers" and acc.access in ("write", "rmw"):
        return _decode_lines(acc, entry, rec, kbdata.register(a))
    name = rec.get("symbol") or ("" if acc.access in ("call", "jump") else rec.get("name")) or ""
    head = f"${a:04X}" + (f" {name}" if name else "")
    if acc.access in ("call", "jump"):
        off = parse_hex(f"${str(rec['key']).split('-')[0]}")
        into = f" (+${a - off:02X} into it)" if a != off else ""
        return [Line(acc.site, a, entry, acc.access, None, f"{head}{into}: {rec.get('name', '')}")]
    if acc.access == "write" and sec == "vectors":
        vals = ", ".join(acc.values) or (
            f"value unknown at ${acc.site:04X}" if acc.site is not None else "value unknown"
        )
        return [Line(acc.site, a, entry, "write", None, f"{head} = {vals}")]
    return [Line(acc.site, a, entry, acc.access, None, f"{head}")]


# ---- leads ----------------------------------------------------------------------------------


def _leads(recs: dict[str, tuple[dict[str, Any], set[int]]], lines: list[Line]) -> list[Lead]:
    """Topics, re_signals and snippets the touched records link, deduplicated."""
    values: dict[int, set[int]] = {}
    for ln in lines:
        if ln.value and ln.value.startswith("$"):
            values.setdefault(ln.address, set()).add(int(ln.value[1:], 16))
    touched = {a for _r, addrs in recs.values() for a in addrs}
    got: dict[tuple[str, str], Lead] = {}
    for _eid, (rec, addrs) in sorted(recs.items()):
        for t in rec.get("topics") or []:
            got.setdefault(("topic", t), Lead("topic", t)).addrs.update(addrs)
        for s in rec.get("snippets") or []:
            got.setdefault(("snippet", s), Lead("snippet", s)).addrs.update(addrs)
        for sig in rec.get("re_signals") or []:
            lead = got.setdefault(("signal", sig), Lead("signal", sig))
            lead.addrs.update(addrs)
            lead.addrs.update(a for a in (int(m, 16) for m in _ADDR.findall(sig)) if a in touched)
            seen = {int(m, 16) for m in _HEXV.findall(sig)}
            if any(values.get(a, set()) & seen for a in addrs):
                lead.value_seen = True
    order = {"topic": 0, "signal": 1, "snippet": 2}
    return sorted(
        got.values(), key=lambda x: (-x.strength[0], -x.strength[1], order[x.kind], x.ref)
    )


def _sha(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def _title(kb: KB, tid: str) -> str:
    try:
        return str(kb.topic(tid)[0].get("title") or "")
    except Exception:  # noqa: BLE001  (a dangling topic link)
        return ""


def _finish(
    kb: KB,
    lines: list[Line],
    recs: dict[str, tuple[dict[str, Any], set[int]]],
    concepts: list[tuple[str, str, list[str]]],
    matching: bool = True,
) -> Digest:
    leads = _leads(recs, lines)
    hashes = {f"kb:{eid}": _sha(rec) for eid, (rec, _a) in recs.items()}
    for t, _n, _w in concepts:
        hashes[f"kb:topic:{t}"] = _sha(kb.topic(t)[0])
    for x in leads:
        try:
            if x.kind == "topic":
                hashes[f"kb:topic:{x.ref}"] = _sha(kb.topic(x.ref)[0])
            elif x.kind == "snippet":
                hashes[f"kb:snippet:{x.ref}"] = _sha(kb.snippet(x.ref))
        except Exception:  # noqa: BLE001  (a dangling link: hashed as missing)
            hashes[f"kb:{x.kind}:{x.ref}"] = "missing"
    lines.sort(key=lambda x: (x.site if x.site is not None else -1, x.address, x.value or ""))
    got = None
    symbols: dict[int, str] = {}
    if matching:
        got = match.run(kb.root, ft.of_lines(lines), lambda t: _title(kb, t))
        for key in got.entries():  # the strong matches' entries (what the routine key keeps)
            kind, _, ref = key[3:].partition(":")
            if kind == "pattern" and got.table is not None:
                hashes[key] = _sha(got.table.patterns.get(ref))
            elif key not in hashes:
                try:
                    obj = kb.topic(ref)[0] if kind == "topic" else kb.snippet(ref)
                    hashes[key] = _sha(obj)
                except Exception:  # noqa: BLE001
                    hashes[key] = "missing"
        for rec, addrs in recs.values():
            sym = rec.get("symbol")
            for a in addrs:
                r = kbdata.register(a)
                name = (r.symbol if r else None) or sym
                if name:
                    symbols[a] = str(name)
    return Digest(lines, concepts, leads, dict(sorted(hashes.items())), got, symbols)


# ---- from facts -----------------------------------------------------------------------------


def _state_value(ix: Index, site: int, key: str) -> tuple[str, ...]:
    st = ix.state.get(site)
    v = st.get(key) if st else None
    return (v,) if isinstance(v, str) and v != "?" else ()


def _rmw_ops(ix: Index, site: int, addr: int) -> tuple[tuple[str, int], ...]:
    """The immediate `and`/`ora`/`eor` steps between a load of `addr` and the store at `site`
    in the same block (empty when the stored value was not loaded from `addr` there)."""
    blk = next((b for b in ix.blocks.values() if f"${site:04X}" in b["ins"]), None)
    if blk is None:
        return ()
    seq = [parse_hex(x) for x in blk["ins"]]
    ops: list[tuple[str, int]] = []
    for prev in reversed(seq[: seq.index(site)]):
        d = ix.ins.get(prev) or {}
        if d.get("mn") in ("and", "ora", "eor") and d.get("mode") == "imm":
            ops.insert(0, (str(d["mn"]), int(d["op"])))
            continue
        if d.get("mn") == "lda" and d.get("mode") in ("abs", "zp"):
            src = int(d["op"])
            src = fold_io(src)[0] if 0xD000 <= src < 0xE000 else src
            return tuple(ops) if src == addr and ops else ()
        return ()
    return ()


def _site_access(ix: Index, f: Found, site: int) -> Access:
    ins = ix.ins.get(site) or {}
    mn = str(ins.get("mn", ""))
    use = f.use
    values: tuple[str, ...] = ()
    if use.access == "write" and STORE_REG.get(mn):
        values = _state_value(ix, site, str(STORE_REG[mn]))
    elif use.access == "rmw":
        values = ()  # the value read is the register's: not in the state facts
    hi = use.hi if use.hi != use.addr else None
    ops = _rmw_ops(ix, site, use.addr) if mn == "sta" and hi is None else ()
    return Access(use.addr, use.access, values, site, mn, hi, ops)


def digest(view: Any, kb: KB, rid: str, matching: bool = True) -> Digest:
    """The digest of routine `rid`'s accesses, from its facts (`matching`: with the technique
    matches; the fingerprint build turns it off)."""
    from rc64.ai.kb_context import Scope, index_of, sites_of  # noqa: PLC0415

    ix = index_of(view)
    sites = sites_of(ix, Scope.routine(rid))
    replaced = triggers.irq_replaced(ix)
    lines: list[Line] = []
    recs: dict[str, tuple[dict[str, Any], set[int]]] = {}
    touched: list[Touch] = []

    def take(f: Found, acc: Access) -> None:
        sec = section(f.space, f.record)
        if sec == "other" and f.space == "c64-ram" and acc.address >= 0xFFFA:
            sec = "vectors"  # the hardware vectors in the RAM under the KERNAL (ROM banked out)
        if sec not in KINDS or triggers.suppressed(ix, f, replaced):
            return
        rec, addrs = recs.setdefault(f.id, (f.record, set()))
        addrs.add(acc.address)
        lines.extend(_line(acc, f.id, rec, sec))

    for s in sites:
        founds, _unb, touches = resolve(ix, kb, s)
        touched += touches
        for f in founds:
            take(f, _site_access(ix, f, s))
        for f in triggers.rom_entry(ix, kb, s):
            take(f, Access(f.use.addr, f.use.access, (), s))
    classes: dict[str, list[int]] = {}
    for _b, (row, where) in sorted(triggers.illegal(ix, kb, sites).items()):
        cls = triggers.opcode_class(row) or ""
        classes.setdefault(cls, []).extend(where)
        if cls == "unstable":
            classes.setdefault("illegal", []).extend(where)
    for s in sites:
        if s in ix.ins:
            classes.setdefault(ix.ins[s]["mn"], []).append(s)
    picked, _dormant = triggers.topics(ix, kb, sites, False, touched, classes)
    concepts = [(t["id"], str(t.get("title", "")), why) for t, why in picked]
    return _finish(kb, lines, recs, concepts, matching)


def digest_accesses(kb: KB, accesses: list[Access]) -> Digest:
    """The digest of a given list of accesses (no facts: c64 space, no banking state)."""
    ix = Index(_Empty())
    lines: list[Line] = []
    recs: dict[str, tuple[dict[str, Any], set[int]]] = {}
    touched: list[Touch] = []
    for acc in accesses:
        hi = acc.hi if acc.hi is not None else acc.address
        touched.append((0, acc.address, hi, acc.access, "c64"))
        got = lookup(kb, "c64", acc.address, hi)
        if got is None:
            continue
        rec = got[0]
        sec = section("c64", rec)
        if sec not in KINDS:
            continue
        eid = f"c64:{rec['key']}"
        recs.setdefault(eid, (rec, set()))[1].add(acc.address)
        lines.extend(_line(acc, eid, rec, sec))
    picked, _dormant = triggers.topics(ix, kb, [], False, touched, {})
    concepts = [(t["id"], str(t.get("title", "")), why) for t, why in picked]
    return _finish(kb, lines, recs, concepts)


def accesses_from_json(items: list[dict[str, Any]]) -> list[Access]:
    """`[{address, values, access}]` (values: ints or `$18`-style strings)."""
    out = []
    for it in items:
        a = parse_hex(str(it["address"])) if isinstance(it["address"], str) else int(it["address"])
        vals = tuple(f"${v:02X}" if isinstance(v, int) else str(v) for v in it.get("values") or [])
        acc = str(it.get("access", "write"))
        if acc not in ("read", "write", "rmw", "call", "jump"):
            raise ValueError(f"access {acc!r}: read, write, rmw, call or jump")
        a &= 0xFFFF
        out.append(Access(fold_io(a)[0] if 0xD000 <= a < 0xE000 else a, acc, vals))
    return out

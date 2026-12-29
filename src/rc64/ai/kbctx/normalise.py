"""From a workspace's facts to uses of KB entries: one `Use` per (entry, instruction).

`Index` reads the view once (the builder is called for every routine). `resolve` turns an
instruction's `xref` into the KB records it touches: chip mirrors folded with the same rule the
`role` records use, aliases followed and the smallest containing record chosen by `KB.lookup`,
an access that spans several records collapsed to the smallest record holding the whole span,
and the layer taken from the `role` record or else from the banking port at the site.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from rc64.analyze.data.memory_roles import fold_io
from rc64.analyze.state import banking
from rc64.analyze.state.windows import port_values
from rc64.analyze.util import parse_hex
from rc64.kb.store import KB, KBError
from rc64.store.records import Record

Rec = dict[str, Any]
SPACE_OF = {
    "io": "c64",
    "kernal": "c64",
    "basic": "c64",
    "charrom": "c64-charrom",
    "ram": "c64-ram",
    "roml": "c64-cart",
    "romh": "c64-cart",
}
ROM_LAYERS = {"kernal", "basic", "charrom", "roml", "romh"}
ROLE_SPACE = {
    "ram_under_rom": "c64-ram",
    "ram_under_io": "c64-ram",
    "character_rom": "c64-charrom",
    "kernal": "c64",
    "basic": "c64",
    "colour_ram": "c64",
    "io_register": "c64",
}
# plain RAM the KB describes only as someone else's program: looked up when a role names it
RAM_ROLES = {"sprite_pointer": (0x07F8, 0x0800)}
BANKED = ((0xA000, 0xC000), (0xD000, 0x10000))
STORE_REG = {"sta": "A", "stx": "X", "sty": "Y", "sax": None}
VECTORS = ((0x0300, 0x0334), (0xFFFA, 0x10000))


class FactsView(Protocol):
    def of(self, rtype: str) -> list[Record]: ...


@dataclass(frozen=True)
class Use:
    """How one instruction uses one KB entry."""

    site: int
    access: str  # read | write | rmw | call | jump | vector | named | floor
    addr: int = 0  # the lowest address touched (mirrors folded)
    hi: int = 0  # the highest
    indexed: bool = False
    values: tuple[int, ...] = ()  # known values written
    decoded: bool = False  # the decoder gave the write a `reg_write` record
    bits: frozenset[int] = frozenset()
    in_irq: bool = False
    banked_out: bool = False
    offset: int = 0
    ports: tuple[int, ...] = ()  # banking bits that map the layer, when several layers can
    timing: bool = False

    def tags(self) -> set[str]:
        t = {self.access} if self.access in ("read", "write", "call") else set()
        if self.access == "rmw":
            t |= {"rmw", "read", "write"}
        if self.access == "jump":
            t.add("call")
        if self.access == "named":
            t |= {"read", "write"}
        if self.indexed:
            t.add("indexed")
        if self.in_irq:
            t.add("in_irq")
        if self.banked_out:
            t.add("rom_banked_out")
        t |= {f"bit:{b}" for b in self.bits}
        t |= {f"value:${v:02X}" for v in self.values}
        return t

    def text(self) -> str:
        """The trigger as the trace prints it."""
        s = f"{self.access} ${self.addr:04X} at ${self.site:04X}"
        if self.values:
            s += " (value " + ", ".join(f"${v:02X}" for v in self.values) + ")"
        extra = [n for n, on in (("indexed", self.indexed), ("in IRQ", self.in_irq)) if on]
        return s + (" [" + ", ".join(extra) + "]" if extra else "")


@dataclass
class Found:
    space: str
    record: Rec
    use: Use

    @property
    def id(self) -> str:
        return f"{self.space}:{self.record['key']}"


def _values(text: str | None) -> tuple[int, ...]:
    """The known values of a printed abstract value: a byte or a set of bytes (a known-bits
    pattern is not a value: `port_values` reads only its banking bits)."""
    if not text or text[0] not in "${":
        return ()
    return tuple(sorted(set(port_values(text) or [])))


@dataclass
class Index:
    """The facts the builder reads, indexed once per view."""

    view: FactsView
    ins: dict[int, Rec] = field(default_factory=dict)
    guessed: set[int] = field(default_factory=set)  # instructions of inferred code
    xref: dict[int, Rec] = field(default_factory=dict)
    roles: dict[int, list[Rec]] = field(default_factory=dict)
    reg_writes: dict[int, list[Rec]] = field(default_factory=dict)
    state: dict[int, Rec] = field(default_factory=dict)
    port: dict[int, str] = field(default_factory=dict)
    routines: dict[str, Rec] = field(default_factory=dict)
    blocks: dict[int, Rec] = field(default_factory=dict)
    external: dict[int, list[Record]] = field(default_factory=dict)
    irq_sites: set[int] = field(default_factory=set)
    drive: list[tuple[int, int]] = field(default_factory=list)
    seed: int = 7
    types: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        v = self.view
        for r in v.of("ins"):
            self.ins[parse_hex(r.data["addr"])] = r.data
            if r.authority == "inferred":
                self.guessed.add(parse_hex(r.data["addr"]))
        for r in v.of("xref"):
            self.xref[parse_hex(r.data["site"])] = r.data
        for r in v.of("role"):
            self.roles.setdefault(parse_hex(r.data["site"]), []).append(r.data)
        for r in v.of("reg_write"):
            self.reg_writes.setdefault(parse_hex(r.data["site"]), []).append(r.data)
        for r in v.of("state"):
            self.state[parse_hex(r.data["addr"])] = r.data["state"]
        for r in v.of("state_port"):
            self.port[parse_hex(r.data["addr"])] = r.data["port"]
        for r in v.of("routine"):
            self.routines[r.id] = r.data
        for r in v.of("block"):
            self.blocks[parse_hex(r.data["start"])] = r.data
        for r in v.of("edge"):
            if r.data.get("external"):
                self.external.setdefault(parse_hex(r.data["src"]), []).append(r)
        for r in v.of("region"):
            if r.data.get("cpu") == "drive":
                self.drive.append((parse_hex(r.data["start"]), parse_hex(r.data["end"])))
        for r in v.of("seed_state"):
            cells = r.data.get("cells", {})
            self.seed = banking.seed_port(cells) & 7
            break
        self.irq_sites = self._irq_sites()

    def has(self, rtype: str) -> bool:
        return bool(self.view.of(rtype))

    def routine_sites(self, rid: str) -> list[int]:
        d = self.routines.get(rid)
        if d is None:
            return []
        out: list[int] = []
        for b in d["blocks"]:
            blk = self.blocks.get(parse_hex(b))
            out += [parse_hex(a) for a in (blk["ins"] if blk else [])]
        return sorted(set(out))

    def _irq_sites(self) -> set[int]:
        """Instructions of routines reachable from an interrupt handler."""
        roots = {parse_hex(r.data["addr"]) for r in self.view.of("handler_root")}
        for r in self.view.of("irq_chain"):
            roots |= {parse_hex(m) for m in r.data.get("members", [])}
        by_entry = {parse_hex(d["entry"]): (rid, d) for rid, d in self.routines.items()}
        seen: set[int] = set()
        todo = sorted(roots)
        while todo:
            e = todo.pop()
            if e in seen or e not in by_entry:
                continue
            seen.add(e)
            d = by_entry[e][1]
            todo += [parse_hex(c) for c in [*d.get("calls", []), *d.get("tail_calls", [])]]
        return {s for e in seen for s in self.routine_sites(by_entry[e][0])}

    def patterns(self, site: int) -> set[int]:
        """The banking bits ($01 & 7, as the PLA sees them) possible at an instruction."""
        text = self.port.get(site)
        if text is None:
            return {self.seed}
        vals = port_values(text)
        return set(range(8)) if vals is None else {x & 7 for x in vals}

    def in_drive(self, site: int) -> bool:
        return any(s <= site < e for s, e in self.drive)

    def written(self, site: int) -> tuple[int, ...]:
        """The known values a store at `site` writes (from the state before it)."""
        d = self.ins.get(site)
        reg = STORE_REG.get(d["mn"]) if d else None
        st = self.state.get(site)
        if reg is None or st is None:
            return ()
        return _values(st.get(reg))


def lookup(kb: KB, space: str, lo: int, hi: int) -> tuple[Rec, int] | None:
    """(the smallest record of `space` that holds `lo..hi`, the offset of `lo` in it)."""
    cache: dict[tuple[str, int, int], tuple[Rec, int] | None]
    cache = kb.__dict__.setdefault("_ctx_lookups", {})
    key = (space, lo, hi)
    if key not in cache:
        try:
            hits = kb.lookup(f"{lo:04X}-{hi:04X}" if hi > lo else f"{lo:04X}", space)
        except KBError:
            hits = []
        cache[key] = (hits[0].record, hits[0].offset) if hits else None
    return cache[key]


def _access(kind: str) -> str:
    return {"modify": "rmw"}.get(kind, kind)


Touch = tuple[int, int, int, str, str]  # site, lowest, highest address, access, space


def resolve(ix: Index, kb: KB, site: int) -> tuple[list[Found], int, list[Touch]]:
    """(the KB records the instruction's memory access touches, 1 when it is unbounded, every
    address span it touches whether the KB has a record or not)."""
    x = ix.xref.get(site)
    if x is None or x["mn"] in ("jsr", "jmp"):
        return [], 0, []
    if not x["bounded"] or not x["ranges"]:
        return [], 1, []
    access = _access(x["kind"])
    spans = [(parse_hex(lo), parse_hex(hi) - 1) for lo, hi in x["ranges"]]
    roles = ix.roles.get(site, [])
    indexed = x.get("index") is not None
    in_irq = site in ix.irq_sites
    out_ = 7 not in ix.patterns(site)
    if ix.in_drive(site):
        lo, hi = min(s for s, _ in spans), max(e for _, e in spans)
        got = lookup(kb, "1541", lo, hi)
        use = Use(
            site=site,
            access=access,
            addr=lo,
            hi=hi,
            indexed=indexed,
            in_irq=in_irq,
            banked_out=out_,
            offset=got[1] if got else 0,
        )
        return ([Found("1541", got[0], use)] if got else []), 0, [(site, lo, hi, access, "1541")]
    # where each touched address lands: space -> (folded addresses, banking bits that map it)
    lands: dict[str, tuple[set[int], set[int]]] = {}
    touches: list[Touch] = []
    for lo, hi in spans:
        ends: dict[str, list[int]] = {}
        for a in (lo, hi):
            found = _spaces(ix, site, a, access, roles)
            for space, pats in found.items():
                f = fold_io(a)[0] if space == "c64" and 0xD000 <= a < 0xE000 else a
                land = lands.setdefault(space, (set(), set()))
                land[0].add(f)
                land[1].update(pats)
                ends.setdefault(space, []).append(f)
            if not found and not any(s <= a < e for s, e in BANKED):
                ends.setdefault("c64", []).append(a)  # plain RAM: no record, still touched
        touches += [(site, min(v), max(v), access, sp) for sp, v in sorted(ends.items())]
    values = ix.written(site) if access == "write" else ()
    decoded = {parse_hex(str(r["reg"]).split("-")[0]) for r in ix.reg_writes.get(site, [])}
    bits: set[int] = set()
    for v in values:
        bits |= {b for b in range(8) if v >> b & 1}
    if x["mn"] == "bit":
        bits |= {6, 7}
    out = []
    for space in sorted(lands):
        addrs, pats = lands[space]
        got = lookup(kb, space, min(addrs), max(addrs))
        if got is None:
            continue
        several = len(lands) > 1
        use = Use(
            site=site,
            addr=min(addrs),
            hi=max(addrs),
            values=values,
            decoded=bool(decoded & addrs),
            bits=frozenset(bits),
            offset=got[1],
            ports=tuple(sorted(pats)) if several else (),
            access=access,
            indexed=indexed,
            in_irq=in_irq,
            banked_out=out_,
        )
        out.append(Found(space, got[0], use))
    return out, 0, touches


def _spaces(ix: Index, site: int, a: int, access: str, roles: list[Rec]) -> dict[str, set[int]]:
    """The address spaces `a` can be in at the site, each with the banking bits that map it."""
    here = [r for r in roles if parse_hex(r["start"]) <= a < parse_hex(r["end"])]
    names = {r["role"] for r in here}
    if not any(lo <= a < hi for lo, hi in BANKED):
        if 0x0400 <= a < 0xA000 or 0xC000 <= a < 0xD000:
            ok = any(lo <= a < hi for n, (lo, hi) in RAM_ROLES.items() if n in names)
            return {"c64": set()} if ok else {}
        return {"c64": set()}
    for n in sorted(names):
        if n in ROLE_SPACE or n.endswith("_register"):
            return {ROLE_SPACE.get(n, "c64"): set()}
    out: dict[str, set[int]] = {}
    layers: set[str] = set()
    for p in sorted(ix.patterns(site)):
        layer = banking.layer(p, a, "write" if access == "write" else "read")
        layers.add(layer)
        if layer in SPACE_OF:
            out.setdefault(SPACE_OF[layer], set()).add(p)
    if layers - ROM_LAYERS:
        # a ROM is named only where every banking state at the access maps it: under an
        # unknown or mixed $01 its routines and tables are noise that invites wrong names
        for layer in layers & ROM_LAYERS:
            other = {SPACE_OF[x] for x in layers - {layer} if x in SPACE_OF}
            if SPACE_OF[layer] not in other:
                out.pop(SPACE_OF[layer], None)
    return out


def section(space: str, rec: Rec) -> str:
    """The block section of an address record (by the record, never by the use)."""
    a, _, _ = str(rec["key"]).partition("-")
    lo = int(a, 16)
    if space == "1541":
        return "registers" if 0x1800 <= lo < 0x1C10 else "other"
    if space != "c64":
        return "other"
    if any(s <= lo < e for s, e in VECTORS):
        return "vectors"
    if lo <= 1 or 0xD000 <= lo < 0xE000:
        return "registers"
    return "rom" if lo >= 0xA000 else "other"

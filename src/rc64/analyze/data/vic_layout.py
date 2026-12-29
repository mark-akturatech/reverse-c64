"""The `vic_layout` pass: where the VIC-II can fetch from, under every configuration that occurs.

A layout is the bank, screen base, character or bitmap base and modes that hold together in one
program state: the seed, the state after every store to `$DD00`, `$DD02`, `$D018`, `$D011` or
`$D016`, and the state after every copy onto one of them. Values that never share a state are
never combined. A store followed in its block by another store to one of the five registers is
a step of one change, not a layout the screen shows.

Interrupts: a register stored on another side (mainline against a handler, one handler against
another) can hold that side's value in this side's state, so those values are added to the
state's own (never to the register the state's own store just set).

A register a state holds without knowing it (the oracle lost it over a call it could not follow)
is one of the values the program ever gives it, when every store to it is known. A field a store
sets to a value whose bits are not known stays unknown in the layout: it supports no `vic:`
sink, and an unknown bank selects all four banks without support. Every unknown is an
`unknown.vic_layout` entry naming the store.

Records: `vic_layout_fact` per distinct layout (contexts and sites merged), `vic_bank` per
selected bank, `vic_exclusion` per range of a selected bank where the VIC sees no RAM (the
character ROM in banks 0 and 2, the cartridge's ROMH in Ultimax mode), `vic_sprite` per store to
a sprite pointer slot of a layout.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import product
from typing import Any

from rc64 import kbdata
from rc64.analyze import hwfields as hw
from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.data import vic_readback, vic_seen
from rc64.analyze.data.vic import VicConfig
from rc64.analyze.state import banking
from rc64.analyze.state.reg_reach import SEED, SEED_ASYNC, RegReach
from rc64.analyze.state.sides import MAINLINE, ins_sides
from rc64.analyze.util import decoder, hx, image, parse_hex
from rc64.cpu.domain_abstract import AV
from rc64.cpu.state import AState
from rc64.store.records import Record, weakest

REGS = (0xDD00, 0xDD02, 0xD018, 0xD011, 0xD016)
MANY = 64
# instructions between a load and a store that leave A as it was
KEEPS_A = frozenset(
    {"sta", "stx", "sty", "ldx", "ldy", "inx", "iny", "dex", "dey", "tax", "tay", "nop"}
    | {"clc", "sec", "cld", "sei", "cli", "bit", "cmp", "cpx", "cpy", "inc", "dec", "pha", "php"}
)
Stores = dict[int, list[tuple[AV, AV, AState]]]
State = dict[int, list[hw.Pair]]  # register -> the known-bits values it has in one state


@dataclass(frozen=True)
class Layout:
    bank: int | None
    vm: int | None
    cb: int | None
    bmm: bool | None
    ecm: bool | None
    mcm: bool | None

    @property
    def id(self) -> str:
        def n(v: int | bool | None) -> str:
            return "?" if v is None else str(int(v))

        bank = "?" if self.bank is None else hx(self.bank)
        modes = n(self.bmm) + n(self.ecm) + n(self.mcm)
        return f"vic_layout:{bank}:vm{n(self.vm)}:cb{n(self.cb)}:{modes}"

    def unknown(self) -> list[str]:
        names = ("bank", "screen", "charset", "bitmap_mode", "ecm", "mcm")
        vals = (self.bank, self.vm, self.cb, self.bmm, self.ecm, self.mcm)
        return [n for n, v in zip(names, vals, strict=True) if v is None]

    def config(self) -> VicConfig | None:
        """The geometry of the known part: None without a bank, or with neither base known."""
        if self.bank is None:
            return None
        chars = self.cb is not None and self.bmm is not None
        if self.vm is None and not chars:
            return None
        d018 = hw.compose("screen", self.vm or 0) | hw.compose("charset", self.cb or 0)
        return VicConfig(self.bank, d018, bool(self.bmm), self.vm is not None, chars)


@dataclass
class Why:
    contexts: set[str] = field(default_factory=set)
    sites: set[int] = field(default_factory=set)
    copies: set[str] = field(default_factory=set)
    seed: bool = False
    # every way to this layout needs the start value of a register to survive until an
    # interrupt handler the program did not install runs
    weak: bool = True
    static: bool = False  # some way to it rests on static values alone
    traced: set[str] = field(default_factory=set)  # the authorities of runs' values it rests on


def _seed(cell: int) -> int:
    return kbdata.hexaddr(kbdata.table("post_boot")["cells"][f"${cell:04X}"])


def _layouts(st: State) -> set[Layout]:
    out: set[Layout] = set()
    for pra, ddr, d018, d011, d016 in product(*(st[r] for r in REGS)):
        out.add(
            Layout(
                hw.bank(pra, ddr),
                hw.of("screen", d018),
                hw.of("charset", d018),
                hw.flag("bmm", d011),
                hw.flag("ecm", d011),
                hw.flag("mcm", d016),
            )
        )
    return out


def _used(reg: int) -> int:
    return {
        0xDD00: hw.mask("bank"),
        0xDD02: hw.mask("bank"),
        0xD018: hw.mask("screen", "charset"),
        0xD011: hw.mask("bmm", "ecm"),
        0xD016: hw.mask("mcm"),
    }[reg]


def _trim(reg: int, ps: list[hw.Pair]) -> list[hw.Pair]:
    """Only the bits the layout reads, so a scroll value does not multiply the layouts."""
    u = _used(reg)
    return sorted({(v & u & ~m, m & u) for v, m in ps})


class VicLayout(Pass):
    name = "vic_layout"
    needs = frozenset({"state", "copy", "routine"})
    uses = frozenset(
        {"handler_root", "irq_handler", "block", "ins", "trace_value", "edge", "vector_value",
         "dispatch_table", "trace_transfer"}
    )  # fmt: skip
    produces = frozenset({"vic_bank", "vic_layout_fact", "vic_exclusion", "vic_sprite"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        hw.check()
        self.view = view
        self.env = view.artifact("oracle_env")
        self.stores: Stores = view.artifact("stores") or {}
        self.sides = ins_sides(view)
        self.dec = decoder(view)
        self.block_ins: dict[int, list[int]] = {}
        for b in view.of("block"):
            seq = [parse_hex(t) for t in b.data["ins"]]
            self.block_ins.update(dict.fromkeys(seq, seq))
        self.ins_auth = {parse_hex(r.data["addr"]): r.authority for r in view.of("ins")}
        seed_cells = (view.artifact("seed") or {}).get("cells", {})
        self.seed: State = {r: [(int(seed_cells.get(f"${r:04X}", _seed(r))), 0)] for r in REGS}
        found: dict[Layout, Why] = {}
        self.unknowns: set[tuple[int, int]] = set()
        self.seen_text: dict[tuple[int, int], tuple[str, str]] = {}

        for lay in _layouts({r: _trim(r, self.seed[r]) for r in REGS}):
            w0 = found.setdefault(lay, Why())
            w0.seed, w0.weak = True, False
        reach = RegReach(view, REGS, self.stores, self._hits)
        values = self._site_values()
        solved = vic_readback.readback(self, values, reach)
        other = self._by_side(values, solved)
        every = self._every(other)
        seen = vic_seen.seen(view, values, self.stores, self.seen_text, _trim)
        for site, st, written, copy in self._states():
            sides = self.sides.get(site, {MAINLINE})
            mine = {(site, r): seen[site, r] for r in written if (site, r) in seen}
            # (and the stores whose value a register this site does not write holds here)
            defs = reach.at(site) if seen else None
            for r in REGS:
                if defs and r not in written:
                    mine.update({(d, r): seen[d, r] for d in defs.get(r, ()) if (d, r) in seen})
            # the static values; then, where a run saw what an unknown store gave, the values
            # seen: their layouts sit beside the static ones, at the run's authority
            variants = [(values, "")]
            if mine:
                given = dict(values)
                given.update({k: ps for k, (_a, ps) in mine.items()})
                variants.append((given, weakest(*(a for a, _ps in mine.values()))))
            static: set[Layout] = set()
            got = reach.joint(site)
            joint: list[dict[int, frozenset[int]] | None] = [*got] if got else [None]
            for vals, auth in variants:
                # one state per set of definitions that reach the site together
                lays: set[Layout] = set()
                firm: set[Layout] = set()
                for defs in joint:
                    full, sure = self._full(site, st, written, vals, defs, other, every, sides)
                    lays |= _layouts(full)
                    firm |= _layouts(sure) if all(sure.values()) else set()
                for lay in lays - static:
                    w = found.setdefault(lay, Why())
                    w.contexts |= sides
                    w.sites.add(site)
                    w.weak = w.weak and lay not in firm
                    if copy:
                        w.copies.add(copy)
                    if auth:
                        w.traced.add(auth)
                    else:
                        w.static = True
                        static.add(lay)
        yield from self._emit(found)

    def _full(
        self,
        site: int,
        st: State,
        written: set[int],
        values: dict[tuple[int, int], list[hw.Pair]],
        defs: dict[int, frozenset[int]] | None,
        other: dict[int, dict[frozenset[str], list[hw.Pair]]],
        every: dict[int, list[hw.Pair] | None],
        sides: set[str],
    ) -> tuple[State, State]:
        """The registers' values after `site` (and those without the values only an early
        interrupt could leave)."""
        full: State = {}
        sure: State = {}
        for r in REGS:
            ps = strong = _trim(r, st[r])
            if r in written:
                kept = _trim(r, values.get((site, r), []))
                if kept and not any(m for _v, m in kept):
                    ps = strong = kept  # (a read-modify-write: `_readback`; a run's values)
                if any(m for _v, m in ps):
                    self.unknowns.add((site, r))
            else:
                # held, not written here: the values of the writes that can be the last
                # one before this site (which also tells a value only an early interrupt
                # could leave), else what the state knows, else any value the program
                # ever gives it
                held = self._held(r, defs, values)
                if held is not None:
                    ps, strong = held
                elif any(m for _v, m in ps):
                    ps = strong = every[r] or ps
                # a handler's stores can land at any time on another side; a store on
                # the main line reaches a handler through its entry (`RegReach`)
                for side, vals in other[r].items():
                    if side - frozenset(sides) - {MAINLINE}:
                        ps, strong = ps + vals, strong + vals
            full[r], sure[r] = _trim(r, ps), _trim(r, strong)
        return full, sure

    # states ----------------------------------------------------------------------------------

    def _hits(self, addr: AV) -> set[int]:
        m = addr.members(16)
        return set() if m is None else {a & 0xFFFF for a in m} & set(REGS)

    def _at(self, post: AState) -> State:
        if self.env is None:
            return {r: [(0, 0xFF)] for r in REGS}
        return {r: hw.pairs(post.cell(r, self.env)) for r in REGS}

    def _last_in_block(self) -> set[int]:
        """Store sites with no later store to a layout register in their block."""
        sites = {s for s, lst in self.stores.items() if any(self._hits(a) for a, _v, _p in lst)}
        out = set(sites)
        for b in self.view.of("block"):
            mine = [a for a in (parse_hex(t) for t in b.data["ins"]) if a in sites]
            out -= set(mine[:-1])
        return out

    def _copies(self) -> list[tuple[str, dict[int, int], list[int]]]:
        """Per copy of image bytes that covers a register: its id, register -> byte, sites."""
        img = image(self.view)
        out: list[tuple[str, dict[int, int], list[int]]] = []
        for c in self.view.of("copy"):
            d0, d1 = parse_hex(c.data["dst"]), parse_hex(c.data["dst_end"])
            src = parse_hex(c.data["src"])
            got = {
                reg: img.read(src + reg - d0)
                for reg in REGS
                if d0 <= reg < d1 and img.loaded(src + reg - d0)
            }
            if got:
                out.append((c.id, got, [parse_hex(s) for s in c.data.get("sites", [])]))
        return out

    def _states(self) -> list[tuple[int, State, set[int], str]]:
        """(site, registers after it, the registers it wrote, copy id) for every store and copy
        that sets a layout register."""
        out: list[tuple[int, State, set[int], str]] = []
        last = self._last_in_block()
        copy_sites = {s for _c, _g, sites in self._copies() for s in sites}
        for site, lst in sorted(self.stores.items()):
            if site not in last or site in copy_sites:
                continue
            for addr, _v, post in lst:
                hit = self._hits(addr)
                if hit:
                    out.append((site, self._at(post), hit, ""))
        for cid, got, sites in self._copies():
            posts = [post for s in sites for _a, _v, post in self.stores.get(s, [])]
            base: State = self._at(posts[0]) if len(posts) == 1 else {r: [(0, 0xFF)] for r in REGS}
            st = {**base, **{r: [(v, 0)] for r, v in got.items()}}
            for s in sites[:1] or [parse_hex(cid.split(":")[1])]:
                out.append((s, st, set(got), cid))
        return out

    def _site_values(self) -> dict[tuple[int, int], list[hw.Pair]]:
        """(store site, register) -> the values that store gives the register."""
        out: dict[tuple[int, int], list[hw.Pair]] = {}
        for site, lst in self.stores.items():
            for addr, v, _post in lst:
                for r in self._hits(addr):
                    out.setdefault((site, r), []).extend(hw.pairs(v))
        for _cid, got, sites in self._copies():
            for s in sites:
                for r, byte in got.items():
                    out[s, r] = [(byte, 0)]
        return out

    def _held(
        self,
        reg: int,
        defs: dict[int, frozenset[int]] | None,
        values: dict[tuple[int, int], list[hw.Pair]],
    ) -> tuple[list[hw.Pair], list[hw.Pair]] | None:
        """The values `reg` can hold given the writes that reach a site, and those of them
        that do not rest on `SEED_ASYNC`; None when the site was not reached by the analysis
        or one of those writes has an unknown value."""
        if defs is None or not defs.get(reg):
            return None
        out: list[hw.Pair] = []
        strong: list[hw.Pair] = []
        for d in sorted(defs[reg]):
            ps = self.seed[reg] if d in (SEED, SEED_ASYNC) else values.get((d, reg))
            if not ps or any(m for _v, m in _trim(reg, ps)):
                return None
            out += ps
            if d != SEED_ASYNC:
                strong += ps
        return _trim(reg, out), _trim(reg, strong)

    def _by_side(
        self, values: dict[tuple[int, int], list[hw.Pair]], solved: set[tuple[int, int]]
    ) -> dict[int, dict[frozenset[str], list[hw.Pair]]]:
        """Register -> side set -> every value stored to it by sites of that side set (a
        read-modify-write store `_readback` solved: the values it found)."""
        out: dict[int, dict[frozenset[str], list[hw.Pair]]] = {r: {} for r in REGS}
        for site, lst in self.stores.items():
            side = frozenset(self.sides.get(site, {MAINLINE}))
            for r in sorted({r for k in solved if k[0] == site for r in (k[1],)}):
                out[r].setdefault(side, []).extend(values[site, r])
            for addr, v, _post in lst:
                for r in self._hits(addr):
                    if (site, r) not in solved:
                        out[r].setdefault(side, []).extend(hw.pairs(v))
        for _cid, got, sites in self._copies():
            for s in sites[:1]:
                side = frozenset(self.sides.get(s, {MAINLINE}))
                for r, byte in got.items():
                    out[r].setdefault(side, []).append((byte, 0))
        return out

    def _every(
        self, by_side: dict[int, dict[frozenset[str], list[hw.Pair]]]
    ) -> dict[int, list[hw.Pair] | None]:
        """Register -> every value it can hold (the seed and all that is stored or copied
        there), None when some store's value is not known."""
        out: dict[int, list[hw.Pair] | None] = {}
        for r in REGS:
            ps = _trim(r, self.seed[r] + [p for vals in by_side[r].values() for p in vals])
            out[r] = None if any(m for _v, m in ps) else ps
        return out

    # records ---------------------------------------------------------------------------------

    def _authority(self, w: Why) -> str:
        if not w.sites:
            return "observed" if image(self.view).format == "vsf" else "derived"
        if w.weak or all(self.ins_auth.get(s) == "inferred" for s in w.sites):
            return "inferred"
        if w.traced and not w.static:
            # only a run's values give it: no stronger than the weakest of those runs
            return "inferred" if "inferred" in w.traced else "observed"
        return "derived"

    def _emit(self, found: dict[Layout, Why]) -> Iterable[Record]:
        ultimax = banking.LINES["exrom"] == 1 and banking.LINES["game"] == 0
        selected: dict[int, dict[str, set[str] | bool]] = {}
        order = sorted(found, key=lambda lay: lay.id)
        for lay in order:
            w = found[lay]
            cfg = lay.config()
            text = cfg is not None and cfg.has_chars and not cfg.bitmap_mode
            data = {
                "bank": None if lay.bank is None else hx(lay.bank),
                "screen": hx(cfg.screen) if cfg is not None and cfg.has_screen else None,
                "charset": hx(cfg.charset) if cfg is not None and text else None,
                "bitmap": (
                    hx(cfg.bitmap)
                    if cfg is not None and cfg.has_chars and cfg.bitmap_mode
                    else None
                ),
                "charset_rom": bool(cfg is not None and text and cfg.charset_is_rom()),
                "vm": lay.vm,
                "cb": lay.cb,
                "bitmap_mode": lay.bmm,
                "ecm": lay.ecm,
                "mcm": lay.mcm,
                "unknown": lay.unknown(),
                "contexts": sorted(w.contexts) or [MAINLINE],
                "sites": [hx(s) for s in sorted(w.sites)],
                "copies": sorted(w.copies),
                "seed": w.seed,
            }
            if w.weak:
                data["weak"] = "only if an interrupt runs before the program sets the register"
            if w.traced and not w.static:
                # (what it supports is a guess as well: `configs(firm=True)` leaves it out)
                data["seen"] = "only a run's values at the store give it"
            sup = [f"ins:{hx(s)}" for s in sorted(w.sites) if s in self.ins_auth]
            yield self.rec(
                "vic_layout_fact", lay.id, self._authority(w), data, sup + sorted(w.copies)
            )
            for b in [lay.bank] if lay.bank is not None else hw.banks():
                sel = selected.setdefault(b, {"layouts": set(), "support": False})
                sel["layouts"].add(lay.id)  # type: ignore[union-attr]
                sel["support"] = bool(sel["support"]) or lay.bank is not None
        for b, sel in sorted(selected.items()):
            lays = sorted(sel["layouts"])  # type: ignore[arg-type]
            inferred = all(
                self._authority(found[lay]) == "inferred" for lay in order if lay.id in lays
            )
            yield self.rec(
                "vic_bank",
                f"vic_bank:{hx(b)}",
                "inferred" if inferred else "derived",
                {"bank": hx(b), "support": bool(sel["support"]), "layouts": lays},
                lays,
            )
            zones: list[tuple[int, int, str, int | None]] = []
            if ultimax:
                if b != 0xC000:
                    zones.append((b + 0x3000, b + 0x4000, "the cartridge's ROMH (Ultimax)", 0xF000))
            elif b in (0x0000, 0x8000):
                zones.append((b + 0x1000, b + 0x2000, "the character ROM", None))
            for s, e, why, maps in zones:
                zd = {"bank": hx(b), "start": hx(s), "end": hx(e), "reason": why}
                if maps is not None:
                    zd["maps_to"] = hx(maps)
                yield self.rec(
                    "vic_exclusion", f"vic_exclusion:{hx(s)}", "derived", zd, [f"vic_bank:{hx(b)}"]
                )
        yield from self._sprites(found)
        for site, r in sorted(self.unknowns):
            saw, by = self.seen_text.get((site, r), ("", ""))
            yield self.unknown(
                "register_value",
                f"{hx(site)}:{hx(r)}",
                f"the value stored to {hx(r)} at {hx(site)} is not known, so the layout it "
                "gives supports no screen, charset or bitmap"
                + (f" (a run saw {saw} there: that layout is {by})" if saw else ""),
                "a `value` directive for the register at this site, or a trace of the store",
                supports=[f"ins:{hx(site)}"] if site in self.ins_auth else [],
                detail={"seen": saw, "authority": by} if saw else None,
            )
        if len(found) > MANY:
            yield self.unknown(
                "many_layouts",
                "program",
                f"{len(found)} distinct VIC layouts (all kept)",
                "check the stores to $D018 and $DD00 for values the oracle joins too widely",
            )

    def _bit(self, meaning: str, post: AState, n: int) -> bool | None:
        av = post.cell(hw.FIELDS[meaning][0], self.env)
        return hw.flag(meaning, hw.pairs(av, 1)[0], n)

    def _sprites(self, found: dict[Layout, Why]) -> Iterable[Record]:
        slots: dict[int, tuple[VicConfig, int, list[str]]] = {}
        for lay in sorted(found, key=lambda lay: lay.id):
            cfg = lay.config()
            w = found[lay]
            seen_only = w.traced and not w.static
            if cfg is None or not cfg.has_screen or (w.weak and not w.seed) or seen_only:
                continue
            for n, a in enumerate(cfg.sprite_slots):
                slots.setdefault(a, (cfg, n, []))[2].append(lay.id)
        # a copy of image bytes onto pointer slots (`lda ptrs,x / sta $07f8,x`) names its
        # shapes even though the stored value is "some table byte" to the oracle
        img = image(self.view)
        copied: dict[tuple[int, int], int] = {}
        for c in self.view.of("copy"):
            d0, d1 = parse_hex(c.data["dst"]), parse_hex(c.data["dst_end"])
            src = parse_hex(c.data["src"])
            for a in slots:
                if d0 <= a < d1 and img.loaded(src + a - d0):
                    for cs in c.data.get("sites", []):
                        copied[parse_hex(cs), a] = img.read(src + a - d0)
        got: dict[tuple[int, int], dict[str, Any]] = {}
        for site, lst in sorted(self.stores.items()):
            for addr, v, post in lst:
                m = addr.members(16)
                if m is None:
                    continue
                vm = v.members(8)
                for a in sorted({x & 0xFFFF for x in m}):
                    if a not in slots:
                        continue
                    cfg, n, lays = slots[a]
                    ptrs = {copied[site, a]} if vm is None and (site, a) in copied else vm
                    shapes = (
                        None
                        if ptrs is None
                        else {cfg.cpu_ranges(cfg.bank + (p & 0xFF) * 64, 64)[0][0] for p in ptrs}
                    )
                    en = mc = None
                    if self.env is not None:
                        en = self._bit("sprite_enable", post, n)
                        mc = self._bit("sprite_multicolour", post, n)
                    g = got.get((site, a))
                    if g is None:
                        got[site, a] = {"shapes": shapes, "enabled": en, "multicolour": mc}
                        continue
                    # the same store in another calling context
                    g["shapes"] = (
                        None if shapes is None or g["shapes"] is None else g["shapes"] | shapes
                    )
                    g["enabled"] = en if g["enabled"] == en else None
                    g["multicolour"] = mc if g["multicolour"] == mc else None
        for (site, a), g in sorted(got.items()):
            cfg, n, lays = slots[a]
            yield self.rec(
                "vic_sprite",
                f"vic_sprite:{hx(site)}:{hx(a)}",
                self.ins_auth.get(site, "derived"),
                {
                    "site": hx(site),
                    "addr": hx(a),
                    "slot": n,
                    "screen": hx(cfg.screen),
                    "bank": hx(cfg.bank),
                    "shapes": None if g["shapes"] is None else [hx(x) for x in sorted(g["shapes"])],
                    "enabled": g["enabled"],
                    "multicolour": g["multicolour"],
                    "layouts": lays,
                },
                ([f"ins:{hx(site)}"] if site in self.ins_auth else []) + lays,
            )

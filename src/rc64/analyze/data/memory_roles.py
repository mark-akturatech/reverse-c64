"""The `memory_roles` pass: what every operand touches, under the machine state at its site.

Each access resolves, by address, access kind and the banking port at the instruction, to one
role: an I/O register (mirrors folded to the base register, indexed accesses expanded per
register), colour RAM, RAM under I/O, the character ROM, a KERNAL or BASIC ROM location, RAM under
ROM, a screen cell, a sprite pointer slot, a charset or bitmap byte the VIC reads, a sprite shape
byte, a vector cell, a patched operand, or a program variable. Names come from the KB.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64 import kbdata
from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.data.io_view import chip_site, fold_io, guessed, in_io
from rc64.analyze.data.vic import VicConfig, configs, sprite_shapes
from rc64.analyze.state import banking
from rc64.analyze.state.banking import layers
from rc64.analyze.util import hx, parse_hex, runs
from rc64.cpu.domain_abstract import AV
from rc64.store.records import Record

EXPAND_MAX = 32  # an indexed I/O access over at most this many registers is listed per register


# roles that say nothing about what the bytes are
PLAIN = ("variable", "ram_under_rom", "ram_or_rom")


class MemoryRoles(Pass):
    name = "memory_roles"
    needs = frozenset({"xref", "state", "vic_layout_fact"})
    uses = frozenset({"vector_cell", "patched_ins", "pointer_store"})
    produces = frozenset({"role"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        self.syms = kbdata.symbols()
        ports: dict[int, AV] = view.artifact("ports") or {}
        seed = view.artifact("seed") or {}
        from rc64.cpu import domain_abstract as d

        default_port = d.const(banking.seed_port(seed.get("cells", {})))
        cfgs = configs(view, firm=True)
        self.cfgs = cfgs
        self._roles: dict[tuple[int, AV, str, bool], tuple[str, str | None, int | None]] = {}
        self.shapes = set(sprite_shapes(view))
        self.vectors = {parse_hex(v.data["cell"]) for v in view.of("vector_cell")}
        self.vectors |= {c + 1 for c in self.vectors}
        self.patched = {parse_hex(p.data["cell"]) for p in view.of("patched_ins")}
        # stores through a pointer loaded from a table: `accessors` knows where they land
        landed = {p.data["site"]: p for p in view.of("pointer_store")}
        for x in view.of("xref"):
            dd = x.data
            if dd["mn"] in ("jmp", "jsr") and dd["mode"] == "abs":
                continue
            site = parse_hex(dd["site"])
            port = ports.get(site, default_port)
            access = "write" if dd["kind"] == "write" else "read"
            addrs = [a for lo, hi in dd["ranges"] for a in range(parse_hex(lo), parse_hex(hi))]
            src: Record = x
            ps = landed.get(dd["site"])
            if not addrs and ps is not None:
                n = int(ps.data["len"])
                if ps.data.get("advance"):
                    n = min(n, *ps.data["advance"])  # (the next pass starts there)
                addrs = sorted(
                    {a for s0 in ps.data["starts"] for a in range(parse_hex(s0), parse_hex(s0) + n)}
                )
                addrs = [a for a in addrs if a <= 0xFFFF]
                src = ps
            if not addrs:
                continue
            # a 64-aligned area filled a shape at a time, 64 bytes on for the next: sprite
            # shapes, though no sprite pointer was seen to name these (a guess)
            area = (
                src is ps
                and ps.data.get("advance") == [64]
                and all(parse_hex(s0) % 64 == 0 for s0 in ps.data["starts"])
            )
            chips = chip_site(dd)  # (under a port not known too: `io_view`)
            guess = guessed(dd)
            io_port = d.of(set(dd["named_port"])) if guess else port
            groups: dict[tuple[str, str | None, int | None], list[int]] = {}
            for a in addrs:
                role, name, base = self._role(a, io_port if in_io(a) else port, access, chips)
                if area and role in PLAIN:
                    role = "sprite_shape"
                groups.setdefault((role, name, base), []).append(a)
            many = len(groups) > EXPAND_MAX
            for (role, name, base), cells in sorted(
                groups.items(), key=lambda g: (min(g[1]), g[0][0])
            ):
                for s, e in runs(cells):
                    data: dict[str, Any] = {
                        "site": hx(site),
                        "start": hx(s),
                        "end": hx(e),
                        "role": role,
                        "access": dd["kind"],
                    }
                    if name:
                        data["name"] = name
                    if base is not None and base != s:
                        data["mirror_of"] = hx(base)
                    io = guess and in_io(s)
                    if io and dd["io"] == "mixed":
                        data["also"] = "ram_under_io"
                    yield self.rec(
                        "role",
                        f"role:{hx(site)}:{hx(s)}",
                        "inferred" if io else src.authority,
                        data,
                        [src.id],
                    )
                if many:
                    break

    def _role(
        self, a: int, port: AV, access: str, chips: bool
    ) -> tuple[str, str | None, int | None]:
        # (asked once per address of every range each instruction touches: mostly repeats)
        key = (a, port, access, chips)
        got = self._roles.get(key)
        if got is None:
            got = self._roles[key] = self._role_of(a, port, access, chips)
        return got

    def _role_of(
        self, a: int, port: AV, access: str, chips: bool
    ) -> tuple[str, str | None, int | None]:
        lays = layers(port, a, access)
        lay = next(iter(lays)) if len(lays) == 1 else "io" if chips and in_io(a) else None
        if lay == "io":
            base, chip = fold_io(a)
            if chip == "colour":
                return "colour_ram", "COLRAM" if a == 0xD800 else None, None
            if chip is None:
                return "io_register", self.syms.get(a), None
            return f"{chip}_register", self.syms.get(base), base
        if lay == "charrom":
            return "character_rom", None, None
        if lay in ("kernal", "basic"):
            return f"{lay}_rom", self.syms.get(a), None
        if 0xD000 <= a < 0xE000 and lay == "ram":
            under = "ram_under_io"
        elif 0xA000 <= a < 0xC000 or a >= 0xE000:
            under = "ram_under_rom" if lay == "ram" else "ram_or_rom"
        else:
            under = ""
        if a in self.vectors:
            return "vector", self.syms.get(a & 0xFFFE) or self.syms.get(a), None
        if a in self.patched:
            return "patched_operand", None, None
        for c in self.cfgs:
            if c.has_screen and c.screen <= a < c.screen + 1000:
                return "screen", None, None
            if c.has_screen and a in c.sprite_slots:
                return "sprite_pointer", None, None
            if not c.has_chars:
                continue
            if c.bitmap_mode:
                # (the 8000 bytes the VIC shows; the 192 after them are free memory)
                if c.bitmap <= a < c.bitmap + 0x1F40:
                    return "bitmap", None, None
            elif not c.charset_is_rom() and c.charset <= a < c.charset + 0x800:
                return "charset", None, None
        if any(s <= a < s + 64 for s in self.shapes):
            return "sprite_shape", None, None
        if under:
            return under, None, None
        return "variable", self.syms.get(a) if a < 0x400 else None, None


__all__ = ["MemoryRoles", "VicConfig", "fold_io"]

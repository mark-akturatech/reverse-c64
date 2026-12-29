"""The `entries` pass: every program entry with its source and authority.

Executed code (the `trace_exec` records) adds entries in two ways: an entry another source
gives that a run executed is named as executed (`observed` from a VICE run, so it is proven),
and each point where execution entered code no entry leads to becomes one (the walk's
`exec_head` records). The other executed instructions are not entries (each would be a
routine): the walk reaches them from these. A simulated run's are `inferred`, the standing of
an island promotion.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64.analyze import trace_use
from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.code.address_tables import walkable
from rc64.analyze.code.stack_entries import entries_from_stack
from rc64.analyze.load import context
from rc64.analyze.state import banking
from rc64.analyze.util import hx, image, parse_hex, program_mask
from rc64.store.records import Record

KERNAL_DEFAULTS = {0xEA31, 0xEA7E, 0xFE47, 0xFE43, 0xFE66, 0xFE72}
# RAM vectors only a ROM jumps through, and the ROM areas mapped whenever it does: BASIC's
# (`$0300-$030B`, BASIC on means the KERNAL is on too) and the KERNAL's (`$0314-$0333`)
ROM_VECTORS = (
    (0x0300, 0x030C, ((0xA000, 0xC000), (0xE000, 0x10000))),
    (0x0314, 0x0334, ((0xE000, 0x10000),)),
)


def rom_dispatched(cell: int, target: int) -> bool:
    """A vector cell a ROM jumps through, holding an address in a ROM that is mapped when it
    does: the target is that ROM, never the RAM under it, whatever other states bank it out."""
    for lo, hi, areas in ROM_VECTORS:
        if lo <= cell < hi:
            return any(a <= target < b for a, b in areas)
    return False


HW_VECTORS = {
    0x0314: "irq",
    0x0316: "brk",
    0x0318: "nmi",
    0xFFFA: "nmi",
    0xFFFC: "reset",
    0xFFFE: "irq",
}
_RANK = {"inferred": 0, "derived": 1, "observed": 2}
# the BASIC and KERNAL RAM vectors a program loaded over them can take control through, during
# or right after `LOAD` (ISTOP in the load loop, IMAIN and the I/O vectors after it, the IRQ
# while it runs): $0300-$030B and $0314-$0333 (not the register save cells or the USR jump)
RAM_VECTORS = (*range(0x0300, 0x030C, 2), *range(0x0314, 0x0334, 2))


def autostart_vectors(img: Any) -> list[tuple[int, int]]:
    """(vector, target) for each RAM vector a PRG's own bytes cover with an address inside the
    PRG: started there whichever fires first (the order depends on the load's timing)."""
    if img.format != "prg" or img.load_address is None:
        return []
    start, end = img.load_address, img.load_address + len(img.raw) - 2
    out = []
    for vec in RAM_VECTORS:
        if start <= vec and vec + 1 < end:
            t = img.read(vec) | img.read(vec + 1) << 8
            if start <= t < end:
                out.append((vec, t))
    return out


def _inside_proven(view: StoreView) -> set[int]:
    """The bytes after the first of every proven instruction (last round's `ins`)."""
    inside: set[int] = set()
    for i in view.of("ins"):
        if i.authority != "inferred":
            a0 = parse_hex(i.data["addr"])
            inside.update(range(a0 + 1, a0 + int(i.data["len"])))
    return inside


class Entries(Pass):
    name = "entries"
    needs = frozenset({"image", "seed_state", "sys_entry", "pinned"})
    uses = frozenset(
        {
            "vector_value",
            "island_promotion",
            "state_port",
            "stack_return",
            "table_cand",
            "island",
            "proposal_claim",
            "signature_match",
            "ins",
            "part_context",
            "part_entry",
            "ram_window",
        }
        | trace_use.READS
        | {"exec_head"}
    )
    produces = frozenset({"entry"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        img = image(view)
        found: dict[int, list[tuple[str, str, str, str]]] = {}  # addr -> (source, auth, kind, id)

        def add(a: int, source: str, auth: str, kind: str, rid: str = "") -> None:
            found.setdefault(a & 0xFFFF, []).append((source, auth, kind, rid))

        part = context.of(view)
        if part is not None and not part.decode:
            return  # a data part: loaded, never run (no transfer into it): no entry at all
        for e in part.entries if part is not None else ():
            # where the program that loads this part enters it (its transfers and entries
            # into the part's range): `derived` when that program's record is
            at, why = parse_hex(e["addr"]), f"loaded_by:{e['why']}"
            add(at, why, e["authority"], e["kind"], "part_context:main")
        for p in view.of("part_entry"):
            # a part's call into this program (`part_entries`)
            add(parse_hex(p.data["addr"]), "part_call", p.authority, p.data["kind"], p.id)
        for p in view.of("pinned"):
            if p.data["kind"] in ("entry", "force_code"):
                add(parse_hex(p.data["addr"]), "directive", "derived", "program", p.id)
        for s in view.of("sys_entry"):
            add(parse_hex(s.data["addr"]), "basic_sys", "derived", "program", s.id)
        for vec, t in autostart_vectors(img):
            kind = "handler" if vec in HW_VECTORS else "program"
            add(t, f"autostart_vector_{hx(vec)}", "derived", kind, "image:main")
        seed = view.artifact("seed") or {}
        if img.format == "vsf":
            # a machine rc64 unpack made is our run, not an emulator's: derived, not observed
            seen = "derived" if seed.get("origin") else "observed"
            cpu = seed.get("cpu", {})
            if cpu and not seed.get("pc_in_rom"):
                add(int(cpu["pc"]), "snapshot_pc", seen, "program", "seed:main")
            cells = seed.get("cells", {})
            ram_top = self._ram_at_e000(view, banking.seed_port(cells))
            inside = _inside_proven(view) if ram_top == "maybe" else set()
            for vec in HW_VECTORS:
                if vec >= 0xFFFA and not ram_top:
                    continue  # the CPU reads these from the KERNAL: the RAM words are stale
                # a port only unknown there (no state proves HIRAM clear) may still map the
                # KERNAL: the RAM word is a possible vector, never a proven one
                vauth = seen if vec < 0xFFFA or ram_top == "proven" else "inferred"
                lo, hi = cells.get(hx(vec)), cells.get(hx(vec + 1))
                if lo is None or hi is None:
                    continue
                t = int(lo) | int(hi) << 8
                if t in KERNAL_DEFAULTS or t < 0x0200 or not img.loaded(t):
                    continue
                if vauth == "inferred" and t in inside:
                    # a possible vector into the operand of a proven instruction: no interrupt
                    # is taken there (the RAM word is stale, its "handler" junk that would wipe
                    # registers and cells everywhere it may come in)
                    continue
                add(t, f"snapshot_vector_{hx(vec)}", vauth, "handler", "seed:main")
        if img.cart is not None:
            yield from self._cart_entries(img, add)
        if img.tune is not None:
            # a tune is called by a player harness the file does not hold: init with the song
            # number in A, then play once a frame (none when the tune installs its own IRQ)
            add(int(img.tune["init"]), "sid_init", "derived", "program", "seed:main")
            if img.tune["play"]:
                add(int(img.tune["play"]), "sid_play", "derived", "program", "seed:main")
        mask = program_mask(view)
        for v in view.of("vector_value"):
            t = parse_hex(v.data["target"])
            cell = v.data["cell"]
            if cell.startswith("$") and rom_dispatched(parse_hex(cell), t):
                continue  # the ROM that jumps through the cell is mapped: its target is ROM
            if img.loaded(t) and not mask[t]:
                # the ROM or I/O the banking maps there (a snapshot holds RAM under them): a
                # call through the vector is the walker's external edge, never a walk start
                continue
            kind = "handler" if v.data.get("hardware") else "dispatch"
            add(t, f"vector:{v.data['cell']}", v.authority, kind, v.id)
        for p in view.of("island_promotion"):
            add(parse_hex(p.data["addr"]), "island_reference", p.authority, "dispatch", p.id)
        # snapshot stack return addresses (proven) and address-table targets (inferred only)
        for a, rid in entries_from_stack(view):
            add(a, "stack_return", "derived", "program", rid)
        for a, rid in walkable(view):
            add(a, "address_table", "inferred", "dispatch", rid)
        # accepted `propose code`: an inferred entry, promoted only when another source agrees
        for c in view.of("proposal_claim"):
            if c.data["command"] == "code":
                add(parse_hex(c.data["start"]), "proposal", "inferred", "dispatch", c.id)
        # declared entries of a matched signature (a known player's init and play): inferred,
        # never proven by the match; promoted when walked code or a dispatch reaches them
        sigs = view.of("signature_match")
        if sigs:
            inside = _inside_proven(view)
            for m in sigs:
                for t in sorted(set(m.data.get("entries", {}).values())):
                    a = parse_hex(t)
                    if img.loaded(a) and a not in inside:
                        add(a, "signature", "inferred", "dispatch", m.id)
        ran = trace_use.ran(view)
        if ran is not trace_use.NONE:
            for a in sorted(found):
                if a in ran.fixed:
                    add(a, "trace_exec", "observed", "dispatch", ran.fixed[a][1])
                elif a in ran.weak:
                    add(a, "trace_exec_simulated", "inferred", "dispatch", ran.weak[a])
            for h in view.of("exec_head"):
                src = "trace_exec" if h.authority == "observed" else "trace_exec_simulated"
                add(parse_hex(h.data["addr"]), src, h.authority, "dispatch", h.id)
        if not found:
            yield self.unknown(
                "no_entry",
                "program",
                "no program entry: no BASIC SYS, no directive, no snapshot PC",
                "give the entry with `rc64 init --entry $XXXX`",
            )
        for a in sorted(found):
            srcs = found[a]
            auth = max((s[1] for s in srcs), key=_RANK.__getitem__)
            kinds = sorted({s[2] for s in srcs}, key=["program", "handler", "dispatch"].index)
            yield self.rec(
                "entry",
                f"entry:{hx(a)}",
                auth,
                {
                    "addr": hx(a),
                    "kind": kinds[0],
                    "sources": sorted({s[0] for s in srcs}),
                    "proven": auth != "inferred",
                },
                [s[3] for s in srcs if s[3]],
            )

    @staticmethod
    def _ram_at_e000(view: StoreView, seed_port: int) -> str:
        """Whether the CPU can see RAM at $E000-$FFFF: "proven" under the seed state or a
        reachable state with HIRAM clear, "maybe" where a reachable state's HIRAM is unknown,
        else ""."""
        if not seed_port & 2:
            return "proven"
        got = ""
        for r in view.of("state_port"):
            if r.authority == "inferred":
                continue  # a state only inferred code reaches proves nothing about the banking
            v = r.data["port"]
            if v == "?" or v.startswith("%"):
                if v == "?" or v[-2] == "x":
                    got = "maybe"
                elif v[-2] == "0":
                    return "proven"
                continue
            vals = [int(x, 16) for x in v.strip("{}").replace("$", "").split(",") if x]
            if all(not x & 2 for x in vals):
                return "proven"
            if any(not x & 2 for x in vals):
                got = "maybe"
        return got

    def _cart_entries(self, img: Any, add: Any) -> Iterable[Record]:
        """CBM80: cold start at ($8000), warm start (NMI, RESTORE) at ($8002). Ultimax: the
        CPU vectors at $FFFA-$FFFF come from the cartridge itself."""
        cart = img.cart
        ultimax = cart["exrom"] == 1 and cart["game"] == 0
        if ultimax:
            vecs = [(0xFFFC, "ultimax_reset", "program"), (0xFFFE, "ultimax_irq", "handler")]
            vecs.append((0xFFFA, "ultimax_nmi", "handler"))
        elif img.read(0x8004) == 0xC3 and img.read(0x8005) == 0xC2:
            vecs = [(0x8000, "cbm80_cold", "program"), (0x8002, "cbm80_warm", "handler")]
        else:
            yield self.unknown(
                "no_cart_entry",
                "program",
                "cartridge without a CBM80 signature and not Ultimax: no start address",
                "give the entry with a directive",
            )
            return
        for cell, source, kind in vecs:
            if not (img.loaded(cell) and img.loaded(cell + 1)):
                continue
            t = img.read(cell) | img.read(cell + 1) << 8
            if img.loaded(t):
                add(t, source, "derived", kind, "cart:main")
            else:
                yield self.unknown(
                    "cart_vector_outside",
                    hx(cell),
                    f"{source} vector ${t:04X} points outside the cartridge image",
                    "nothing to do: the vector points into ROM or RAM the cartridge does not set",
                    "derived",
                )

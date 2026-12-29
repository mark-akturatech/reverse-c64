"""The `extent` pass: which bytes of a snapshot or cartridge belong to the program.

A PRG is the program by definition; a snapshot holds the whole machine and a cartridge is padded
to its ROM size, so here every byte gets one class, in this order of precedence:

- `program`     proven code, or a data object with derived evidence for its extent;
- `referenced`  inferred code or data, or an island something points at (an `island_ref`);
- `state`       memory the program needs but is not its source: zero page, the stack page, the
                system area $0200-$03FF, the screen the seed's VIC configuration shows, and every
                cell a walked instruction reads or writes (variables, buffers);
- `fill`        a run of at least 16 equal bytes nothing above claims (padding, cleared memory);
- `rom_copy`    RAM equal to a ROM image;
- `stale`       an island nothing references, or RAM the program can never see (under a ROM or
                I/O it never banks out);
- `unexplained` everything else.

The keep set is `program`, `referenced` and `state`. It is a claim about what the program needs,
so it is `inferred`; `program`, `state` and `rom_copy` records are `derived`, the rest inferred.
This pass reads the finished analysis and feeds nothing back.
"""

from __future__ import annotations

from collections.abc import Iterable

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.data.vic import VicConfig, configs, unresolved_sprite_banks
from rc64.analyze.state.banking import layers
from rc64.analyze.util import hx, image, parse_hex, program_mask, runs
from rc64.store.records import Record

FILL_MIN = 16
KEEP = ("program", "referenced", "state", "unexplained")  # see rc64.pipeline.KEEP
AUTH = {"program": "derived", "state": "derived", "rom_copy": "derived"}
CLASSES = ("program", "referenced", "state", "fill", "rom_copy", "stale", "unexplained")


class Extent(Pass):
    name = "extent"
    stage = "finish"
    needs = frozenset({"object", "region_class", "seed_state"})
    uses = frozenset(
        {"xref", "island", "island_ref", "dead_code_class", "rom_copy", "ins", "ram_window"}
    )
    produces = frozenset({"extent", "keep_set"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        img = image(view)
        if img.format not in ("vsf", "crt", "cartrom"):
            return
        mask = program_mask(view)
        cls: list[str | None] = [None] * 0x10000
        why: dict[int, str] = {}

        def claim(s: int, e: int, c: str, reason: str) -> None:
            for a in range(max(0, s), min(e, 0x10000)):
                if cls[a] is None and img.loaded(a):
                    cls[a] = c
                    why.setdefault(a, reason)

        objects = view.of("object")
        islands = {i.id: i for i in view.of("island")}
        referenced = {r.data["island"] for r in view.of("island_ref")}
        # 1. program
        for o in objects:
            s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"])
            if o.data["class"] in ("code", "data") and o.authority != "inferred":
                claim(s, e, "program", f"{o.data['class']} {o.id}")
        # what the hardware reads without an instruction doing it: the CBM80 header the KERNAL
        # reset checks and jumps through, and the CPU vectors of an Ultimax cartridge
        if img.cart is not None:
            if img.cart["exrom"] == 1 and img.cart["game"] == 0:
                claim(0xFFFA, 0x10000, "program", "the CPU's NMI, reset and IRQ vectors")
            else:
                claim(0x8000, 0x8009, "program", "the CBM80 header (vectors and signature)")
        # 2. referenced
        for o in objects:
            s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"])
            # a detector's guess (padding, text, a sprite shape) is a kind, not a reference
            guess = bool(o.supports) and all(str(x).startswith("cand:") for x in o.supports)
            if o.data["class"] in ("code", "data") and not guess:
                claim(s, e, "referenced", f"inferred {o.data['class']} {o.id}")
        for iid in sorted(referenced):
            isl = islands.get(iid)
            if isl is not None:
                claim(parse_hex(isl.data["start"]), parse_hex(isl.data["end"]), "referenced", iid)
        # 3. state
        if img.format == "vsf":
            claim(0x0000, 0x0400, "state", "zero page, stack and system area")
        cfgs = configs(view)
        for cfg in cfgs:
            if not cfg.has_screen:
                continue
            for cs, ce in cfg.cpu_ranges(cfg.screen, 0x400):
                claim(cs, ce, "state", "the screen the VIC shows")
        for bank in unresolved_sprite_banks(view):
            # sprite pointers set at run time: any block of the VIC bank may be a shape
            for cs, ce in VicConfig.cpu_ranges(bank, 0x4000):
                if cs >= 0x0400:  # not zero page, stack or system area of bank 0
                    claim(cs, ce, "referenced", "sprite pointers set at run time (VIC bank)")
        ports = view.artifact("ports") or {}
        for x in view.of("xref"):
            if not x.data.get("bounded"):
                continue
            site = parse_hex(x.data["site"])
            port = ports.get(site)
            modes = ["read"] + (["write"] if x.data.get("kind") in ("write", "modify") else [])
            for lo, hi in x.data["ranges"]:
                s, e = parse_hex(lo), parse_hex(hi)
                if e - s > 0x400:
                    continue
                # only the bytes the access can reach as RAM: a store to a VIC register with
                # I/O banked in never touches the RAM beneath it
                ram = [a for a in range(s, e) if any("ram" in layers(port, a, m) for m in modes)]
                for rs, re_ in runs(ram):
                    claim(rs, re_, "state", f"accessed by {x.data['site']}")
        # 4. fill
        a = 0
        while a < 0x10000:
            if cls[a] is not None or not img.loaded(a):
                a += 1
                continue
            b, v = a, img.read(a)
            while b < 0x10000 and cls[b] is None and img.loaded(b) and img.read(b) == v:
                b += 1
            if b - a >= FILL_MIN:
                claim(a, b, "fill", f"{b - a} x ${v:02X}")
            a = max(b, a + 1)
        # 5. rom copies
        for r in view.of("rom_copy"):
            claim(parse_hex(r.data["start"]), parse_hex(r.data["end"]), "rom_copy", r.id)
        # 6. stale
        for d in view.of("dead_code_class"):
            isl = islands.get(d.data["island"])
            if isl is not None:
                s, e = parse_hex(isl.data["start"]), parse_hex(isl.data["end"])
                claim(s, e, "stale", d.data["class"])
        for a in range(0x10000):
            if cls[a] is None and img.loaded(a) and not mask[a]:
                cls[a], why[a] = "stale", "RAM the program never sees (under ROM or I/O)"
        # 7. everything else
        for a in range(0x10000):
            if cls[a] is None and img.loaded(a):
                cls[a], why[a] = "unexplained", "no evidence"
        yield from self._records(cls, why)

    def _records(self, cls: list[str | None], why: dict[int, str]) -> Iterable[Record]:
        totals = dict.fromkeys(CLASSES, 0)
        a = 0
        while a < 0x10000:
            c = cls[a]
            if c is None:
                a += 1
                continue
            b = a
            while b < 0x10000 and cls[b] == c:
                b += 1
            totals[c] += b - a
            yield self.rec(
                "extent",
                f"extent:{hx(a)}",
                AUTH.get(c, "inferred"),
                {"start": hx(a), "end": hx(b), "class": c, "bytes": b - a, "reason": why[a]},
            )
            a = b
        yield self.rec(
            "keep_set",
            "keep_set:main",
            "inferred",
            {
                "bytes": sum(totals[k] for k in KEEP),
                "by_class": {k: v for k, v in totals.items() if v},
                "classes": list(KEEP),
            },
        )

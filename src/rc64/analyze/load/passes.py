"""Load-stage passes: load, snapshot_state, region_map, directives (packer_probe is in
`packer`, trace_coverage and trace_state in `trace_passes`, probe_records in `probe_records`)."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from rc64 import kbdata
from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.load import context
from rc64.analyze.load.display import DisplayUse
from rc64.analyze.load.packer import PackerProbe, is_basic, sys_entry
from rc64.analyze.load.part_entries import PartEntries
from rc64.analyze.load.probe_records import ProbeRecords
from rc64.analyze.load.trace_passes import TraceCoverage, TraceState
from rc64.analyze.state import banking
from rc64.analyze.util import hx, image, parse_hex
from rc64.load import formats, roms
from rc64.load.image import Image
from rc64.store.records import Record

KERNAL_DEFAULT_VECTORS = {0xEA31, 0xEA7E, 0xFE47, 0xFE43, 0xFE66, 0xFE72, 0xF6ED, 0xF4A5}


class Load(Pass):
    name = "load"
    stage = "load"
    produces = frozenset({"image", "region", "cart", "disk", "part_context"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        img = formats.load(
            Path(ctx.input_name),
            ctx.input_bytes,
            ctx.setting("load", None),
            ctx.setting("boot_file", None),
        )
        view.artifacts["image"] = img
        # the cartridge lines decide the memory map for the whole run (1/1: no cartridge)
        cart = img.cart or {}
        banking.set_lines(int(cart.get("game", 1)), int(cart.get("exrom", 1)))
        regions = img.regions()
        yield self.rec(
            "image",
            "image:main",
            "observed",
            {
                "format": img.format,
                "load_address": hx(img.load_address) if img.load_address is not None else None,
                "sha256": img.source_sha256,
                "size": len(img.raw),
                "regions": [[hx(s), hx(e)] for s, e in regions],
            },
        )
        if img.cart is not None:
            yield self.rec(
                "cart",
                "cart:main",
                "observed" if img.cart["lines_from"] == "header" else "derived",
                dict(img.cart),
            )
        if img.container is not None:
            # a disk or tape image: the directory as read, every file whatever its type (the
            # image analysed is the boot file; no other pass reads the container)
            yield self.rec("disk", "disk:main", "observed", _program_signs(img, ctx.input_bytes))
        part = ctx.setting("context", None)
        if part is not None:
            # a part of a disk: the program that loads it, from `.rc64/context.json`
            pc = context.Context.from_json(part)
            view.artifacts["context"] = pc
            yield self.rec(
                "part_context",
                "part_context:main",
                str(pc.part.get("authority", "inferred")),
                {**pc.part, "decode": pc.decode, "ranges": part.get("ranges", [])},
            )
        for s, e in regions:
            yield self.rec(
                "region",
                f"region:{hx(s)}",
                "observed",
                {"start": hx(s), "end": hx(e), "bytes": e - s},
            )


def _program_signs(img: Image, data: bytes) -> dict[str, object]:
    """The container section with, per PRG at `$0801`, its BASIC `SYS` address and whether it
    is BASIC lines: what `part_loads` tells another program from raw bytes by (the files' bytes
    are read here only)."""
    box = dict(img.container or {})
    c = formats.container(data)
    files = []
    for f, e in zip(box["files"], c.entries, strict=True):
        prg = e.program()
        f = dict(f)
        if e.type == "PRG" and prg is not None and e.load_address == 0x0801:
            at = sys_entry(prg)
            f["basic_sys"] = hx(at) if at is not None else None
            f["basic"] = is_basic(prg)
        files.append(f)
    box["files"] = files
    return box


class SnapshotState(Pass):
    """The machine state the program starts in: the snapshot's, or the KB post-boot state."""

    name = "snapshot_state"
    stage = "load"
    needs = frozenset({"image"})
    produces = frozenset({"seed_state"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        img = image(view)
        if img.seed is not None:
            seed = dict(img.seed)
            auth, source = "observed", "snapshot"
            origin = seed.get("origin")
            if origin is not None and origin.get("route") == "boot_run":
                source = "boot_run"  # rc64 load booted the disk in VICE: observed, as a dump
            elif origin is not None:  # rc64 unpack ran the decruncher: our machine, not VICE's
                auth, source = "derived", "unpacked"
        elif img.cart is not None:
            ultimax = img.cart["exrom"] == 1 and img.cart["game"] == 0
            source = "ultimax_reset" if ultimax else "cbm80_reset"
            st = kbdata.table("cart_reset")["ultimax" if ultimax else "cbm80"]
            seed = {
                "cells": {k: parse_hex(v) for k, v in st["cells"].items()},
                "flags": st["flags"],
                "cpu": {k: parse_hex(v) for k, v in st["cpu"].items()},
            }
            auth = "derived"
        else:
            pb = kbdata.table("post_boot")
            seed = {
                "cells": {k: parse_hex(v) for k, v in pb["cells"].items()},
                "flags": pb["flags"],
                "cpu": {},
            }
            auth, source = "derived", "post_boot"
            part = context.of(view)
            if part is not None:
                # a part starts where the program that loads it enters it: the cells that
                # program's states agree on there (no boot run: BASIC never starts a part)
                seed = {
                    "cells": dict(part.seed.get("cells") or {}),
                    "flags": dict(part.seed.get("flags") or {}),
                    "cpu": {},
                }
                source = "part"
            elif img.tune is not None:
                seed["tune"] = dict(img.tune)  # a tune's fields: songs, speed, the strings
            elif img.format == "prg" and ctx.setting("boot", True):
                got = _booted(img.raw, ctx.directives.get("entries", []))
                if got is not None:
                    seed["boot"] = got
        seed["source"] = source
        view.artifacts["seed"] = seed
        yield self.rec("seed_state", "seed:main", auth, seed)


def _booted(prg: bytes, pins: list[str]) -> dict[str, object] | None:
    """The cells and registers power-on, `LOAD` and `RUN` leave at the program's first
    instruction (`rc64.trace.boot`): `RUN` to the BASIC `SYS`, else a typed `SYS` to the first
    directive entry; None when there is neither."""
    from rc64.trace import boot  # noqa: PLC0415

    sys_at = sys_entry(prg)
    entry = sys_at if sys_at is not None else (parse_hex(pins[0]) if pins else None)
    if entry is None or len(prg) < 3:
        return None
    got = boot.booted(prg, entry, roms.locate().images, basic=sys_at is not None)
    out: dict[str, object] = {"entry": hx(entry), **got.to_json()}
    if got.reached:
        out["cells"] = {hx(a): v for a, v in sorted(got.cells.items())}
        out["cpu"] = got.cpu
        out["flags"] = {k.upper(): v for k, v in got.flags.items()}
    return out


class RegionMap(Pass):
    """Class every byte under the seed state; compare RAM under ROM with the ROM images."""

    name = "region_map"
    stage = "load"
    needs = frozenset({"image", "seed_state"})
    produces = frozenset({"region_class", "rom_copy", "rom_set"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        img = image(view)
        seed = view.artifact("seed")
        rs = roms.locate()
        view.artifacts["roms"] = rs
        if rs.found:
            yield self.rec(
                "rom_set", "rom_set:main", "observed", {"parts": rs.parts, "paths": rs.paths}
            )
        else:
            yield self.unknown(
                "no_rom_images",
                "rom_set",
                "no C64 ROM images found in " + ", ".join(rs.searched),
                "install VICE or set RC64_ROM_DIR",
                "observed",
            )
        port = banking.seed_port(seed["cells"]) & 7 if img.whole_memory else 7
        prog = bytearray(img.mask)
        classes: list[tuple[int, int, str]] = []

        def cls(a: int) -> str:
            if not img.mask[a]:
                return "not_loaded"
            if img.cart is not None:
                return "cart_rom"
            if not img.whole_memory:
                return "loaded_ram"
            if a < 0x100:
                return "zero_page"
            if a < 0x200:
                return "stack"
            got = banking.layer(port, a)
            if got == "io":
                return "io"
            return "rom_visible" if got in ("basic", "kernal", "charrom") else "loaded_ram"

        start, cur = 0, cls(0)
        for a in range(1, 0x10001):
            c = cls(a) if a < 0x10000 else None
            if c != cur:
                classes.append((start, a, cur))
                start, cur = a, c or ""
        part = context.of(view)
        for s, e in part.ranges if part is not None else ():
            # the loading program's bytes: not loaded here, never program (`context`)
            yield self.rec(
                "region_class",
                f"class:{hx(s)}",
                "inferred",
                {"start": hx(s), "end": hx(e), "class": "context"},
            )
        for s, e, c in classes:
            if c in ("rom_visible", "io"):
                for a in range(s, e):
                    prog[a] = 0
            if c != "not_loaded":
                yield self.rec(
                    "region_class",
                    f"class:{hx(s)}",
                    "observed" if img.format == "vsf" else "derived",
                    {"start": hx(s), "end": hx(e), "class": c},
                )
        view.artifacts["program_mask"] = prog
        if rs.found and img.whole_memory:
            yield from self._rom_copies(img, rs, port)

    def _rom_copies(self, img: Image, rs: roms.RomSet, port: int) -> Iterable[Record]:
        for kind, data in rs.images.items():
            base = roms.BASE[kind]
            same = sum(
                1 for i, b in enumerate(data) if img.mask[base + i] and img.data[base + i] == b
            )
            if same < len(data) * 0.9:
                continue
            patches = [
                hx(base + i)
                for i, b in enumerate(data)
                if img.mask[base + i] and img.data[base + i] != b
            ]
            yield self.rec(
                "rom_copy",
                f"rom_copy:{hx(base)}",
                "derived",
                {
                    "start": hx(base),
                    "end": hx(base + len(data)),
                    "rom": kind,
                    "part": rs.parts[kind],
                    "patches": patches[:256],
                    "patched": len(patches),
                },
            )


class Directives(Pass):
    """Human pins from .rc64/directives.json as claims no pass may override."""

    name = "directives"
    stage = "load"
    needs = frozenset({"image"})
    produces = frozenset({"pinned"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        d = ctx.directives
        for a in d.get("entries", []):
            yield self._pin("entry", parse_hex(a), {"addr": a})
        for a in d.get("force_code", []):
            yield self._pin("force_code", parse_hex(a), {"addr": a})
        for f in d.get("force_data", []):
            yield self._pin(
                "force_data",
                parse_hex(f["start"]),
                {
                    "start": f["start"],
                    "end": f["end"],
                    "data_kind": f.get("kind", "bytes"),
                    "stride": f.get("stride"),
                },
            )
        for f in d.get("ignore", []):
            yield self._pin("ignore", parse_hex(f["start"]), dict(f))
        for a in d.get("no_return", []):
            yield self._pin("no_return", parse_hex(a), {"addr": a})
        for f in d.get("inline_args", []):
            yield self._pin("inline_args", parse_hex(f["routine"]), dict(f))
        for f in d.get("flag", []):
            yield self._pin("flag", parse_hex(f["site"]), dict(f))

    def _pin(self, kind: str, addr: int, data: dict[str, object]) -> Record:
        return self.rec(
            "pinned",
            f"pinned:{kind}:{hx(addr)}",
            "derived",
            {"kind": kind, "basis": "directive", "pinned": True, **data},
        )


PASSES = [
    Load(),
    SnapshotState(),
    PackerProbe(),
    RegionMap(),
    Directives(),
    PartEntries(),
    TraceCoverage(),
    TraceState(),
    ProbeRecords(),
    DisplayUse(),
]

"""Run the whole no-AI pipeline on a purpose-built program from `tests/data/programs/`.

`run("name")` assembles `name.asm` with the pinned KickAssembler, makes a workspace in a temp dir,
analyses, builds and verifies it, and returns the records plus the gate result. Every test that
uses it also checks the byte-identical gate, so no rule can pass by breaking the round trip.
"""

from __future__ import annotations

import atexit
import functools
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rc64 import pipeline, toolchain
from rc64.analyze.runner import RunResult
from rc64.analyze.util import parse_hex
from rc64.load import roms, vsf
from rc64.store.records import Record
from rc64.store.workspace import Workspace

PROGRAMS = Path(__file__).parent / "data" / "programs"


@dataclass
class Ran:
    name: str
    ws: Workspace
    res: RunResult
    gate: str
    prg: bytes
    symbols: dict[str, int]

    def of(self, rtype: str) -> list[Record]:
        return self.res.view.of(rtype)

    def get(self, rid: str) -> Record | None:
        return self.res.view.get(rid)

    def sym(self, name: str) -> int:
        return self.symbols[name]

    def objects_at(self, a: int) -> list[Record]:
        return [
            o
            for o in self.of("object")
            if parse_hex(o.data["start"]) <= a < parse_hex(o.data["end"])
        ]

    def obj(self, a: int) -> Record:
        (o,) = self.objects_at(a)
        return o

    def main_asm(self, orig: bool = False) -> str:
        """The whole rendered source: `main.asm` and every file it imports (with `orig`, the orig
        tree's, where every line carries its address)."""
        root = self.ws.root / "build" / "orig" if orig else self.ws.root
        files = [root / "main.asm", *sorted((root / "src").rglob("*.asm"))]
        files += sorted((root / "unprocessed").glob("*.asm"))
        return "\n".join(p.read_text() for p in files)

    def unknowns(self, kind: str | None = None) -> list[Record]:
        return [
            r
            for r in self.res.view.all()
            if r.type.startswith("unknown.") and (kind is None or r.data["kind"] == kind)
        ]

    def data(self, rtype: str) -> list[dict[str, Any]]:
        return [r.data for r in self.of(rtype)]


def _symbols(sym: Path) -> dict[str, int]:
    out: dict[str, int] = {}
    for line in sym.read_text().splitlines():
        parts = line.split()
        # KickAssembler: ".label name=$1234" (namespaces nest with braces; top level only)
        if len(parts) >= 2 and parts[0] == ".label" and "=" in parts[1]:
            name, _, val = parts[1].partition("=")
            try:
                out[name] = parse_hex(val)
            except ValueError:
                continue
    return out


def _copy(src: Path, tmp: Path) -> None:
    """The program and the shared `.inc` files it may `#import`."""
    shutil.copy(src, tmp / src.name)
    for inc in PROGRAMS.glob("*.inc"):
        shutil.copy(inc, tmp / inc.name)


def assemble(name: str) -> bytes:
    """`name.asm` assembled with the pinned KickAssembler: the PRG's bytes."""
    return assembled(name)[0]


@functools.cache
def assembled(name: str) -> tuple[bytes, dict[str, int]]:
    """`name.asm` assembled: the PRG's bytes and its top-level labels."""
    tmp = Path(tempfile.mkdtemp(prefix=f"rc64-asm-{name.replace('/', '-')}-"))
    atexit.register(shutil.rmtree, tmp, True)
    _copy(PROGRAMS / f"{name}.asm", tmp)
    b = toolchain.assemble(tmp / f"{name}.asm", tmp / "out")
    assert b.ok and b.prg is not None, f"{name}.asm does not assemble: {b.errors}"
    return b.prg.read_bytes(), _symbols(b.sym) if b.sym else {}


def _settings(src: Path, ws: Workspace) -> None:
    """`<name>.settings.json` beside a test program becomes the workspace's settings
    (`{data}` is tests/data)."""
    side = src.with_suffix(".settings.json")
    if not side.is_file():
        return
    import json  # noqa: PLC0415

    proj = ws.project()
    proj["settings"] = json.loads(side.read_text().replace("{data}", str(PROGRAMS.parent)))
    ws.write_json(ws.project_path, proj, "project")


@functools.cache
def run(name: str, *entries: int) -> Ran:
    src = PROGRAMS / f"{name}.asm"
    tmp = Path(tempfile.mkdtemp(prefix=f"rc64-prog-{name.replace('/', '-')}-"))
    if not os.environ.get("RC64_KEEP"):
        atexit.register(shutil.rmtree, tmp, True)
    else:
        print(f"{name}: workspace kept in {tmp}")
    _copy(src, tmp)
    b = toolchain.assemble(tmp / src.name, tmp / "out")
    assert b.ok and b.prg is not None, f"{name}.asm does not assemble: {b.errors}"
    prg = b.prg.read_bytes()
    syms = _symbols(b.sym) if b.sym else {}
    ws = Workspace(tmp / "ws")
    load = prg[0] | prg[1] << 8
    ws.init(b.prg, "prg", load, list(entries))
    _settings(src, ws)
    # no ROM images, whatever the machine has installed: a PRG's analysis does not use them,
    # and the results (record counts, open questions) are then the same everywhere
    # (a program that needs one brings a stand-in: `<name>.roms/` beside it)
    own = src.with_suffix(".roms")
    saved = roms.search_dirs
    roms.search_dirs = (lambda: [own]) if own.is_dir() else list
    try:
        res = pipeline.analyze(ws)
    finally:
        roms.search_dirs = saved
    errs = [e.data["message"] for e in res.view.of("integrity_error")]
    assert not errs, f"{name}: integrity errors {errs[:3]}"
    pipeline.build(ws)
    wv = pipeline.verify_workspace(ws)
    return Ran(name, ws, res, wv.result.status.name, prg, syms)


@functools.cache
def run_snapshot(
    name: str,
    pc: str = "start",
    port: int = 0x37,
    sp: int = 0xF6,
    fill: int = 0,
    entries: tuple[str, ...] = (),
    p: int | None = None,
    d018: int = 0,
) -> Ran:
    """`name.asm` loaded into a 64 KB machine (other RAM `fill`), saved as a VICE snapshot with
    PC at the label `pc` (and the status register `p`, the VIC's `$D018`), and run through the
    pipeline like a snapshot input (`entries`: the labels of more entry points)."""
    src = PROGRAMS / f"{name}.asm"
    tmp = Path(tempfile.mkdtemp(prefix=f"rc64-snap-{name}-"))
    if not os.environ.get("RC64_KEEP"):
        atexit.register(shutil.rmtree, tmp, True)
    else:
        print(f"{name}: workspace kept in {tmp}")
    _copy(src, tmp)
    b = toolchain.assemble(tmp / src.name, tmp / "out")
    assert b.ok and b.prg is not None, f"{name}.asm does not assemble: {b.errors}"
    prg = b.prg.read_bytes()
    syms = _symbols(b.sym) if b.sym else {}
    load = prg[0] | prg[1] << 8
    ram = bytearray([fill]) * 0x10000
    ram[load : load + len(prg) - 2] = prg[2:]
    snap = tmp / f"{name}.vsf"
    cpu = {"pc": syms[pc], "sp": sp} | ({"p": p} if p is not None else {})
    vic = bytes(0x18) + bytes([d018]) + bytes(64 - 0x19)
    snap.write_bytes(vsf.build(bytes(ram), cpu, port=(port, 0x2F), vic=vic))
    ws = Workspace(tmp / "ws")
    ws.init(snap, "vsf", None, [syms[e] for e in entries])
    saved = roms.search_dirs
    roms.search_dirs = list
    try:
        res = pipeline.analyze(ws)
    finally:
        roms.search_dirs = saved
    errs = [e.data["message"] for e in res.view.of("integrity_error")]
    assert not errs, f"{name}: integrity errors {errs[:3]}"
    pipeline.build(ws)
    wv = pipeline.verify_workspace(ws)
    return Ran(name, ws, res, wv.result.status.name, snap.read_bytes(), syms)


@functools.cache
def run_cart(name: str, exrom: int, game: int) -> Ran:
    """`name.asm` (one ROM chip, from its load address) as a generic `.crt` with the given
    lines, run through the pipeline like a cartridge input."""
    import struct  # noqa: PLC0415

    from rc64.load import crt  # noqa: PLC0415

    src = PROGRAMS / f"{name}.asm"
    tmp = Path(tempfile.mkdtemp(prefix=f"rc64-cart-{name}-"))
    if not os.environ.get("RC64_KEEP"):
        atexit.register(shutil.rmtree, tmp, True)
    _copy(src, tmp)
    b = toolchain.assemble(tmp / src.name, tmp / "out")
    assert b.ok and b.prg is not None, f"{name}.asm does not assemble: {b.errors}"
    prg = b.prg.read_bytes()
    syms = _symbols(b.sym) if b.sym else {}
    load, rom = prg[0] | prg[1] << 8, prg[2:]
    head = crt.MAGIC + struct.pack(">IHHBB", 0x40, 0x0100, 0, exrom, game)
    head += bytes(6) + name.upper().encode().ljust(32, b"\0")[:32]
    chip = b"CHIP" + struct.pack(">IHHHH", 16 + len(rom), 0, 0, load, len(rom)) + rom
    path = tmp / f"{name}.crt"
    path.write_bytes(head + chip)
    ws = Workspace(tmp / "ws")
    ws.init(path, "crt", None, [])
    saved = roms.search_dirs
    roms.search_dirs = list
    try:
        res = pipeline.analyze(ws)
    finally:
        roms.search_dirs = saved
    errs = [e.data["message"] for e in res.view.of("integrity_error")]
    assert not errs, f"{name}: integrity errors {errs[:3]}"
    pipeline.build(ws)
    wv = pipeline.verify_workspace(ws)
    return Ran(name, ws, res, wv.result.status.name, path.read_bytes(), syms)


def _fill(value: Any, syms: dict[str, int]) -> Any:
    """`{label}` and `{label+N}` in every string become `$XXXX` addresses."""
    import re  # noqa: PLC0415

    def sub(m: re.Match[str]) -> str:
        name, _, off = m.group(1).partition("+")
        return f"${(syms[name.strip()] + int(off or '0', 0)) & 0xFFFF:04X}"

    if isinstance(value, str):
        return re.sub(r"\{([A-Za-z_][\w ]*(?:\+\w+)?)\}", sub, value)
    if isinstance(value, list):
        return [_fill(v, syms) for v in value]
    if isinstance(value, dict):
        return {k: _fill(v, syms) for k, v in value.items()}
    return value


def proposals_from(base: Ran, raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Hand-written proposals with `{label}` placeholders, given their ids (`p:` digests); a
    `ref` of `#N` names the id of the N-th proposal of the list."""
    from rc64.proposals.commands import proposal_id  # noqa: PLC0415

    out: list[dict[str, Any]] = []
    for p in _fill(raw, base.symbols):
        p = {"args": {}, "evidence": [], **p}
        if str(p.get("ref", "")).startswith("#"):
            p["ref"] = out[int(p["ref"][1:])]["id"]
        p.setdefault("id", proposal_id(p))
        out.append(p)
    return out


def rerun(
    base: Ran,
    proposals: list[dict[str, Any]] | None = None,
    directives: dict[str, Any] | None = None,
    semantics: dict[str, Any] | None = None,
    use_cache: bool = False,
    root: Path | None = None,
) -> Ran:
    """Analyse a copy of `base`'s workspace again with proposals (see `proposals_from`),
    directives and semantics records added, then build and verify it."""
    import json  # noqa: PLC0415

    tmp = root or Path(tempfile.mkdtemp(prefix=f"rc64-re-{base.name}-"))
    if root is None and not os.environ.get("RC64_KEEP"):
        atexit.register(shutil.rmtree, tmp, True)
    if not (tmp / "ws").exists():
        shutil.copytree(base.ws.root, tmp / "ws")
    ws = Workspace(tmp / "ws")
    sem = {**ws.semantics(), **(semantics or {})}
    if proposals is not None:
        sem["_version"] = 2
        sem["_proposals"] = proposals_from(base, proposals)
    ws.write_json(ws.semantics_path, sem, "semantics")
    if directives is not None:
        d = {**ws.directives(), **_fill(directives, base.symbols)}
        ws.directives_path.write_text(json.dumps(d))
    saved = roms.search_dirs
    roms.search_dirs = list
    try:
        res = pipeline.analyze(ws, use_cache=use_cache)
    finally:
        roms.search_dirs = saved
    errs = [e.data["message"] for e in res.view.of("integrity_error")]
    assert not errs, f"{base.name}: integrity errors {errs[:3]}"
    pipeline.build(ws)
    wv = pipeline.verify_workspace(ws)
    return Ran(base.name, ws, res, wv.result.status.name, base.prg, base.symbols)


@functools.cache
def run_disk(files: tuple[tuple[str, str, str | bytes], ...], boot: str | None = None) -> Ran:
    """A D64 built by `disk_writer` from `files` (disk name, file type, and a test program's
    name to assemble or the file's bytes), run through the pipeline like `rc64 init` on a disk
    image: the boot file (`boot`, else the first PRG) is the program."""
    from disk_writer import F, image  # noqa: PLC0415
    from rc64.load import formats  # noqa: PLC0415

    tmp = Path(tempfile.mkdtemp(prefix="rc64-disk-"))
    if not os.environ.get("RC64_KEEP"):
        atexit.register(shutil.rmtree, tmp, True)
    else:
        print(f"disk: workspace kept in {tmp}")
    syms: dict[str, int] = {}
    made = []
    for name, kind, what in files:
        if isinstance(what, str):
            data, got = assembled(what)
            syms.update(got)
        else:
            data = what
        made.append(F(name, data, kind))
    path = tmp / "test.d64"
    path.write_bytes(image(made))
    img = formats.load(path, boot=boot)
    assert img.container is not None
    ws = Workspace(tmp / "ws")
    ws.init(path, img.container["format"], img.load_address, [], False, img.container, img.raw)
    saved = roms.search_dirs
    roms.search_dirs = list
    try:
        res = pipeline.analyze(ws)
    finally:
        roms.search_dirs = saved
    errs = [e.data["message"] for e in res.view.of("integrity_error")]
    assert not errs, f"disk: integrity errors {errs[:3]}"
    pipeline.build(ws)
    wv = pipeline.verify_workspace(ws)
    return Ran("disk", ws, res, wv.result.status.name, img.raw, syms)

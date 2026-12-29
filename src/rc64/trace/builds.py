"""A workspace's runnable build, found and started: the file `rc64 build --target` wrote, the
byte ranges it left out, and the machine recorder holding it at its first instruction. Shared
by `rc64 smoke` (`rc64.cli_smoke`) and anything else that runs a build rather than the input.

**Which file.** A snapshot: `build/restore.prg` or `build/pruned.prg`, a PRG whose launcher
puts the machine back and hands over to the snapshot's PC; it is started as a PRG (`fmt`
`prg`), never undumped. A cartridge: `build/pruned.crt`
for `pruned`; for `restore` the input cartridge itself, since the byte gate has shown the
source assembles to it. A PRG: the input, which the gate has shown the build equals.

**What was left out** is what `rc64.pipeline.build_target` leaves out, from the same extent
records: for `restore` only `stale` bytes (RAM the program can never see), for `pruned` every
class outside the keep set; a snapshot build regenerates `fill` runs, so those are not left
out of it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from rc64.analyze.util import parse_hex
from rc64.facts import Facts
from rc64.load import crt
from rc64.store.workspace import Workspace
from rc64.trace import inputs
from rc64.trace.recorder import Recorder, RecordError

TARGETS = ("restore", "pruned")
Range = tuple[int, int, str]  # start, end (exclusive), extent class


class BuildError(ValueError):
    """No runnable build to run (not built, or not one this input has)."""


@dataclass
class Build:
    target: str  # restore, pruned, or prg (a PRG input's build, which is the input)
    path: Path
    fmt: str  # prg or crt: how the file is started
    data: bytes
    dropped: list[Range] = field(default_factory=list)
    extents: list[Range] = field(default_factory=list)
    note: str = ""

    def dropped_at(self, addr: int) -> Range | None:
        return next((r for r in self.dropped if r[0] <= addr < r[1]), None)

    def extent_at(self, addr: int) -> Range | None:
        return next((r for r in self.extents if r[0] <= addr < r[1]), None)


def default_target(fmt: str) -> str:
    return "pruned" if fmt in ("crt", "cartrom") else "restore"


def _extents(ws: Workspace) -> list[Range]:
    facts = Facts.load(ws)
    return [
        (parse_hex(r.data["start"]), parse_hex(r.data["end"]), str(r.data["class"]))
        for r in facts.of("extent")
    ]


def dropped(extents: list[Range], target: str, fmt: str) -> list[Range]:
    """The ranges the `target` build leaves out (see the module docstring)."""
    from rc64 import pipeline  # noqa: PLC0415

    if target == "restore":
        return [r for r in extents if r[2] == "stale"]
    out = [r for r in extents if r[2] not in pipeline.KEEP]
    return out if fmt in ("crt", "cartrom") else [r for r in out if r[2] != "fill"]


def find(ws: Workspace, target: str | None = None) -> Build:
    """The build of `target` (default: restore for a snapshot, pruned for a cartridge)."""
    fmt = ws.program_format
    if fmt == "prg":
        if target not in (None, "prg"):
            raise BuildError("a PRG input has no restore or pruned build: its build is the input")
        data = ws.program_path.read_bytes()
        note = "the build is the input byte for byte (the gate), so the input is run"
        return Build("prg", ws.program_path, "prg", data, note=note)
    if fmt not in ("vsf", "crt"):
        raise BuildError(f"a {fmt} input has no build the machine can start")
    target = target or default_target(fmt)
    if target not in TARGETS:
        raise BuildError(f"no target {target!r}: restore or pruned")
    why = ws.facts_stale()
    if why:
        raise BuildError(why)
    ext = _extents(ws)
    note = ""
    if fmt == "crt" and target == "restore":
        path = ws.input_path
        note = "a cartridge's build is the input byte for byte (the gate), so the input is run"
    else:
        path = ws.build_dir / (f"{target}.crt" if fmt == "crt" else f"{target}.prg")
        if not path.is_file():
            raise BuildError(f"no {path.relative_to(ws.root)}: run `rc64 build --target {target}`")
    start = "crt" if fmt == "crt" else "prg"  # (a snapshot's builds are PRGs: autostarted)
    return Build(target, path, start, path.read_bytes(), dropped(ext, target, fmt), ext, note)


def machine(build: Build, rom: dict[str, bytes], script: inputs.Script | None = None) -> Recorder:
    """The machine recorder holding the build at its first instruction: a PRG in the
    post-boot machine at its `SYS` (the launcher, for a snapshot build), a cartridge attached
    and at its reset vector's target."""
    if build.fmt == "crt":
        try:
            cart, chips = crt.parse_crt(build.data)
        except crt.CartError as exc:
            raise RecordError(str(exc)) from exc
        m = Recorder(rom, script, dict(chips), (int(cart["game"]), int(cart["exrom"])))
        m.load_cart(build.data)
        return m
    m = Recorder(rom, script)
    m.load_prg(build.data)
    return m

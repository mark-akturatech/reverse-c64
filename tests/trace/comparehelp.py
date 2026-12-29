"""Snapshot workspaces for the behaviour comparison's tests: a test program run on the timed
machine to a label, saved there as a snapshot with every chip's state (as an emulator saves
one), and taken through analyze, build, the gate and `rc64 build --target restore`."""

from __future__ import annotations

import atexit
import functools
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from programs import run
from rc64 import pipeline
from rc64.load import formats, roms, vsf
from rc64.render import launcher
from rc64.store.workspace import Workspace
from rc64.trace.recorder import Recorder


@dataclass
class Snap:
    ws: Workspace
    data: bytes  # the snapshot
    symbols: dict[str, int]

    def sym(self, name: str) -> int:
        return self.symbols[name]


@functools.cache
def _rom(kernal: bool) -> dict[str, bytes]:
    from test_machine_recorder import standin_kernal  # noqa: PLC0415

    return standin_kernal() if kernal else {}


def rom(kernal: bool = False) -> dict[str, bytes]:
    return dict(_rom(kernal))


@functools.cache
def snapshot(name: str, label: str, kernal: bool = False, cia1: bool = True) -> Snap:
    """`name.asm` started as `LOAD` and `RUN` leave it and saved when it first reaches
    `label` (without a CIA 1 module when `cia1` is false); the workspace has passed the gate
    and has its restore build."""
    base = run(name)
    m = Recorder(rom(kernal))
    m.load_prg(base.prg)
    stop = base.sym(label)
    for _ in range(100_000):
        if m.pc == stop:
            break
        m.step()
    assert m.pc == stop, f"{name} never reached {label}"
    data = vsf.build(
        bytes(m.ram),
        m.cpu(),
        port=(m.ram[1], m.ram[0]),
        vic=bytes(m.io[0:0x40]),
        cia1=m.cia(1),
        cia2=m.cia(2),
        colour=bytes(m.colour),
        sid=bytes(m.io[0x400:0x420]),
    )
    if not cia1:
        data = vsf.without(data, "CIA1")  # (`build` always writes VICE's CIA 1 module)
    tmp = Path(tempfile.mkdtemp(prefix=f"rc64-cmp-{name}-"))
    atexit.register(shutil.rmtree, tmp, True)
    path = tmp / f"{name}.vsf"
    path.write_bytes(data)
    ws = Workspace(tmp / "ws")
    ws.init(path, "vsf", None, [])
    saved = roms.search_dirs
    roms.search_dirs = list
    try:
        pipeline.analyze(ws)
    finally:
        roms.search_dirs = saved
    pipeline.build(ws)
    assert pipeline.verify_workspace(ws).result.status.name == "PASS"
    pipeline.build_target(ws, "restore")
    return Snap(ws, data, base.symbols)


def copy(snap: Snap, tmp_path: Path) -> Workspace:
    shutil.copytree(snap.ws.root, tmp_path / "ws")
    return Workspace(tmp_path / "ws")


def relaunch(ws: Workspace, out: Path, change: Any) -> tuple[bytes, list[int]]:
    """A restore build of `ws`'s snapshot whose launcher restores what `change(restore)`
    leaves of the snapshot's chip state: (the PRG, the cells its launcher cannot restore)."""
    img = formats.load(ws.input_path)
    seed = img.seed or {}
    restore = dict(seed["restore"]) | {"colour": seed["colour"]}
    change(restore)
    mem = bytes(img.read(a) for a in range(0x10000))
    prg, plan = launcher.build_runnable(mem, bytes([1]) * 0x10000, [], restore, seed["cpu"], out)
    return prg, plan.clobbered

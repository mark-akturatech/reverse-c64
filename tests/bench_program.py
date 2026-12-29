"""The ai-bench test program (`tests/data/ai_bench/two_files/`, two source files) analysed,
built and verified like `programs.run`, for the quality, evaluator and bench tests."""

from __future__ import annotations

import atexit
import functools
import shutil
import tempfile
from pathlib import Path

from rc64 import pipeline, toolchain
from rc64.load import roms
from rc64.store.workspace import Workspace

SOURCE = Path(__file__).parent / "data" / "ai_bench" / "two_files"


@functools.cache
def analysed() -> Path:
    """The workspace directory (do not change it: copy it with `fresh`)."""
    tmp = Path(tempfile.mkdtemp(prefix="rc64-bench-"))
    atexit.register(shutil.rmtree, tmp, True)
    shutil.copytree(SOURCE, tmp / "src")
    b = toolchain.assemble(tmp / "src" / "main.asm", tmp / "out")
    assert b.ok and b.prg is not None, b.errors
    prg = b.prg.read_bytes()
    ws = Workspace(tmp / "ws")
    ws.init(b.prg, "prg", prg[0] | prg[1] << 8, [])
    saved = roms.search_dirs
    roms.search_dirs = list
    try:
        pipeline.analyze(ws)
    finally:
        roms.search_dirs = saved
    pipeline.build(ws)
    assert pipeline.verify_workspace(ws).result.status.name == "PASS"
    return ws.root


def fresh(dest: Path) -> Workspace:
    shutil.copytree(analysed(), dest)
    return Workspace(dest)


def reanalyse(ws: Workspace) -> None:
    saved = roms.search_dirs
    roms.search_dirs = list
    try:
        pipeline.analyze(ws)
    finally:
        roms.search_dirs = saved
    pipeline.build(ws)
    assert pipeline.verify_workspace(ws).result.status.name == "PASS"

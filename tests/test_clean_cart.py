"""The clean source of a cartridge: what nothing uses goes, explained or not, nothing moves, and the
cartridge that is built keeps its size and its header."""

from __future__ import annotations

import shutil
import struct
from pathlib import Path

import pytest

from conftest import needs_kickass
from programs import assembled
from rc64 import pipeline, verify
from rc64.clean import proof, run, runs, view
from rc64.load import crt, roms
from rc64.store.workspace import Workspace

FRAMES = 20
SIZE = 0x2000


def _cart(prg: bytes) -> bytes:
    rom = prg[2:].ljust(SIZE, b"\xff")
    head = crt.MAGIC + struct.pack(">IHHBB", 0x40, 0x0100, 0, 0, 1) + bytes(6)
    chip = b"CHIP" + struct.pack(">IHHHH", 16 + SIZE, 0, 0, 0x8000, SIZE)
    return head + b"TEST".ljust(32, b"\0") + chip + rom


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> Workspace:
    if shutil.which("kickass") is None or not roms.locate().images:
        pytest.skip("KickAssembler or the C64's ROMs are not installed")
    root: Path = tmp_path_factory.mktemp("cart")
    prg, syms = assembled("cart_unused")
    (root / "c.crt").write_bytes(_cart(prg))
    ws = Workspace(root / "ws")
    ws.init(root / "c.crt", "crt", None, [])
    pipeline.analyze(ws)
    said = {"copy": "Unused second copy of the table.", "table": "Colors shown in turn."}
    at = {f"d:${syms[n]:04X}": {"label": f"data__{n}", "purpose": w} for n, w in said.items()}
    ws.write_json(ws.semantics_path, ws.semantics() | at, "semantics")
    pipeline.analyze(ws)
    pipeline.build(ws)
    assert pipeline.verify_workspace(ws).result.status is verify.Status.PASS
    return ws


@needs_kickass
def test_an_unused_copy_goes_and_the_cartridge_still_runs(
    made: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    every = runs.scripts
    monkeypatch.setattr(runs, "scripts", lambda ws, n: every(ws, n)[:2])
    syms = assembled("cart_unused")[1]
    got = run.make(made, True, FRAMES, vice=False)
    gone = view.cells(got.state["gone"])
    assert got.done and set(range(syms["copy"], syms["copy"] + 16)) <= gone
    assert not set(range(syms["table"], syms["table"] + 16)) & gone and 0x8004 not in gone
    assert got.state["program"]["moved"] == 0 and all(r["same"] for r in got.state["tests"][-2:])
    run.revert(made)


def test_a_cartridges_bytes_are_overwritten_in_its_chip() -> None:
    data = _cart(b"\x00\x80" + bytes(64))
    new = proof.patched(data, "crt", {0x8010: 0x5A})
    assert len(new) == len(data) and proof.memory(new, "crt")[0x8010] == 0x5A
    assert sum(a != b for a, b in zip(data, new, strict=True)) == 1

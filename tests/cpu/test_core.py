from __future__ import annotations

import gzip
import json
import os
from pathlib import Path

import pytest
from harte import run_case

from conftest import DATA
from rc64.cpu.core import Core

ROOT = Path(__file__).resolve().parents[2]
FULL = ROOT / "tmp" / "cpu-tests"


def test_harte_subset() -> None:
    cases = json.loads(gzip.decompress((DATA / "cpu" / "harte_subset.json.gz").read_bytes()))
    assert len(cases) >= 230
    fails = [(op, c["name"], run_case(c)) for op, cs in cases.items() for c in cs if run_case(c)]
    assert not fails, fails[:5]


@pytest.mark.skipif(
    not os.environ.get("RC64_FULL_CPU") or not (FULL / "harte").is_dir(),
    reason="set RC64_FULL_CPU=1 with the full single-step test set",
)
def test_harte_full() -> None:
    skip = {
        0x02,
        0x12,
        0x22,
        0x32,
        0x42,
        0x52,
        0x62,
        0x72,
        0x92,
        0xB2,
        0xD2,
        0xF2,
        0x8B,
        0xAB,
        0x93,
        0x9F,
        0x9B,
        0x9C,
        0x9E,
    }
    for op in range(256):
        if op in skip:
            continue
        for c in json.loads((FULL / "harte" / f"{op:02x}.json").read_text()):
            assert not run_case(c), (f"{op:02x}", c["name"])


@pytest.mark.skipif(
    not os.environ.get("RC64_FULL_CPU") or not (FULL / "6502_functional_test.bin").is_file(),
    reason="set RC64_FULL_CPU=1 with the full single-step test set",
)
def test_dormann_functional() -> None:
    core = Core((FULL / "6502_functional_test.bin").read_bytes())
    core.pc = 0x0400
    while True:
        pc = core.pc
        core.step()
        if core.pc == pc:
            break
    assert pc == 0x3469, f"trapped at ${pc:04X}"


def test_lax_loads_a_and_x() -> None:
    core = Core()
    core.mem[0x10] = 0x5A
    core.mem[0x1000:0x1002] = bytes([0xA7, 0x10])
    core.pc = 0x1000
    core.step()
    assert core.a == core.x == 0x5A and core.flags["n"] == 0 and core.flags["z"] == 0


def test_jam_halts() -> None:
    core = Core()
    core.mem[0x1000] = 0x02
    core.pc = 0x1000
    core.step()
    assert core.halted

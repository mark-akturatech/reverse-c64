"""`rc64 analyze` on a packed input: a signature match stops after the load stage (exit 3) and
`--packed` goes on; `rc64 unpack` then gives a snapshot whose seed is `derived` and which
round-trips."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from conftest import DATA, needs_kickass
from programs import assemble
from rc64.cli import main

pytestmark = needs_kickass


def _records(ws: Path) -> list[dict[str, Any]]:
    facts = json.loads((ws / ".rc64" / "facts.json").read_text())
    return [r for k in ("evidence", "claims", "objects", "lineage") for r in facts[k]]


def _prg(tmp: Path, name: str) -> Path:
    p = tmp / f"{name}.prg"
    p.write_bytes(assemble(name))
    return p


def test_a_signature_match_stops_and_packed_goes_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("RC64_SIGNATURES", str(DATA / "packed" / "signatures.json"))
    prg = _prg(tmp_path, "packed_reloc")
    ws = tmp_path / "ws"
    assert main(["init", str(ws), str(prg)]) == 0
    assert main(["analyze", str(ws)]) == 3
    err = capsys.readouterr().err
    assert "packed with TestReloc: run rc64 unpack packed_reloc.prg -o packed_reloc.vsf" in err
    types = {r["type"] for r in _records(ws)}
    assert "packed_input" in types and "ins" not in types  # load-stage facts only
    assert main(["analyze", str(ws), "--packed"]) == 0


def test_an_inferred_one_does_not_stop_and_status_shows_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    prg = _prg(tmp_path, "packed_xor")
    ws = tmp_path / "ws"
    assert main(["init", str(ws), str(prg)]) == 0
    assert main(["analyze", str(ws)]) == 0
    capsys.readouterr()
    assert main(["status", str(ws)]) == 0
    assert "packed: inferred" in capsys.readouterr().out


def test_unpack_then_init_analyse_build_verify(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    prg = _prg(tmp_path, "packed_reloc")
    snap = tmp_path / "game.vsf"
    rep = tmp_path / "rep.json"
    assert main(["unpack", str(prg), "-o", str(snap), "--report", str(rep)]) == 0
    assert json.loads(rep.read_text())["entry"] == "$2000"
    ws = tmp_path / "ws"
    assert main(["init", str(ws), str(snap)]) == 0
    assert main(["analyze", str(ws)]) == 0
    (seed,) = [r for r in _records(ws) if r["type"] == "seed_state"]
    assert seed["authority"] == "derived" and seed["data"]["source"] == "unpacked"
    assert seed["data"]["origin"]["tool"] == "rc64 unpack"
    assert main(["build", str(ws)]) == 0
    assert main(["verify", str(ws)]) == 0


def test_unpack_writes_nothing_on_a_refusal(tmp_path: Path) -> None:
    prg = _prg(tmp_path, "calls_three")
    out = tmp_path / "x.vsf"
    assert main(["unpack", str(prg), "-o", str(out), "--max-steps", "100000"]) == 1
    assert not out.exists()

"""Texts somebody changed, put back before anything reads the program (`rc64 restore`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from rc64 import cli, pipeline, restore
from rc64.store.workspace import Workspace

NOW, WAS = b"CHANGED BY US!", b"BY THE AUTHORS"


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    (tmp_path / "g.prg").write_bytes(b"\x00\x10\x60" + NOW + b"\x00" + NOW + b"\x00")
    w = Workspace(tmp_path / "w")
    w.init(tmp_path / "g.prg", "prg", None, [0x1000])
    return w


def _file(tmp: Path, **more: Any) -> Path:
    item = {"what": "the message", "find": NOW.hex(" "), "put": WAS.hex(" "),
            "source": "another copy", **more}  # fmt: skip
    p = tmp / "texts.json"
    p.write_text(json.dumps({"schema": 1, "items": [item]}))
    return p


def test_a_text_is_put_back_everywhere_and_once(ws: Workspace, tmp_path: Path) -> None:
    before = ws.program_path.read_bytes()
    assert cli.main(["restore", str(ws.root), str(_file(tmp_path))]) == 0
    now, proj = ws.program_path.read_bytes(), ws.project()
    assert now.count(WAS) == 2 and NOW not in now and len(now) == len(before)
    prov = proj["provenance"]
    assert prov["restored"][0]["at"] == ["$1001", "$1010"]
    assert (ws.dir / prov["original"]["path"]).read_bytes() == before
    assert "the message (from another copy)" in restore.said(prov)
    assert restore.apply(ws) == [] and ws.project() == proj


def test_a_file_about_another_copy_is_refused(ws: Workspace, tmp_path: Path) -> None:
    before = ws.program_path.read_bytes()
    for more in ({"find": "01 02 03 04", "put": "05 06 07 08"}, {"put": "00"}, {"find": "zz"}):
        assert cli.main(["restore", str(ws.root), str(_file(tmp_path, **more))]) == 2
    assert ws.program_path.read_bytes() == before


def test_without_a_file_nothing_happens(ws: Workspace) -> None:
    assert cli.main(["restore", str(ws.root)]) == 0 and restore.said({}) == ""


def test_names_stay_when_only_text_changes(ws: Workspace, tmp_path: Path) -> None:
    code = b"\xee\x20\xd0\x60"  # inc $d020, rts
    ws.program_path.write_bytes(b"\x00\x10" + code + NOW)
    pipeline.analyze(ws)
    ws.write_json(ws.semantics_path, ws.semantics() | {"r:$1000": {"label": "start"}}, "semantics")
    other = _file(tmp_path, find=code.hex(), put="eaeaea60")
    assert cli.main(["restore", str(ws.root), str(other)]) == 2  # code: named for what it does
    assert ws.program_path.read_bytes().count(code) == 1
    assert cli.main(["restore", str(ws.root), str(_file(tmp_path))]) == 0
    assert WAS in ws.program_path.read_bytes() and "r:$1000" in ws.semantics()

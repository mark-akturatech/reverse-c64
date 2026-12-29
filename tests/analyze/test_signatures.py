"""Signatures (signatures spec): the SIDId-syntax matcher, the KB table build checks, the
`signatures` pass with a user file, entries and labels from declared entries, and the tool."""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

from conftest import DATA, needs_build_scripts, needs_kickass
from programs import Ran, run
from rc64 import kbdata, pipeline, sigmatch
from rc64.analyze.code import signatures
from rc64.cli import main
from rc64.load import roms
from rc64.store.workspace import Workspace

ROOT = Path(__file__).resolve().parents[2]
CFG = DATA / "signatures" / "test.cfg"


def _mod(path: Path, name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# ---- the matcher ---------------------------------------------------------------------------------


def _image(*parts: tuple[int, bytes]) -> bytes:
    data = bytearray(0x200)
    for at, b in parts:
        data[at : at + len(b)] = b
    return bytes(data)


def test_wildcard_and_gap() -> None:
    segs = sigmatch.parse_pattern("A9 ?? 8D 18 D4 AND 20 ?? ?? END")
    data = _image((0x10, bytes.fromhex("a90f8d18d4")), (0x50, bytes.fromhex("200310")))
    assert sigmatch.find(segs, data) == (0x10, 0x53)
    assert sigmatch.find_all(segs, data) == [(0x10, 0x53)]


def test_no_later_segment_is_no_match() -> None:
    segs = sigmatch.parse_pattern("A9 ?? 8D 18 D4 AND 20 ?? ?? END")
    data = _image((0x50, bytes.fromhex("200310")), (0x80, bytes.fromhex("a90f8d18d4")))
    assert sigmatch.find(segs, data) is None  # the only `20 ?? ??` is before the first segment


def test_a_gap_of_no_bytes_and_the_leftmost_start() -> None:
    segs = sigmatch.parse_pattern("A9 01 AND 60")
    data = _image((0x20, b"\xa9\x01\x60"), (0x40, b"\xa9\x01"))
    assert sigmatch.find_all(segs, data) == [(0x20, 0x23)]
    two = _image((0x20, b"\xa9\x01\x60"), (0x40, b"\xa9\x01\x00\x60"))
    assert sigmatch.find_all(segs, two) == [(0x20, 0x23), (0x40, 0x44)]


def test_matches_only_in_loaded_bytes() -> None:
    segs = sigmatch.parse_pattern("A9 01 60")
    data = _image((0x20, b"\xa9\x01\x60"), (0x40, b"\xa9\x01\x60"))
    mask = bytearray(len(data))
    mask[0x40:0x43] = b"\x01\x01\x01"
    assert sigmatch.find_all(segs, data, mask) == [(0x40, 0x43)]


@pytest.mark.parametrize(
    "text", ["", "AND 60", "A9 AND", "A9 END 60", "?? ?? END", "A9 0G", "A9 1"]
)
def test_bad_patterns_are_refused(text: str) -> None:
    with pytest.raises(sigmatch.SigError):
        sigmatch.parse_pattern(text)


def test_cfg_with_two_players_and_alternatives() -> None:
    sigs, warns = sigmatch.parse_cfg(CFG.read_text())
    assert [(s.name, s.line) for s in sigs] == [
        ("Foo_Player", 3), ("Bar_Player", 5), ("Bar_Player", 6)
    ]  # fmt: skip
    assert not warns and len(sigs[1].segments) == 2


def test_cfg_parse_error_names_the_line_and_skips_it() -> None:
    sigs, warns = sigmatch.parse_cfg("Foo\nA9 ?? END\nA9 AND END\nBar\nA2 01\nBaz\n60 60 END\n")
    assert [s.name for s in sigs] == ["Foo", "Baz"]
    assert warns == ["line 3: AND with no bytes after it", "line 5: signature has no END"]


# ---- the KB table --------------------------------------------------------------------------------


def test_shipped_table_is_our_own() -> None:
    table = kbdata.table("signatures")["signatures"]
    assert len({e["id"] for e in table}) == len(table) >= 3
    for e in table:
        assert e["source"].strip() and "sidid.cfg" not in e["source"].lower()
        assert e["family"] in ("player", "packer", "library")
        sigmatch.parse_pattern(e["pattern"])


@needs_build_scripts
def test_build_refuses_bad_entries(tmp_path: Path) -> None:
    build = _mod(ROOT / "dev" / "kb_build" / "signatures.py", "kb_signatures_build")
    good = {"id": "player.x", "family": "player", "name": "X", "pattern": "A9 00 END",
            "source": "our test"}  # fmt: skip

    def refused(entries: list[dict[str, Any]]) -> str:
        p = tmp_path / "in.json"
        p.write_text(json.dumps({"about": "t", "signatures": entries}))
        with pytest.raises(build.BuildError) as exc:
            build.build(p)
        return str(exc.value)

    assert "player.x: no source" in refused([{**good, "source": ""}])
    assert "player.x: bad pattern" in refused([{**good, "pattern": "A9 ZZ"}])
    assert "player.x: duplicate id" in refused([good, good])
    assert "sidid.cfg" in refused([{**good, "source": "copied from sidid.cfg"}])
    p = tmp_path / "ok.json"
    p.write_text(json.dumps({"about": "t", "signatures": [good]}))
    assert build.build(p)["signatures"][0]["pattern"] == "A9 00 END"


# ---- the pass ------------------------------------------------------------------------------------


@needs_kickass
def test_player_found_before_anything_reaches_it() -> None:
    r = run("sig_player")
    assert r.gate == "PASS"
    (m,) = r.of("signature_match")
    p = r.sym("player")
    assert m.authority == "derived" and m.id == f"signature_match:player.test@${p:04X}"
    assert (m.data["family"], m.data["name"], m.data["source"]) == ("player", "Test_Player", "user")
    assert (m.data["start"], m.data["end"]) == ("$1000", "$1018")
    assert m.data["entries"] == {"init": "$1000", "play": "$1003"}
    for a in ("$1000", "$1003"):
        e = r.get(f"entry:{a}")
        assert e is not None and e.authority == "inferred" and e.data["sources"] == ["signature"]
        assert e.supports == (m.id,)
        ins = r.get(f"ins:{a}")
        assert ins is not None and ins.authority == "inferred"  # walked, never proven
    labels = {x.data["addr"]: (x.data["name"], x.data["tier"]) for x in r.of("label")}
    assert labels["$1000"] == ("test_player_init", "signature")
    assert labels["$1003"] == ("test_player_play", "signature")


@needs_kickass
def test_a_declared_entry_that_proven_code_calls_is_proven() -> None:
    r = run("sig_player_called")
    assert r.gate == "PASS"
    play = r.get("r:$1003")
    assert play is not None and play.authority == "derived"
    ins = r.get("ins:$1003")
    assert ins is not None and ins.authority == "derived"
    init = r.get("ins:$1000")
    assert init is not None and init.authority == "inferred"
    labels = {x.data["addr"]: x.data["name"] for x in r.of("label")}
    assert labels["$1003"] == "test_player_play"


def _again(r: Ran, tmp_path: Path, settings: dict[str, Any]) -> Any:
    shutil.copytree(r.ws.root, tmp_path / "ws")
    ws = Workspace(tmp_path / "ws")
    proj = ws.project()
    proj["settings"] = {**proj.get("settings", {}), **settings}
    ws.write_json(ws.project_path, proj, "project")
    saved = roms.search_dirs
    roms.search_dirs = list
    try:
        return pipeline.analyze(ws)
    finally:
        roms.search_dirs = saved


@needs_kickass
def test_user_file_found_and_overlapping_matches(tmp_path: Path) -> None:
    res = _again(run("sig_player"), tmp_path, {"signatures.sidid_cfg": str(CFG)})
    got = {m.data["name"]: m for m in res.view.of("signature_match")}
    assert set(got) == {"Test_Player", "Foo_Player"}
    foo = got["Foo_Player"]
    assert foo.data["source"] == "user" and foo.data["entries"] == {}
    assert foo.data["overlaps"] == [got["Test_Player"].id]
    assert got["Test_Player"].data["overlaps"] == [foo.id]
    assert not [u for u in res.view.all() if u.type == "unknown.signatures"]


@needs_kickass
def test_user_file_from_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(signatures.ENV, str(CFG))
    res = _again(run("sig_player"), tmp_path, {})
    assert "Foo_Player" in {m.data["name"] for m in res.view.of("signature_match")}


@needs_kickass
def test_user_file_missing_is_one_warning(tmp_path: Path) -> None:
    missing = tmp_path / "nope.cfg"
    res = _again(run("sig_player"), tmp_path, {"signatures.sidid_cfg": str(missing)})
    assert [m.data["name"] for m in res.view.of("signature_match")] == ["Test_Player"]
    warns = [ln for ln in res.log if ln.startswith("warning:")]
    assert len(warns) == 1 and str(missing) in warns[0]
    assert res.converged


@needs_kickass
def test_a_program_with_no_match_gets_no_records() -> None:
    assert not run("calls_three").of("signature_match")


# ---- the tool and status -------------------------------------------------------------------------


@needs_kickass
def test_sidid_tool(capsys: pytest.CaptureFixture[str]) -> None:
    tool = _mod(ROOT / "tools" / "sidid.py", "tools_sidid")
    r = run("sig_player")
    prg = r.ws.input_path
    assert tool.main([str(prg), "--cfg", str(CFG)]) == 0
    assert capsys.readouterr().out.strip() == "Foo_Player  player  $1000-$100C  user"
    table = str(DATA / "signatures" / "table.json")
    assert tool.main([str(prg), "--table", table]) == 0
    out = capsys.readouterr().out.strip()
    assert out == "Test_Player  player  $1000-$1018  user init=$1000 play=$1003"
    assert tool.main([str(run("calls_three").ws.input_path)]) == 0
    assert capsys.readouterr().out == ""


@needs_kickass
def test_status_names_the_signature(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["status", str(run("sig_player").ws.root)]) == 0
    assert "signatures: 1 player (Test_Player)\n" in capsys.readouterr().out

"""The `program_digest` pass and `rc64 show program`."""

from __future__ import annotations

import json
import os
import shutil
import struct
import tempfile
from pathlib import Path
from typing import Any

import pytest

from conftest import DATA, needs_kickass
from programs import Ran, run
from rc64 import pipeline, show_program
from rc64.analyze.finish.program_digest import SECTIONS, fold
from rc64.analyze.util import hx
from rc64.cli import main
from rc64.load import roms
from rc64.store.records import Record, weakest
from rc64.store.workspace import Workspace
from tracehelp import with_profile

pytestmark = needs_kickass

GOLDEN = Path(__file__).parents[1] / "data" / "golden"


def _rows(r: Ran, section: str, kind: str | None = None) -> list[dict[str, Any]]:
    rec = r.get(f"digest:{section}")
    assert rec is not None, section
    return [x for x in rec.data["rows"] if kind is None or x["row"] == kind]


def test_every_section_once_and_rows_cite_their_evidence() -> None:
    for name in ("digest_game", "digest_kernal"):
        r = run(name)
        assert r.gate == "PASS" and r.res.converged
        recs = r.of("program_digest")
        assert [x.id for x in recs] == sorted(f"digest:{s}" for s in SECTIONS)
        rule = {"device", "input_script", "main_loop", "handshake", "seen_running"}
        for rec in recs:
            rows = rec.data["rows"]
            assert rec.authority == weakest(*(x["authority"] for x in rows))
            assert set(rec.supports) == {s for x in rows for s in x["supports"]}
            for x in rows:
                cited = [r.get(s) for s in x["supports"]]
                assert all(c is not None for c in cited), x
                if x["row"] in rule:
                    assert x["authority"] == "inferred"
                else:  # a row is as strong as the weakest record it rests on
                    assert x["authority"] == weakest(*(c.authority for c in cited if c)), x


def test_no_interrupts_no_irq_rows() -> None:
    r = run("digest_kernal")
    assert r.get("irq_handler:" + hx(r.sym("start"))) is None
    rec = r.get("digest:irq")
    assert rec is not None and rec.data["rows"] == [] and rec.authority == "observed"


def test_input_section() -> None:
    r = run("digest_game")
    (img,) = _rows(r, "input", "image")
    assert (img["format"], img["load_address"], img["size"]) == ("prg", "$0801", len(r.prg))
    assert img["authority"] == "observed"
    (sys_row,) = _rows(r, "input", "sys")
    assert sys_row["addr"] == hx(r.sym("start"))
    entries = {e["addr"]: e for e in _rows(r, "input", "entry")}
    assert entries[hx(r.sym("start"))]["kind"] == "program"
    assert {hx(r.sym("top")), hx(r.sym("bottom"))} <= set(entries)
    (basic,) = _rows(r, "input", "basic")
    assert basic["kind"] == "basic_stub"


def test_memory_map() -> None:
    r = run("digest_game")
    runs = _rows(r, "memory")
    screen = [x for x in runs if x["start"] == hx(r.sym("screen"))]
    assert screen and screen[0]["end"] == hx(r.sym("screen") + 1000)
    assert screen[0]["kind"] == "screen_data" and "screen" in screen[0]["vic"]
    # the 8-byte table between two code runs folds into a mixed row with both kinds
    (at,) = [x for x in runs if x["start"] <= hx(r.sym("colours")) < x["end"]]
    assert at["kind"] == "mixed" and "code" in at["kinds"] and "table" in at["kinds"]
    sprites = [x for x in runs if x["start"] == hx(r.sym("shapes"))]
    assert sprites and sprites[0]["kind"] == "sprites" and sprites[0]["vic"] == ["sprites"]
    # runs tile the objects in address order
    assert [x["start"] for x in runs] == sorted(x["start"] for x in runs)
    assert sum(x["bytes"] for x in runs) == sum(
        int(o.data["end"][1:], 16) - int(o.data["start"][1:], 16) for o in r.of("object")
    )


def _obj(start: int, end: int, cls: str, kind: str | None, auth: str = "derived") -> Record:
    data: dict[str, Any] = {"class": cls, "start": hx(start), "end": hx(end)}
    if kind is not None:
        data["kind"] = kind
    return Record(f"o:{hx(start)}", "object", auth, data)


def test_fold_rules() -> None:
    objs = [
        _obj(0x1000, 0x1100, "code", None),
        _obj(0x1100, 0x1108, "data", "table", "inferred"),
        _obj(0x1108, 0x1300, "code", None),
        _obj(0x1300, 0x1340, "data", "charset"),
        _obj(0x2000, 0x2004, "data", "variable"),  # alone: nothing adjacent to fold into
    ]
    got = [(hx(x.start), hx(x.end), x.kind, x.kinds) for x in fold(objs)]
    assert got == [
        ("$1000", "$1100", "code", {"code": 256}),
        ("$1100", "$1300", "mixed", {"code": 504, "table": 8}),
        ("$1300", "$1340", "charset", {"charset": 64}),
        ("$2000", "$2004", "variable", {"variable": 4}),
    ]


def test_irq_chain_and_video_split() -> None:
    r = run("digest_game")
    top, bottom = hx(r.sym("top")), hx(r.sym("bottom"))
    (chain,) = _rows(r, "irq", "chain")
    assert chain["cycle"] and set(chain["members"]) == {top, bottom}
    lines = {s["handler"]: s["lines"] for s in chain["schedule"]}
    assert lines == {top: [50], bottom: [250]}
    handlers = {h["addr"]: h for h in _rows(r, "irq", "handler")}
    assert handlers[top]["installs_next"] == [bottom]
    raster = [s for s in _rows(r, "irq", "sources") if "vic.raster" in s["sources"]]
    assert raster and raster[0]["enables"]
    lays = _rows(r, "video", "layout")
    bitmap = [x for x in lays if x["bitmap"] == "$2000" and x["bitmap_mode"]]
    text = [x for x in lays if x["charset"] == "$2000" and x["bitmap_mode"] is False]
    assert bitmap and f"handler:{top}" in bitmap[0]["contexts"]
    assert text and f"handler:{bottom}" in text[0]["contexts"]
    sprites = {x["slot"]: x for x in _rows(r, "video", "sprite")}
    assert sprites[0]["shapes"] == [hx(r.sym("shapes"))]
    assert sprites[1]["shapes"] == [hx(r.sym("shapes") + 64)]
    (enable,) = _rows(r, "video", "sprite_enable")
    assert enable["values"] == ["$03"]


def test_input_devices() -> None:
    r = run("digest_kernal")
    rows = {(x["device"], x["routine"]): x for x in _rows(r, "input_devices", "device")}
    keys = rows[("keyboard", f"r:{hx(r.sym('keys'))}")]
    assert keys["rows"] == ["$7F", "$FE"] and not keys["rows_unknown"]
    assert keys["names"] == ["CIAPRB"] and keys["authority"] == "inferred"
    assert any(s.startswith("xref:") for s in keys["supports"])
    assert all(r.get(s).authority == "derived" for s in keys["supports"])  # type: ignore[union-attr]
    joy = rows[("joystick_2", f"r:{hx(r.sym('joy'))}")]
    assert joy["sites"] == [hx(r.sym("joy"))]
    assert rows[("paddles", f"r:{hx(r.sym('paddle'))}")]["names"] == ["POTX"]
    assert rows[("kernal_keyboard", f"r:{hx(r.sym('wait'))}")]["names"] == ["GETIN"]
    assert not [k for k in rows if k[0] == "joystick_1"]


def test_system_calls_and_text() -> None:
    r = run("digest_kernal")
    calls = {x["name"]: x for x in _rows(r, "system_calls")}
    out = calls["CHROUT"]
    assert out["sites"] == 3 and out["addr"] == "$FFD2" and not out["possible"]
    assert out["callers"] == [f"r:{hx(r.sym('hello'))}", f"r:{hx(r.sym('bye'))}"]
    assert calls["GETIN"]["sites"] == 1
    assert _rows(r, "system_calls")[0]["name"] == "CHROUT"  # most sites first
    texts = _rows(r, "text", "string")
    assert [t["start"] for t in texts] == [hx(r.sym("greeting")), hx(r.sym("farewell"))]
    assert len(texts[0]["text"]) == 64 and texts[0]["cut"]
    assert texts[1]["text"] == "GOODBYE" and not texts[1]["cut"]


def test_control() -> None:
    r = run("digest_game")
    (main_loop,) = _rows(r, "control", "main_loop")
    assert main_loop["header"] == hx(r.sym("main"))
    assert [c["target"] for c in main_loop["calls"]] == [hx(r.sym("step")), hx(r.sym("draw"))]
    (hs,) = _rows(r, "control", "handshake")
    assert hs["cell"] == hx(r.sym("frame")) and hs["authority"] == "inferred"
    assert hx(r.sym("top")) in hs["handlers"] or hs["handlers"]
    assert len(hs["writers"]) == 1 and r.sym("top") < int(hs["writers"][0][1:], 16)
    assert hs["waits"] and all(r.sym("wait") <= int(w[1:], 16) < r.sym("step") for w in hs["waits"])
    (sm,) = _rows(r, "control", "state_machine")
    assert sm["cell"] == hx(r.sym("vec")) and sm["form"] == "table"
    assert [s["target"] for s in sm["states"]] == [hx(r.sym("h0")), hx(r.sym("h1"))]


def test_profile_rows() -> None:
    r = with_profile(run("digest_game"), 60, ("idle", "joystick"))
    (prof,) = _rows(r, "input", "profile")
    assert prof["scripts"] == ["idle", "joystick"] and prof["frames"] == 60
    (seen,) = _rows(r, "control", "seen_running")
    assert 0 < seen["ran"] <= seen["routines"] and seen["busiest"]
    assert _rows(r, "video", "mode_seen")
    assert all(x["authority"] == "inferred" for x in _rows(r, "video", "mode_seen"))


def _psid(code: bytes, songs: int) -> bytes:
    head = b"PSID" + struct.pack(">HHHHHHHI", 2, 0x7C, 0x1000, 0x1000, 0x1003, songs, 1, 0)
    head += b"Digest Tune".ljust(32, b"\0") + b"Someone".ljust(32, b"\0")
    head += b"2026".ljust(32, b"\0")
    head += bytes(0x7C - len(head))
    return head + code


def test_a_tune(tmp_path: Path) -> None:
    # jmp init / jmp play / init: lda #0, sta $d418, rts (the test signature) / play: inc $10
    code = bytes.fromhex("4c06104c0c10a9008d18d460e61060")
    path = tmp_path / "t.sid"
    path.write_bytes(_psid(code, 3))
    ws = Workspace(tmp_path / "ws")
    ws.init(path, "sid", None, [])
    proj = ws.project()
    proj["settings"] = {"signatures.sidid_cfg": str(DATA / "signatures" / "test.cfg")}
    ws.write_json(ws.project_path, proj, "project")
    saved = roms.search_dirs
    roms.search_dirs = list
    try:
        res = pipeline.analyze(ws)
    finally:
        roms.search_dirs = saved
    rec = res.view.get("digest:input")
    assert rec is not None
    rows = {x["row"]: x for x in rec.data["rows"]}
    assert rows["image"]["format"] == "sid"
    tune = rows["tune"]
    assert (tune["init"], tune["play"], tune["songs"], tune["name"]) == (
        "$1000",
        "$1003",
        3,
        "Digest Tune",
    )
    sig = rows["signature"]
    assert (sig["family"], sig["name"]) == ("player", "Foo_Player")


# ---- rc64 show program ---------------------------------------------------------------------


def test_show_program_golden() -> None:
    r = run("digest_game")
    text = show_program.program(r.ws) + "\n"
    path = GOLDEN / "digest_game.program.show"
    if os.environ.get("RC64_UPDATE_GOLDEN"):
        path.write_text(text)
    assert path.is_file(), f"missing golden file {path} (set RC64_UPDATE_GOLDEN=1)"
    assert text == path.read_text()
    assert len(text.splitlines()) <= show_program.LINES


def test_show_program_cap_and_section(capsys: pytest.CaptureFixture[str]) -> None:
    r = run("digest_game")
    text = show_program.program(r.ws, lines=24)
    lines = text.splitlines()
    assert len(lines) <= 24 + len(SECTIONS)  # (each section keeps at least its header)
    more = [ln for ln in lines if "more (rc64 show program --section" in ln]
    assert more and more[0].strip().startswith("+")
    irq = show_program.program(r.ws, section="irq").splitlines()
    rec = r.get("digest:irq")
    assert rec is not None and len(irq) == 1 + len(rec.data["rows"])
    assert irq[0].startswith("irq [") and not any(ln.startswith("memory") for ln in irq)
    assert main(["show", "program", "--section", "irq", "-w", str(r.ws.root)]) == 0
    assert capsys.readouterr().out.splitlines() == irq
    assert main(["show", "program", "--json", "-w", str(r.ws.root)]) == 0
    got = json.loads(capsys.readouterr().out)
    assert [x["id"] for x in got] == [f"digest:{s}" for s in SECTIONS]
    assert main(["show", "program", "--section", "nope", "-w", str(r.ws.root)]) == 2


def test_show_program_without_a_digest() -> None:
    r = run("digest_kernal")
    tmp = Path(tempfile.mkdtemp(prefix="rc64-digest-"))
    try:
        shutil.copytree(r.ws.root, tmp / "ws")
        facts = tmp / "ws" / ".rc64" / "facts.json"
        f = json.loads(facts.read_text())
        f["evidence"] = [x for x in f["evidence"] if x["type"] != "program_digest"]
        facts.write_text(json.dumps(f))
        assert show_program.program(Workspace(tmp / "ws")) == show_program.NO_DIGEST
    finally:
        shutil.rmtree(tmp, True)

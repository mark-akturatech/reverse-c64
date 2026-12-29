"""Watches, stop conditions and the report (state-probes spec, "Watches and stop conditions",
"The step report"), on `probe_frames` (a raster IRQ counting frames, `lives` down at the 41st)
and `probe_routine`. No ROM images, no emulator."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import assembled
from rc64.cli import main
from rc64.load import roms
from rc64.probe import session, watch
from rc64.probe.backends import StepRequest
from rc64.store.workspace import Workspace

pytestmark = needs_kickass


@pytest.fixture(autouse=True)
def no_roms(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(roms, "search_dirs", list)


def sym(name: str, label: str) -> str:
    return f"${assembled(name)[1][label]:04X}"


def workspace(tmp_path: Path, name: str) -> Workspace:
    prg = tmp_path / f"{name}.prg"
    prg.write_bytes(assembled(name)[0])
    w = Workspace(tmp_path / "ws")
    w.init(prg, "prg", 0x0801, [])
    return w


def begin(
    ws: Workspace, tmp_path: Path, backend: str = "machine", name: str = "p"
) -> session.Session:
    p = tmp_path / "state.json"
    p.write_text(json.dumps({"base": {"kind": "post_boot"}}))
    return session.start(ws, p, backend, name)


def one(s: session.Session, **kw: Any) -> Any:
    (v,) = session.step(s, StepRequest(**kw))["variants"]
    return v


def test_a_watch_stops_the_step(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ws = workspace(tmp_path, "probe_frames")
    begin(ws, tmp_path)
    lives = sym("probe_frames", "lives")
    args = [
        "probe",
        "step",
        "p",
        "--frames",
        "100",
        "--watch",
        f"lives={lives}",
        "--until",
        "lives",
    ]
    assert main([*args, "-w", str(ws.root)]) == 0
    out = capsys.readouterr().out
    assert "lives: $03 -> $02 (frame 41" in out
    assert "stop: watch lives" in out and "frame 41" in out
    (res,) = [json.loads(p.read_text()) for p in session.get(ws, "p").steps()]
    (v,) = res["variants"]
    assert v["stop"]["reason"] == "watch lives" and v["stop"]["frame"] == 41
    (w,) = v["timeline"]
    (f,) = w["frames"]
    assert (f["old"], f["new"], f["frame"], f["changes"]) == ("$03", "$02", 41, 1)
    assert f["pc"] == f"${assembled('probe_frames')[1]['irq'] + 11:04X}"  # the DEC
    assert session.get(ws, "p").machine(0).ram[int(lives[1:], 16)] == 2


def test_a_watch_equalling_a_value_and_a_range(tmp_path: Path) -> None:
    ws = workspace(tmp_path, "probe_frames")
    s = begin(ws, tmp_path)
    frames, lives = sym("probe_frames", "frames"), sym("probe_frames", "lives")
    opts = {"watch": [f"both={frames}-{lives}"], "until": ["both=$05,$03"]}
    v = one(s, frames=100, options=opts)
    assert v["stop"]["reason"] == "watch both" and v["stop"]["frame"] == 5
    (w,) = v["timeline"]
    assert [f["frame"] for f in w["frames"]] == [1, 2, 3, 4, 5] and w["value"] == "$05,$03"


def test_a_pc_condition(tmp_path: Path) -> None:
    ws = workspace(tmp_path, "probe_frames")
    s = begin(ws, tmp_path)
    irq = sym("probe_frames", "irq")
    v = one(s, frames=10, options={"until": [f"pc={irq}"]})
    assert v["stop"] == {"reason": f"pc {irq}", "pc": irq, "frame": 1, "steps": v["stop"]["steps"]}
    # not checked at a step's first instruction: the next step goes on to the next interrupt
    v = one(s, frames=10, options={"until": [f"pc={irq}"]})
    assert v["stop"]["reason"] == f"pc {irq}" and v["stop"]["frame"] == 1
    assert s.machine(0).ram[int(sym("probe_frames", "frames")[1:], 16)] == 1


def test_a_routine_return(tmp_path: Path) -> None:
    ws = workspace(tmp_path, "probe_routine")
    s = begin(ws, tmp_path)
    v = one(s, frames=5, options={"until": ["return"]})
    rts = f"${assembled('probe_routine')[1]['start'] + 3:04X}"
    assert v["stop"]["reason"] == "returned" and v["stop"]["pc"] == rts
    assert s.machine(0).cpu["x"] == 10


def test_the_budget_and_the_time_limit(tmp_path: Path) -> None:
    ws = workspace(tmp_path, "probe_frames")
    s = begin(ws, tmp_path)
    v = one(s, frames=10, max_steps=100)
    assert v["stop"]["reason"] == "step_budget" and v["stop"]["steps"] == 100
    v = one(s, frames=10, time_limit=1e-9)
    assert v["stop"]["reason"] == "time_limit" and v["stop"]["steps"] == watch.TIME_EVERY


def test_the_report(tmp_path: Path) -> None:
    ws = workspace(tmp_path, "probe_frames")
    s = begin(ws, tmp_path)
    v = one(s, frames=2)
    assert set(v) >= {
        "stop",
        "registers",
        "timeline",
        "written",
        "io_written",
        "assumed",
        "origins",
        "picture",
    }
    assert v["registers"]["PC"] == v["stop"]["pc"]
    io = {r["addr"]: r for r in v["io_written"]}
    assert io["$D015"]["last"] == "$01" and io["$0001"]["last"] == "$35"
    assert io["$D019"]["writes"] == 1  # the one interrupt, in frame 1
    assert v["origins"]["ranges"][0]["origin"] == "base"
    # `frames` and, past `lives` (not written: no change until frame 41), `spins` and `raster`
    frames, spins = sym("probe_frames", "frames"), sym("probe_frames", "spins")
    written = v["written"]
    assert {"start": frames, "end": frames} in written
    assert {"start": spins, "end": sym("probe_frames", "raster")} in written


@pytest.mark.parametrize(
    ("args", "why"),
    [
        (["--watch", "pc=$1000"], "not pc or return"),
        (["--watch", "x=$2000-$1000"], "is below"),
        (["--watch", "x=$1000-$1200"], "at most 256 bytes"),
        (["--until", "nothing"], "not a watch"),
        (["--watch", "x=$1000", "--until", "x=$01,$02"], "2 bytes for a 1-byte watch"),
        (["--watch", "x=$1000", "--watch", "x=$1001"], "named twice"),
    ],
)
def test_bad_watches_are_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], args: list[str], why: str
) -> None:
    ws = workspace(tmp_path, "probe_routine")
    begin(ws, tmp_path)
    assert main(["probe", "step", "p", *args, "-w", str(ws.root)]) == 1
    assert why in capsys.readouterr().err
    assert session.get(ws, "p").steps() == []

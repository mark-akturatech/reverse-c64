"""The simulated backends (state-probes spec, "Backends", "Input", and "Probe sessions" /
"Steps continue" on both): `machine` runs frames on the timed machine, `sandbox` one routine on
`rc64 run`'s machine. Programs under `tests/data/programs/`; no ROM images, no emulator."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import assembled
from rc64.cli import main
from rc64.load import roms
from rc64.probe import backends, session
from rc64.probe.backends import StepRequest
from rc64.probe.machine import TIMED
from rc64.store.workspace import Workspace
from rc64.trace import inputs

pytestmark = needs_kickass


@pytest.fixture(autouse=True)
def no_roms(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(roms, "search_dirs", list)


def workspace(tmp_path: Path, name: str) -> Workspace:
    prg = tmp_path / f"{name}.prg"
    prg.write_bytes(assembled(name)[0])
    w = Workspace(tmp_path / "ws")
    w.init(prg, "prg", 0x0801, [])
    return w


def sym(name: str, label: str) -> int:
    return assembled(name)[1][label]


def start(ws: Workspace, tmp_path: Path, backend: str, name: str, **extra: Any) -> session.Session:
    p = tmp_path / f"{name}.json"
    p.write_text(json.dumps({"base": {"kind": "post_boot"}, "overrides": [], **extra}))
    return session.start(ws, p, backend, name)


def current(s: session.Session) -> bytes:
    return (s.dir / "current" / "0.vsf").read_bytes()


def test_machine_steps_continue(tmp_path: Path) -> None:
    ws = workspace(tmp_path, "probe_frames")
    a = start(ws, tmp_path, "machine", "a")
    b = start(ws, tmp_path, "machine", "b")
    r1 = session.step(a, StepRequest(frames=10))
    session.step(a, StepRequest(frames=10))
    session.step(b, StepRequest(frames=20))
    assert current(a) == current(b)
    (v,) = r1["variants"]
    assert v["stop"]["reason"] == "frames" and v["frames"] == 10
    m = a.machine(0)
    assert m.timed is not None and TIMED.encode() in current(a)
    # an interrupt at the start of frames 1 to 19; the 20th boundary's is pending at the stop
    assert m.ram[sym("probe_frames", "frames")] == 19
    assert {"start": "$D012", "end": "$D012", "why": "raster counted from instructions"} in v[
        "assumed"
    ]


def test_sandbox_steps_continue(tmp_path: Path) -> None:
    ws = workspace(tmp_path, "probe_routine")
    a = start(ws, tmp_path, "sandbox", "a")
    b = start(ws, tmp_path, "sandbox", "b")
    r1 = session.step(a, StepRequest(max_steps=10))
    session.step(a, StepRequest(max_steps=10))
    session.step(b, StepRequest(max_steps=20))
    assert current(a) == current(b)
    # jsr, ldx, then two passes of inx / stx / cpx / bne
    pc = f"${sym('probe_routine', 'next'):04X}"
    assert r1["variants"][0]["stop"] == {"reason": "step_budget", "pc": pc, "steps": 10}
    assert r1["authority"] == "inferred"


def test_the_sandbox_runs_the_routine_until_it_returns(tmp_path: Path) -> None:
    ws = workspace(tmp_path, "probe_routine")
    s = start(ws, tmp_path, "sandbox", "a")
    sp = s.machine(0).cpu["sp"]
    (v,) = session.step(s, StepRequest())["variants"]
    # it stops at `start`'s own RTS, not at the RTS of the routine it calls
    assert (
        v["stop"]["reason"] == "returned"
        and v["stop"]["pc"] == f"${sym('probe_routine', 'start') + 3:04X}"
    )
    m = s.machine(0)
    assert m.cpu["sp"] == sp and m.cpu["x"] == 10
    counter = f"${sym('probe_routine', 'counter'):04X}"
    assert {"start": counter, "end": counter} in v["written"]


def test_frames_are_refused_on_the_sandbox(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ws = workspace(tmp_path, "probe_routine")
    s = start(ws, tmp_path, "sandbox", "a")
    before = current(s)
    assert main(["probe", "step", "a", "--frames", "10", "-w", str(ws.root)]) == 1
    assert "the sandbox runs one routine, not frames" in capsys.readouterr().err
    assert main(["probe", "step", "a", "--joy", "2:fire", "-w", str(ws.root)]) == 1
    assert "reads no input" in capsys.readouterr().err
    assert current(s) == before and s.steps() == []


def test_vice_without_its_display_refuses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from rc64.trace.vice import display  # noqa: PLC0415

    monkeypatch.setattr(display, "missing", lambda: ["Xvfb"])
    ws = workspace(tmp_path, "probe_routine")
    s = start(ws, tmp_path, "vice", "v")
    with pytest.raises(session.ProbeError, match="the vice backend cannot run here: Xvfb"):
        session.step(s, StepRequest(frames=1))
    status = {name: ok for name, ok, _why in backends.status()}
    assert status == {"sandbox": True, "machine": True, "vice": False}


def keys_cells(ws: Workspace) -> tuple[int, int, int]:
    return tuple(sym("probe_keys", n) for n in ("row1", "port1", "port2"))  # type: ignore[return-value]


def test_a_held_modifier(tmp_path: Path) -> None:
    ws = workspace(tmp_path, "probe_keys")
    row1, _p1, _p2 = keys_cells(ws)
    s = start(ws, tmp_path, "machine", "k")
    script = {
        "events": [
            {"frame": 0, "keys_down": ["lshift", "a"]},
            {"frame": 3, "keys_up": ["a", "lshift"]},
        ]
    }
    req = StepRequest(frames=5, input=script, options={"watch": [f"row=${row1:04X}"]})
    (v,) = session.step(s, req)["variants"]
    (w,) = v["timeline"]
    # column 1 driven low: Shift (row 7) and A (row 2) pull their rows low, frames 0 to 2
    assert [(f["frame"], f["new"]) for f in w["frames"]] == [(0, "$7B"), (3, "$FF")]


def test_both_ports(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ws = workspace(tmp_path, "probe_keys")
    _row1, p1, p2 = keys_cells(ws)
    start(ws, tmp_path, "machine", "j")
    args = ["probe", "step", "j", "--frames", "2", "--joy", "1:fire", "--joy", "2:right"]
    assert main([*args, "--json", "-w", str(ws.root)]) == 0
    res = json.loads(capsys.readouterr().out)
    m = session.get(ws, "j").machine(0)
    assert (m.ram[p1], m.ram[p2]) == (0xEF, 0xF7)
    assert res["request"]["input"]["events"][0] == {"frame": 0, "joy1": ["fire"], "joy2": ["right"]}


def test_a_key_reaches_a_timer_handler_beside_a_raster_one(tmp_path: Path) -> None:
    """Raster and CIA 1 timer interrupts both enabled: the machine takes the timer one behind
    the raster one each frame, also across steps, so its key read sees F7 held."""
    name = "irq_raster_beside_timer"
    ws = workspace(tmp_path, name)
    row = sym(name, "row")
    s = start(ws, tmp_path, "machine", "t")
    f7 = {"events": [{"frame": 0, "keys": ["f7"]}]}
    seen = []
    for _ in range(3):
        req = StepRequest(frames=1, input=f7, options={"watch": [f"row=${row:04X}"]})
        (v,) = session.step(s, req)["variants"]
        seen += [f["new"] for w in v["timeline"] for f in w["frames"]]
    assert seen[-1:] == ["$F7"]
    assert session.get(ws, "t").machine(0).ram[row] == 0xF7


def test_keys_down_and_up_in_a_script() -> None:
    sc = inputs.from_json(
        {
            "events": [
                {"frame": 0, "keys": ["space"], "keys_down": ["q"]},
                {"frame": 2, "keys_up": ["space"]},
            ]
        }
    )
    pl = inputs.Player(sc)
    pl.at(0)
    assert pl.keys == {inputs.KEYS["space"], inputs.KEYS["q"]}
    pl.at(2)
    assert pl.keys == {inputs.KEYS["q"]}
    assert sc.to_json()["events"][1] == {"frame": 2, "keys_up": ["space"]}
    with pytest.raises(inputs.ScriptError, match="unknown key"):
        inputs.from_json({"events": [{"frame": 0, "keys_down": ["hyper"]}]})


def test_a_jump_into_io_stops_the_machine(tmp_path: Path) -> None:
    ws = workspace(tmp_path, "probe_routine")
    s = start(ws, tmp_path, "machine", "u", overrides=[{"reg": "pc", "value": "$D000"}])
    (v,) = session.step(s, StepRequest(frames=1))["variants"]
    assert v["stop"]["reason"] == "unloaded" and v["stop"]["pc"] == "$D000"


@pytest.mark.parametrize("backend", ["machine", "sandbox"])
def test_a_jam_and_a_missing_rom_stop_the_step(tmp_path: Path, backend: str) -> None:
    ws = workspace(tmp_path, "probe_routine")
    jam = [{"cell": "$C000", "value": "$02"}, {"reg": "pc", "value": "$C000"}]
    s = start(ws, tmp_path, backend, "j", overrides=jam)
    (v,) = session.step(s, StepRequest())["variants"]
    assert (v["stop"]["reason"], v["stop"]["pc"], v["stop"]["detail"]) == (
        "jam",
        "$C000",
        "opcode $02",
    )
    rom = [{"port": "data", "value": "$37"}, {"reg": "pc", "value": "$E000"}]
    s = start(ws, tmp_path, backend, "r", overrides=rom)
    (v,) = session.step(s, StepRequest())["variants"]
    assert v["stop"]["reason"] == "rom_missing"

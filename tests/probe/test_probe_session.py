"""Probe sessions and `rc64 probe` (state-probes spec, "Probe sessions", "Checkpoints"). A stub
that counts frames into RAM stands in for a backend; the real ones are `test_probe_sim.py`."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from rc64.cli import main
from rc64.probe import backends, session
from rc64.probe.backends import StepOutcome, StepRequest
from rc64.probe.machine import Machine
from rc64.store.workspace import Workspace

COUNTER = 0xC000
# a BASIC line `10 SYS2061` and `INC $D020 / JMP $080D`
PRG = bytes.fromhex("01080b080a009e32303631000000ee20d04c0d08")


class Stub:
    """Each frame adds one to `$C000` and two to the PC; the result says what it did."""

    name = "machine"
    authority = "inferred"

    def available(self) -> tuple[bool, str]:
        return True, "stub"

    def step(self, machine: Machine, request: StepRequest, info: dict[str, Any]) -> StepOutcome:
        m = machine.copy()
        n = request.frames or 1
        m.ram[COUNTER] = (m.ram[COUNTER] + n) & 0xFF
        m.cpu["pc"] = (m.cpu["pc"] + 2 * n) & 0xFFFF
        result = {
            "stop": {"reason": "frames", "pc": f"${m.cpu['pc']:04X}"},
            "registers": {"A": m.cpu["a"]},
            "assumed": [{"start": "$D012", "end": "$D013"}],
        }
        return StepOutcome(m, result)


@pytest.fixture
def stub(monkeypatch: pytest.MonkeyPatch) -> Stub:
    s = Stub()
    monkeypatch.setitem(backends.REGISTRY, "machine", s)
    return s


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    src = tmp_path / "loop.prg"
    src.write_bytes(PRG)
    w = Workspace(tmp_path / "ws")
    w.init(src, "prg", None, [])
    return w


def state_file(tmp_path: Path, overrides: list[dict[str, Any]] | None = None) -> Path:
    p = tmp_path / "state.json"
    p.write_text(json.dumps({"base": {"kind": "post_boot"}, "overrides": overrides or []}))
    return p


def stores(ws: Workspace) -> dict[str, str]:
    return {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in (ws.facts_path, ws.semantics_path, ws.unknowns_path, ws.project_path)
        if p.is_file()
    }


def probe(ws: Workspace, *args: str) -> int:
    return main(["probe", *args, "-w", str(ws.root)])


def test_start_runs_nothing(
    ws: Workspace, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    p = state_file(tmp_path, [{"cell": "$C000", "value": "$10"}])
    assert main(["probe", "start", str(ws.root), "--state", str(p)]) == 0
    assert capsys.readouterr().out.strip() == "p1"
    s = session.get(ws, "p1")
    assert s.meta["steps"] == 0 and s.steps() == []
    start = (s.dir / "start" / "0.vsf").read_bytes()
    assert (s.dir / "current" / "0.vsf").read_bytes() == start
    assert json.loads((s.dir / "state.json").read_text())["overrides"][0]["cell"] == "$C000"
    m = s.machine(0)
    assert (m.ram[COUNTER], m.cpu["pc"]) == (0x10, 0x080D)
    assert m.ram[0x080D:0x0810] == bytes.fromhex("ee20d0")


def test_list_show_drop(ws: Workspace, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    p = state_file(tmp_path, [{"fill": "$2000-$27FF", "value": 0}])
    assert probe(ws, "list") == 0
    assert "no probe sessions" in capsys.readouterr().out
    assert main(["probe", "start", str(ws.root), "--state", str(p), "--name", "one"]) == 0
    assert main(["probe", "start", str(ws.root), "--state", str(p), "--backend", "vice"]) == 0
    capsys.readouterr()
    assert probe(ws, "list") == 0
    out = capsys.readouterr().out
    assert "one" in out and "p1" in out and "vice" in out
    assert probe(ws, "show", "one") == 0
    out = capsys.readouterr().out
    assert "base post_boot" in out and "$2000-$27FF override" in out and "PC $080D" in out
    assert probe(ws, "show", "one", "--json") == 0
    assert json.loads(capsys.readouterr().out)["origins"][0]["variant"] == 0
    assert probe(ws, "drop", "one") == 0
    assert [s.name for s in session.sessions(ws)] == ["p1"]
    assert probe(ws, "drop", "one") == 1
    assert "no probe session 'one'" in capsys.readouterr().err


def test_a_name_in_use_is_refused(ws: Workspace, tmp_path: Path) -> None:
    session.start(ws, state_file(tmp_path), name="a")
    with pytest.raises(session.ProbeError, match="exists already"):
        session.start(ws, state_file(tmp_path), name="a")
    with pytest.raises(session.ProbeError, match="not a session name"):
        session.start(ws, state_file(tmp_path), name="../x")


def test_steps_continue(ws: Workspace, tmp_path: Path, stub: Stub) -> None:
    a = session.start(ws, state_file(tmp_path), name="a")
    b = session.start(ws, state_file(tmp_path), name="b")
    session.step(a, StepRequest(frames=10))
    session.step(a, StepRequest(frames=10))
    session.step(b, StepRequest(frames=20))
    assert (a.dir / "current" / "0.vsf").read_bytes() == (b.dir / "current" / "0.vsf").read_bytes()
    assert a.machine(0).ram[COUNTER] == 20 and a.meta["steps"] == 2
    first, second = (json.loads(p.read_text()) for p in a.steps())
    assert (first["step"], second["step"], second["authority"]) == (1, 2, "inferred")
    assert second["request"] == {"frames": 10}
    assert second["variants"][0]["assumed"] == [{"start": "$D012", "end": "$D013"}]


def test_step_on_cli(
    ws: Workspace, tmp_path: Path, stub: Stub, capsys: pytest.CaptureFixture[str]
) -> None:
    session.start(ws, state_file(tmp_path), name="a")
    assert probe(ws, "step", "a", "--frames", "3") == 0
    assert "stop: frames at $0813" in capsys.readouterr().out


@pytest.fixture
def no_display(monkeypatch: pytest.MonkeyPatch) -> None:
    from rc64.trace.vice import display  # noqa: PLC0415

    monkeypatch.setattr(display, "missing", lambda: ["Xvfb", "xdotool"])


def test_a_backend_that_cannot_run_refuses(
    ws: Workspace, tmp_path: Path, capsys: pytest.CaptureFixture[str], no_display: None
) -> None:
    session.start(ws, state_file(tmp_path), "vice", name="a")
    assert probe(ws, "step", "a", "--frames", "1") == 1
    err = capsys.readouterr().err
    assert "the vice backend cannot run here: Xvfb missing" in err
    assert "install xorg-server-xvfb" in err and "xdotool missing" in err
    assert session.get(ws, "a").meta["steps"] == 0


def test_check(stub: Stub, capsys: pytest.CaptureFixture[str], no_display: None) -> None:
    assert main(["probe", "--check"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].split()[:2] == ["sandbox", "yes"] and out[1].split()[:2] == ["machine", "yes"]
    assert out[2].split()[:2] == ["vice", "no"]
    assert "Xvfb missing" in out[2] and "install xdotool" in out[2]


def test_a_branch_starts_from_its_checkpoint(ws: Workspace, tmp_path: Path, stub: Stub) -> None:
    a = session.start(ws, state_file(tmp_path), name="a")
    session.step(a, StepRequest(frames=30))
    assert probe(ws, "checkpoint", "a", "combat") == 0
    at_checkpoint = (a.dir / "current" / "0.vsf").read_bytes()
    session.step(a, StepRequest(frames=5))
    assert probe(ws, "branch", "combat", "--name", "left") == 0
    assert probe(ws, "branch", "a/combat", "--name", "right", "--backend", "vice") == 0
    left, right = session.get(ws, "left"), session.get(ws, "right")
    for s in (left, right):
        assert (s.dir / "start" / "0.vsf").read_bytes() == at_checkpoint
        assert s.meta["parent"] == "a/combat"
        assert s.origins()[0]["ranges"][0]["from"] == "checkpoint a/combat"
    assert (left.meta["backend"], right.meta["backend"]) == ("machine", "vice")
    session.step(left, StepRequest(frames=1))
    session.step(session.get(ws, "a"), StepRequest(frames=0))
    assert left.machine(0).ram[COUNTER] == 31
    # a checkpoint is a base and a region source for a state file
    p = tmp_path / "from.json"
    p.write_text(
        json.dumps(
            {
                "base": {"kind": "checkpoint", "name": "a/combat"},
                "overrides": [{"region": "$C000-$C000", "from": {"checkpoint": "combat"}}],
            }
        )
    )
    c = session.start(ws, p, name="c")
    assert c.machine(0).ram[COUNTER] == 30


def test_an_ambiguous_checkpoint_is_refused(ws: Workspace, tmp_path: Path) -> None:
    for n in ("a", "b"):
        session.checkpoint(session.start(ws, state_file(tmp_path), name=n), "x")
    with pytest.raises(session.ProbeError, match="ambiguous: a/x, b/x"):
        session.branch(ws, "x")
    assert session.branch(ws, "b/x").meta["parent"] == "b/x"
    with pytest.raises(session.ProbeError, match="has a checkpoint 'x' already"):
        session.checkpoint(session.get(ws, "a"), "x")


def test_variants_are_stepped_and_checkpointed_together(
    ws: Workspace, tmp_path: Path, stub: Stub
) -> None:
    a = session.start(ws, state_file(tmp_path), name="a")
    meta = a.meta  # (a second variant, as `--each` makes them)
    meta["variants"].append({"label": "B", "each": {}, "context": ""})
    a.save_meta(meta)
    for d in ("start", "current"):
        (a.dir / d / "1.vsf").write_bytes((a.dir / d / "0.vsf").read_bytes())
    res = session.step(a, StepRequest(frames=2))
    assert [v["label"] for v in res["variants"]] == ["", "B"]
    session.checkpoint(a, "k")
    assert sorted(p.name for p in (a.dir / "checkpoints" / "k").glob("*.vsf")) == ["0.vsf", "1.vsf"]


def test_no_probe_command_writes_the_stores(ws: Workspace, tmp_path: Path, stub: Stub) -> None:
    before = stores(ws)
    p = state_file(tmp_path)
    assert main(["probe", "start", str(ws.root), "--state", str(p), "--name", "a"]) == 0
    assert probe(ws, "step", "a", "--frames", "4") == 0
    assert probe(ws, "checkpoint", "a", "k") == 0
    assert probe(ws, "branch", "k", "--name", "b") == 0
    assert probe(ws, "show", "b") == 0
    assert probe(ws, "list") == 0
    assert probe(ws, "drop", "a") == 0
    assert probe(ws, "drop", "b") == 0
    assert stores(ws) == before
    assert sorted(p.name for p in ws.dir.iterdir()) == sorted(
        ["probes", "project.json", "directives.json", "semantics.json", "input"]
    )


def test_bad_state_files_exit_one(
    ws: Workspace, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    p = tmp_path / "bad.json"
    p.write_text(json.dumps({"base": {"kind": "input"}}))
    assert main(["probe", "start", str(ws.root), "--state", str(p)]) == 1
    assert "not a snapshot (use post_boot)" in capsys.readouterr().err
    p.write_text("{")
    assert main(["probe", "start", str(ws.root), "--state", str(p)]) == 1
    assert "not JSON" in capsys.readouterr().err
    assert session.sessions(ws) == []


def test_the_workspaces_own_snapshot_input(tmp_path: Path) -> None:
    from rc64.load import vsf  # noqa: PLC0415

    src = tmp_path / "game.vsf"
    src.write_bytes(vsf.build(bytes([0x5A]) * 0x10000, {"pc": 0x4000, "sp": 0xF0}))
    w = Workspace(tmp_path / "snapws")
    w.init(src, "vsf", None, [])
    p = tmp_path / "in.json"
    p.write_text(json.dumps({"base": {"kind": "input"}, "overrides": [{"reg": "a", "value": 9}]}))
    s = session.start(w, p)
    m = s.machine(0)
    assert (m.cpu["pc"], m.cpu["a"], m.ram[0x1234]) == (0x4000, 9, 0x5A)
    assert s.origins()[0]["ranges"][0]["from"] == "the workspace's snapshot input"

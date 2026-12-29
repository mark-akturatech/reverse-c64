"""The analysis fill on analysed test programs (state-probes spec, "The analysis fills what it
knows"): `callee_sets_01` for single values, `sb_set_context` for `$01 = {$35,$37}`."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import run
from rc64.analyze.util import hx
from rc64.cli import main
from rc64.load import roms
from rc64.probe import session, state
from rc64.store.workspace import Workspace

pytestmark = needs_kickass


@pytest.fixture(autouse=True)
def no_roms(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(roms, "search_dirs", list)


def workspace(tmp_path: Path, name: str) -> Workspace:
    r = run(name)
    shutil.copytree(r.ws.root, tmp_path / "ws")
    return Workspace(tmp_path / "ws")


def state_file(tmp_path: Path, obj: dict[str, Any]) -> Path:
    p = tmp_path / "state.json"
    p.write_text(json.dumps(obj))
    return p


def test_single_values_from_the_context(tmp_path: Path) -> None:
    ws = workspace(tmp_path, "callee_sets_01")
    r = run("callee_sets_01")
    bank, last = r.sym("bank_out"), 0x0801 + len(r.prg) - 3
    obj = {"base": {"kind": "post_boot"}, "routine": hx(bank)}
    s = session.start(ws, state_file(tmp_path, obj), "sandbox", "fill")
    m = s.machine(0)
    assert (m.cpu["pc"], m.port_data, m.flag("i")) == (bank, 0x37, 1)
    (o,) = s.origins()
    regs = o["registers"]
    assert regs["$01"]["origin"] == regs["I"]["origin"] == regs["PC"]["origin"] == "analysis"
    assert regs["$01"]["from"] == "context $081D:$080F"
    # the PRG's own bytes are the base's, as LOAD leaves them
    assert {
        "space": "ram",
        "range": f"$0801-{hx(last)}",
        "origin": "base",
        "from": "post_boot: the PRG as LOAD leaves it",
    } in o["ranges"]


def test_an_override_wins_over_the_analysis(tmp_path: Path) -> None:
    ws = workspace(tmp_path, "callee_sets_01")
    bank = run("callee_sets_01").sym("bank_out")
    obj = {
        "base": {"kind": "post_boot"},
        "routine": hx(bank),
        "overrides": [{"port": "data", "value": "$35"}],
    }
    s = session.start(ws, state_file(tmp_path, obj), "sandbox")
    assert s.machine(0).port_data == 0x35
    assert s.origins()[0]["registers"]["$01"]["origin"] == "override"


def test_a_set_takes_its_lowest_member(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ws = workspace(tmp_path, "sb_set_context")
    show = run("sb_set_context").sym("show")
    p = state_file(tmp_path, {"base": {"kind": "post_boot"}, "routine": hx(show)})
    assert main(["probe", "start", str(ws.root), "--state", str(p), "--name", "low"]) == 0
    assert main(["probe", "show", "low", "-w", str(ws.root)]) == 0
    out = capsys.readouterr().out
    assert "chose $0001: {$35,$37} -> $35 (lowest member)" in out
    assert session.get(ws, "low").machine(0).port_data == 0x35


def test_each_runs_one_machine_per_member(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ws = workspace(tmp_path, "sb_set_context")
    show = run("sb_set_context").sym("show")
    p = state_file(tmp_path, {"base": {"kind": "post_boot"}, "routine": hx(show)})
    args = ["probe", "start", str(ws.root), "--state", str(p), "--each", "$01", "--name", "both"]
    assert main(args) == 0
    assert "variant $0001=$37" in capsys.readouterr().out
    s = session.get(ws, "both")
    assert [v["label"] for v in s.variants()] == ["$0001=$35", "$0001=$37"]
    assert [s.machine(i).port_data for i in range(2)] == [0x35, 0x37]


def test_stale_facts_and_unknown_contexts_are_refused(tmp_path: Path) -> None:
    ws = workspace(tmp_path, "sb_set_context")
    show = run("sb_set_context").sym("show")
    p = state_file(tmp_path, {"base": {"kind": "post_boot"}, "routine": hx(show), "context": "x"})
    with pytest.raises(state.StateError, match="its contexts"):
        session.start(ws, p)
    p = state_file(tmp_path, {"base": {"kind": "post_boot"}, "routine": "$0900"})
    with pytest.raises(state.StateError, match="not a routine entry"):
        session.start(ws, p)
    later = ws.facts_path.stat().st_mtime + 10
    import os  # noqa: PLC0415

    os.utime(ws.input_path, (later, later))
    p = state_file(tmp_path, {"base": {"kind": "post_boot"}, "routine": hx(show)})
    with pytest.raises(state.StateError, match="rc64 analyze"):
        session.start(ws, p)
    assert session.sessions(ws) == []

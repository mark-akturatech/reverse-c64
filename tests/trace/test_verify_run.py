"""`rc64 verify --run`: the command, `.rc64/verify_run.json`, the stale check and
what `rc64 status` and `docs/VERIFICATION.md` show of it. Every run is on the machine
recorder with no ROM image."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest
from comparehelp import copy, relaunch, snapshot

from conftest import needs_kickass
from programs import run
from rc64 import verify, verify_run
from rc64.cli import main
from rc64.cli_ws import status_lines
from rc64.facts import Facts
from rc64.load import roms
from rc64.render import verification
from rc64.store import schema
from rc64.store.workspace import Workspace

pytestmark = needs_kickass
GOLDEN = Path(__file__).parents[1] / "data" / "golden"


@pytest.fixture(autouse=True)
def no_roms(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(roms, "search_dirs", list)


def _golden(name: str, text: str) -> None:
    path = GOLDEN / name
    if os.environ.get("RC64_UPDATE_GOLDEN"):
        path.write_text(text)
    assert path.is_file(), f"missing golden file {path} (set RC64_UPDATE_GOLDEN=1)"
    assert text == path.read_text(), f"{name} differs from its golden file"


def _section(ws: Workspace) -> str:
    """The comparison's section of VERIFICATION.md, the digest (which moves with any change
    to the renderer) replaced."""
    text = verification.markdown("x", ws, Facts.load(ws))
    start = text.index("## Behaviour comparison")
    body = text[start : text.index("## What was run")]
    return body.replace(str(verify_run.load(ws)["source_digest"]), "<digest>")  # type: ignore[index]


def _run_line(ws: Workspace) -> list[str]:
    return [ln for ln in status_lines(ws) if ln.startswith("run:")]


def test_a_workspace_without_a_comparison_shows_nothing_of_one(tmp_path: Path) -> None:
    ws = copy(snapshot("cmp_run", "main"), tmp_path)
    assert "Behaviour comparison" not in verification.markdown("x", ws, Facts.load(ws))
    assert _run_line(ws) == [] and verify_run.load(ws) is None


def test_a_passing_comparison_is_saved_and_shown(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ws = copy(snapshot("cmp_run", "main"), tmp_path)
    before = ws.facts_path.read_bytes()
    assert main(["verify", str(ws.root), "--run", "--frames", "20"]) == 0
    out = capsys.readouterr().out
    assert out.startswith(
        "PASS  restore build against cmp_run.vsf: 20 of 20 frames on the machine recorder, "
        "nothing differs"
    )
    assert "handover at $" in out and "not compared: " in out and "ROM image" in out
    v = json.loads(verify_run.path(ws).read_text())
    schema.validate(v, "verify_run")
    assert (v["status"], v["verdict"], v["target"], v["backend"]) == (
        "PASS",
        "equal",
        "restore",
        "machine",
    )
    assert v["counts"] == {"behaviour": 0, "timing": 0} and v["differences"] == []
    assert v["script"] is None and v["frames"] == v["ran"] == 20
    assert (
        v["source_digest"]
        == json.loads((ws.build_dir / "verify.json").read_text())["source_digest"]
    )
    assert v["build_sha256"] == verify.sha256((ws.build_dir / "restore.prg").read_bytes())
    assert ws.facts_path.read_bytes() == before
    assert _run_line(ws) == [
        "run: PASS restore build on the machine recorder, 20 of 20 frames, nothing differs"
    ]
    _golden("cmp_run.verify_run.pass.md", _section(ws))
    assert main(["docs", str(ws.root)]) == 0
    assert "## Behaviour comparison" in (ws.docs_dir / "VERIFICATION.md").read_text()


def test_an_input_script_is_run_on_both_sides_and_recorded(tmp_path: Path) -> None:
    ws = copy(snapshot("cmp_run", "main"), tmp_path)
    script = tmp_path / "fire.json"
    script.write_text('{"events": [{"frame": 1, "joy2": ["fire"]}]}')
    args = ["verify", str(ws.root), "--run", "--frames", "4", "--input", str(script)]
    assert main([*args, "--target", "restore", "--backend", "machine", "--strict"]) == 0
    v = verify_run.load(ws)
    assert v is not None and v["script"]["source"] == "file:fire.json" and v["strict"]
    assert "input script: file:fire.json" in _section(ws)
    script.write_text('{"events": [{"frame": 3}, {"frame": 1}]}')
    assert main(args) == 2


def _plant(ws: Workspace, tmp_path: Path) -> None:
    """Replace the restore build by one whose launcher does not restore `$D01A` and on."""

    def cut(restore: dict[str, list[int]]) -> None:
        restore["vic"] = restore["vic"][:0x1A]

    prg, clobbered = relaunch(ws, tmp_path / "launcher", cut)
    (ws.build_dir / "restore.prg").write_bytes(prg)
    meta = ws.build_dir / "restore.json"
    rec = json.loads(meta.read_text())
    rec.update(sha256=verify.sha256(prg), clobbered=clobbered)
    meta.write_text(json.dumps(rec))


def test_a_build_that_behaves_differently_fails_and_names_the_cells(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ws = copy(snapshot("cmp_run", "main"), tmp_path)
    _plant(ws, tmp_path)
    assert main(["verify", str(ws.root), "--run", "--frames", "20"]) == 1
    out = capsys.readouterr().out
    assert out.startswith("FAIL  restore build against cmp_run.vsf: 20 of 20 frames")
    assert "behaviour $D01A (register): original $01, build $00" in out
    assert "last written by not written / not written" in out
    v = verify_run.load(ws)
    assert v is not None and v["status"] == "FAIL" and v["verdict"] == "behaviour"
    assert v["counts"]["behaviour"] == len(v["differences"]) >= 4 and v["counts"]["timing"] == 0
    cells = {d["cell"]: d for d in v["differences"]}
    # the interrupt never comes: the border, the frame counter and colour RAM stand still
    assert {"$D01A", "$D020", "$D800"} <= set(cells)
    assert cells["$D020"]["writer_original"].endswith(" inc")
    assert cells["$D020"]["writer_build"] is None
    assert _run_line(ws)[0].startswith("run: FAIL restore build on the machine recorder")
    _golden("cmp_run.verify_run.fail.md", _section(ws))


def test_a_result_is_stale_once_the_source_changes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ws = copy(snapshot("cmp_run", "main"), tmp_path)
    assert main(["verify", str(ws.root), "--run", "--frames", "3"]) == 0
    assert "the result applies" in _section(ws)
    routine = Facts.load(ws).of("routine")[0].id
    assert main(["set", "label", routine, "count_and_show", "-w", str(ws.root)]) == 0
    assert main(["analyze", str(ws.root)]) == 0
    assert main(["build", str(ws.root)]) == 0
    assert "count_and_show:" in (ws.root / "src" / "program.asm").read_text()
    assert _run_line(ws) == [
        "run: PASS restore build on the machine recorder, 3 of 3 frames, nothing differs "
        "(stale: source changed since)"
    ]
    assert "- stale: the source has changed since" in _section(ws)
    capsys.readouterr()
    # the restore build is of the old source too: it is refused, not compared
    assert main(["verify", str(ws.root), "--run", "--frames", "3"]) == 2
    assert "built from another source" in capsys.readouterr().err
    assert main(["verify", str(ws.root)]) == 0
    assert main(["build", str(ws.root), "--target", "restore"]) == 0
    assert main(["verify", str(ws.root), "--run", "--frames", "3"]) == 0
    assert "stale" not in _run_line(ws)[0]


def test_no_build_and_a_run_that_cannot_finish_are_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ws = copy(snapshot("cmp_run", "main"), tmp_path)
    assert main(["verify", str(ws.root), "--run", "--target", "pruned"]) == 2
    assert "rc64 build --target pruned" in capsys.readouterr().err
    assert verify_run.load(ws) is None
    # a program that needs the KERNAL, on a machine without one: both sides stop in the ROM
    # in the same place, which is no comparison of the frames asked for
    shutil.rmtree(tmp_path / "ws")
    ws = copy(snapshot("kbctx_raster_irq", "wait", True), tmp_path)
    assert main(["verify", str(ws.root), "--run", "--frames", "5"]) == 2
    out = capsys.readouterr().out
    assert out.startswith("ERROR  restore build") and "rom_missing" in out
    assert "the comparison is not complete" in out
    v = verify_run.load(ws)
    assert v is not None and (v["status"], v["verdict"]) == ("ERROR", "incomplete")


def test_a_prg_input_runs_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    r = run("cmp_run")
    shutil.copytree(r.ws.root, tmp_path / "ws")
    ws = Workspace(tmp_path / "ws")
    assert main(["verify", str(ws.root), "--run"]) == 0
    assert "the build is the input byte for byte" in capsys.readouterr().out
    assert verify_run.load(ws) is None and _run_line(ws) == []
    p = ws.root / "src" / "program.asm"
    p.write_text(p.read_text() + "// edited\n")
    assert main(["verify", str(ws.root), "--run"]) == 1  # (the gate is not of this source)
    assert "has not passed for the source on disk" in capsys.readouterr().err

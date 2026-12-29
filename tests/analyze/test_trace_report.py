"""What the user sees of the runs: `rc64 status` reports coverage (observed and
simulated apart, per phase, the largest unreached regions, the conflict and contradiction
counts; one line without a trace), `rc64 show` marks derived, observed and seen values, and
`rc64 docs` gains a "Runs" section and an executed column only when there is a trace."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64 import show
from rc64.cli import main
from rc64.cli_ws import status_lines
from rc64.load import roms
from rc64.store.workspace import Workspace
from rc64.trace import tracefile
from tracehelp import hand_trace, machine_trace, with_traces

pytestmark = needs_kickass
GOLDEN = Path(__file__).parents[1] / "data" / "golden"
MOVES = ("up", "down", "left", "right")
HANDLER = ("irq", "irq+1", "irq+3", "irq+6", "irq+9", "irq+10")


def _golden(name: str, text: str) -> None:
    path = GOLDEN / name
    if os.environ.get("RC64_UPDATE_GOLDEN"):
        path.write_text(text)
    assert path.is_file(), f"missing golden file {path} (set RC64_UPDATE_GOLDEN=1)"
    assert text == path.read_text(), f"{name} differs from its golden file"


def _status(r: Ran) -> list[str]:
    return [ln for ln in status_lines(r.ws) if not ln.startswith("ROM set:")]


def _traced(port: int = 0x35) -> tuple[Ran, Ran]:
    """`trace_dispatch` with a simulated run that pressed up and down (phases `title` and
    `play`) and a hand-made observed run that entered the handler with `$01` = `port`."""
    base = run("trace_dispatch")
    events = [
        {"frame": 0, "phase": "title"},
        {"frame": 1, "joy2": ["up"]},
        {"frame": 3, "phase": "play", "joy2": ["down"]},
    ]
    sim = machine_trace(base, 6, events)
    obs = hand_trace(base, "vice", HANDLER, {h: {"port": [port]} for h in HANDLER})
    return base, with_traces(base, {"machine-1": sim, "vice-1": obs})


def test_status_without_a_trace_is_one_line() -> None:
    lines = _status(run("trace_dispatch"))
    runs = [ln for ln in lines if ln.startswith("runs:") or "executed in a run" in ln]
    assert runs == ["runs: none (record one with `rc64 trace`, then `rc64 analyze`)"]


def test_status_reports_coverage_observed_and_simulated_apart() -> None:
    base, r = _traced()
    assert r.gate == "PASS"
    lines = _status(r)
    _golden("trace_dispatch.trace.status", "\n".join(lines) + "\n")
    text = "\n".join(lines)
    assert "runs: 2 (observed 1, simulated 1)" in text
    code = {
        a
        for o in r.of("object")
        if o.data["class"] == "code"
        for a in range(int(o.data["start"][1:], 16), int(o.data["end"][1:], 16))
    }
    irq = set(range(base.sym("irq"), base.sym("lo")))
    ran = {
        a
        for t in r.of("trace_exec")
        for a in range(int(t.data["start"][1:], 16), int(t.data["end"][1:], 16))
    }
    simulated = len((ran & code) - irq)
    assert f"observed {len(irq)} bytes" in text and f"simulated only {simulated} bytes" in text
    assert f"executed in a run: {100 * len(ran & code) / len(code):.1f}% " in text
    phases = next(ln for ln in lines if ln.startswith("per phase:"))
    assert "play " in phases and "title " in phases and "run " in phases  # (the hand-made run)
    assert "trace conflicts 0, contradictions 0" in text
    # the routines no run reached: left and right, each its own region, largest first
    i = next(i for i, ln in enumerate(lines) if ln.startswith("unreached code:"))
    regions = lines[i + 1 :]
    regions = regions[: next(j for j, ln in enumerate(regions) if not ln.startswith("  "))]
    assert 0 < len(regions) <= 10
    sizes = [int(ln.split()[1]) for ln in regions]
    assert sizes == sorted(sizes, reverse=True)
    for m in ("left", "right"):
        assert any(f"${base.sym(m):04X}-" in ln for ln in regions)
    assert not any(f"${base.sym('up'):04X}-" in ln for ln in regions)


def test_status_counts_contradictions() -> None:
    _base, r = _traced(port=0x36)
    text = "\n".join(_status(r))
    n = sum(1 for u in r.ws.read_unknowns() if u["kind"] == "contradiction")
    assert n > 0 and f"contradictions {n} (see unknowns.json)" in text


def test_show_marks_derived_observed_and_seen() -> None:
    base, r = _traced()
    text = show.routine(r.ws, base.sym("irq"))
    _golden("trace_dispatch.irq.show", text + "\n")
    # the handler's entry $01: derived $35, observed $35, shown once with both marks
    assert ";     banking $01=$35 (derived, observed)" in text
    assert text.count("$01=$35") == 1
    assert "--- runs: entry executed (observed: machine-1, vice-1)" in text
    # where the state has no value, what a run saw, marked as seen
    assert "A=? (seen in a" in text
    listing = [ln for ln in text.splitlines() if ln.startswith("  ")]
    assert listing and all("[observed, ran observed]" in ln for ln in listing)
    # a routine no run reached says so, and its instructions are marked not run
    left = show.routine(r.ws, base.sym("left"))
    assert "--- runs: no run reached this routine's entry" in left
    assert all("not run]" in ln for ln in left.splitlines() if ln.startswith("  "))
    up = show.routine(r.ws, base.sym("up"))
    assert all("ran simulated]" in ln for ln in up.splitlines() if ln.startswith("  "))
    # and without a trace, no mark at all
    plain = show.routine(base.ws, base.sym("irq"))
    assert "runs:" not in plain and "[" not in "".join(plain.splitlines()[-6:])


def test_show_names_a_contradiction_in_the_banner() -> None:
    base, r = _traced(port=0x36)
    text = show.routine(r.ws, base.sym("irq"))
    assert "banking $01=$35 (derived; a run saw $36: contradiction)" in text
    assert "contradiction $0001: a run saw $36" in text


def _docs(ws: Workspace, capsys: pytest.CaptureFixture[str]) -> dict[str, str]:
    assert main(["docs", str(ws.root)]) == 0
    capsys.readouterr()
    return {
        n: (ws.docs_dir / n).read_text()
        for n in ("MEMORY_MAP.md", "memory_map.json", "VERIFICATION.md", "DATA_FORMATS.md")
    }


def test_docs_gain_runs_and_an_executed_column(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base, r = _traced()
    shutil.copytree(r.ws.root, tmp_path / "ws")
    docs = _docs(Workspace(tmp_path / "ws"), capsys)
    ver = docs["VERIFICATION.md"]
    runs = ver[ver.index("## Runs") : ver.index("## Records by evidence")]
    _golden("trace_dispatch.runs.md", runs)
    assert "| emulator traces | 2 runs (observed 1, simulated 1) |" in ver
    assert "| vice-1 | vice | observed |" in runs and "| machine-1 | machine | simulated |" in runs
    assert "were only read" not in ver
    mm = docs["MEMORY_MAP.md"]
    _golden("trace_dispatch.memory_map.md", mm)
    assert "| evidence | executed |" in mm
    irq = next(ln for ln in mm.splitlines() if ln.startswith(f"| ${base.sym('irq'):04X} "))
    assert irq.endswith("| observed 11 |")
    left = next(ln for ln in mm.splitlines() if ln.startswith(f"| ${base.sym('left'):04X} "))
    assert left.endswith("|  |")
    assert '"executed"' in docs["memory_map.json"]


def _rebuild(ws: Workspace) -> None:
    for cmd in ("analyze", "build", "verify"):
        assert main([cmd, str(ws.root)]) == 0


def test_docs_without_a_trace_are_as_before(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A workspace whose runs were dropped and analysed again writes the docs of one that
    never had a run: no "Runs" section, no executed column."""
    monkeypatch.setattr(roms, "search_dirs", list)
    base, r = _traced()
    shutil.copytree(base.ws.root, tmp_path / "plain")
    _rebuild(Workspace(tmp_path / "plain"))
    plain = _docs(Workspace(tmp_path / "plain"), capsys)
    assert "## Runs" not in plain["VERIFICATION.md"] and "executed" not in plain["MEMORY_MAP.md"]
    assert '"executed"' not in plain["memory_map.json"]
    assert "| emulator traces | not run |" in plain["VERIFICATION.md"]
    shutil.copytree(r.ws.root, tmp_path / "ws")
    ws = Workspace(tmp_path / "ws")
    for name in ("machine-1", "vice-1"):
        assert main(["trace", str(ws.root), "--drop", name]) == 0
    assert tracefile.files(ws.trace_dir) == []
    _rebuild(ws)
    assert _docs(ws, capsys) == plain


def test_the_commands_print_the_marks(capsys: pytest.CaptureFixture[str]) -> None:
    base, r = _traced()
    assert main(["status", str(r.ws.root)]) == 0
    out = capsys.readouterr().out
    assert "executed in a run: " in out and "unreached code: " in out
    assert main(["show", "-w", str(r.ws.root), "routine", f"{base.sym('irq'):04X}"]) == 0
    assert "banking $01=$35 (derived, observed)" in capsys.readouterr().out
    assert main(["status", str(base.ws.root)]) == 0
    assert "runs: none" in capsys.readouterr().out

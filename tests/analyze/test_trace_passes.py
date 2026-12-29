"""trace_coverage and trace_state: no trace gives no record, runs merge and each
range names its runs, a trace of another input is skipped and named, and the authority follows
the recorder (`observed` from an observed trace, `inferred` from a simulated one)."""

from __future__ import annotations

import atexit
import hashlib
import shutil
import tempfile
from pathlib import Path

import pytest

from conftest import needs_kickass
from programs import Ran, rerun, run
from rc64.analyze.util import parse_hex
from rc64.cli import main
from rc64.load import roms
from rc64.trace import inputs, recorder, tracefile
from rc64.trace.tracefile import Phase, Trace, Values

pytestmark = needs_kickass
TYPES = ("trace_exec", "trace_access", "trace_patch", "trace_value", "trace_transfer")


def _with(base: Ran, traces: dict[str, Trace]) -> Ran:
    tmp = Path(tempfile.mkdtemp(prefix="rc64-tr-"))
    atexit.register(shutil.rmtree, tmp, True)
    shutil.copytree(base.ws.root, tmp / "ws")
    for name, tr in traces.items():
        tracefile.save(tr, tmp / "ws" / ".rc64" / "trace" / f"{name}{tracefile.SUFFIX}")
    return rerun(base, root=tmp)


def _drive(base: Ran, *moves: str) -> Trace:
    sc = inputs.from_json({"events": [{"frame": 1 + i, "joy2": [m]} for i, m in enumerate(moves)]})
    return recorder.record(base.prg, "prg", {}, 2 + len(moves), sc, "trace_dispatch.prg", "d")


def _covering(r: Ran, a: int) -> list[dict[str, object]]:
    return [
        d
        for d in r.data("trace_exec")
        if parse_hex(str(d["start"])) <= a < parse_hex(str(d["end"]))
    ]


def test_no_trace_gives_no_record() -> None:
    r = run("trace_dispatch")
    assert all(r.of(t) == [] for t in (*TYPES, "trace_handler"))
    assert r.of("unknown.trace_coverage") == [] and r.gate == "PASS"


def test_two_runs_merge_and_each_range_names_its_runs() -> None:
    base = run("trace_dispatch")
    r = _with(base, {"a": _drive(base, "up"), "b": _drive(base, "down")})
    assert r.gate == "PASS"
    (up,) = _covering(r, base.sym("up"))
    (down,) = _covering(r, base.sym("down"))
    (loop,) = _covering(r, base.sym("loop"))
    assert up["runs"] == ["a"] and down["runs"] == ["b"] and loop["runs"] == ["a", "b"]
    assert loop["phases"] == ["run"] and loop["evidence"] == "simulated"
    assert all(x.authority == "inferred" for t in TYPES for x in r.of(t))
    assert f"${base.sym('loop'):04X}" in loop["starts"]  # type: ignore[operator]
    site = f"${base.sym('go') + 8:04X}"
    (t,) = [d for d in r.data("trace_transfer") if d["site"] == site]
    assert t["kind"] == "rts" and t["runs"] == ["a", "b"]
    assert t["targets"] == [f"${base.sym('up'):04X}", f"${base.sym('down'):04X}"]
    (h,) = r.of("trace_handler")
    assert h.authority == "inferred"
    assert h.data["handler"] == f"${base.sym('irq'):04X}" and h.data["port"] == [0x35]
    values = {k: v for d in r.data("trace_value") for k, v in d["ins"].items()}
    assert values[f"${base.sym('loop'):04X}"]["port"] == [0x35]
    reads = [d for d in r.data("trace_access") if d["access"] == "read"]
    assert any(parse_hex(d["start"]) <= base.sym("lo") < parse_hex(d["end"]) for d in reads)


def test_a_trace_of_another_input_is_skipped_and_named() -> None:
    base = run("trace_dispatch")
    other = _drive(base, "up")
    other.input_sha256 = "0" * 64
    r = _with(base, {"good": _drive(base, "down"), "stale": other})
    (u,) = r.unknowns("trace_input")
    assert u.data["where"] == f"stale{tracefile.SUFFIX}" and "SHA-256" in u.data["why"]
    assert {x for d in r.data("trace_exec") for x in d["runs"]} == {"good"}


def test_an_observed_trace_gives_observed_records() -> None:
    base = run("trace_dispatch")
    ph = Phase("title")
    loop = base.sym("loop")
    ph.starts, ph.exec = {loop}, {loop, loop + 1, loop + 2}
    ph.read = {0xDC00}
    ph.values = {loop: {"a": Values([0x7F]), "port": Values([0x35])}}
    tr = Trace(
        "vice",
        hashlib.sha256(base.prg).hexdigest(),
        "trace_dispatch.prg",
        1,
        1,
        10,
        {"reason": "frames"},
    )
    tr.phases = [ph]
    sim = _drive(base, "up")
    r = _with(base, {"vice": tr, "sim": sim})
    (cover,) = [d for d in r.of("trace_exec") if d.data["runs"] == ["sim", "vice"]]
    assert cover.authority == "observed" and cover.data["evidence"] == "observed"
    (v,) = [x for x in r.of("trace_value") if f"${loop:04X}" in x.data["ins"]]
    assert v.authority == "observed"
    only_sim = [d for d in r.of("trace_exec") if d.data["runs"] == ["sim"]]
    assert only_sim and all(d.authority == "inferred" for d in only_sim)
    # the transfer and the handler only the simulated run saw stay inferred
    for t in ("trace_transfer", "trace_handler"):
        (x,) = r.of(t)
        assert (x.authority, x.data["runs"]) == ("inferred", ["sim"])


def test_analyze_trace_lists_both_passes(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(roms, "search_dirs", list)
    base = run("trace_dispatch")
    r = _with(base, {"a": _drive(base, "up")})
    assert main(["analyze", str(r.ws.root), "--trace"]) == 0
    out = capsys.readouterr().out
    assert "trace_coverage" in out and "trace_state" in out

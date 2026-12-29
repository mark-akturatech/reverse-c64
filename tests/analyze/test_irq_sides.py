"""The sides each routine runs on (irq-sides): handler parts through an indirect jump, a pointer
reused by a set-and-go dispatch, a guessed table bound a recorded run never takes, a restart
from the interrupt and a routine both sides call; evidence per side; the webs that split."""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

from conftest import needs_kickass
from programs import Ran, rerun, run
from rc64.analyze.state import sides
from rc64.analyze.util import hx
from rc64.trace import inputs, recorder, tracefile

pytestmark = needs_kickass


def _ctx(r: Ran, name: str) -> dict[str, Any]:
    rec = r.get(f"routine_context:r:{hx(r.sym(name))}")
    assert rec is not None, name
    return rec.data


def _traced(base: Ran) -> Ran:
    tmp = Path(tempfile.mkdtemp(prefix="rc64-sides-"))
    if not os.environ.get("RC64_KEEP"):
        atexit.register(shutil.rmtree, tmp, True)
    shutil.copytree(base.ws.root, tmp / "ws")
    tr = recorder.record(base.prg, "prg", {}, 20, inputs.idle_script(), "irq_sides.prg", "d")
    tracefile.save(tr, tmp / "ws" / ".rc64" / "trace" / f"run{tracefile.SUFFIX}")
    return rerun(base, root=tmp)


def test_handler_parts_are_interrupt_code() -> None:
    r = run("irq_sides")
    assert r.gate == "PASS"
    irq = hx(r.sym("irq"))
    for name in ("intro_a", "intro_b", "vgo"):
        c = _ctx(r, name)
        assert c["side"] == "irq" and c["handlers"] == [irq], name
        ev = c["side_evidence"]["irq"]
        assert ev["root"] == irq and ev["via"][0] == irq
    assert _ctx(r, "irq")["side"] == "irq"


def test_called_from_both_sides() -> None:
    c = _ctx(run("irq_sides"), "both_sub")
    assert c["side"] == "both"
    assert set(c["side_evidence"]) == {"irq", "mainline"}


def test_set_and_go_pointer_and_restart_stay_main_line() -> None:
    r = run("irq_sides")
    start = _ctx(r, "start")
    # the restart reached from the interrupt does not take the main loop onto its side
    assert start["side"] == "mainline" and "maybe" not in start
    # `game` reuses the handler's pointer for its own dispatch: the handler does not follow
    # it; the guessed bound of `vfn` ends where the code indexes `modes`,
    # so the interrupt no longer reaches `mode_b` (it stays a set-and-go maybe)
    c = _ctx(r, "mode_b")
    assert c["side"] == "mainline" and c["maybe"]["irq"]["why"] == "set_and_go"
    # (the restart block runs on the main line: its own block's side)
    assert "mainline" in _ctx(r, "game_only")["side_evidence"]


def test_a_run_drops_the_guessed_bound() -> None:
    base = run("irq_sides")
    r = _traced(base)
    assert r.gate == "PASS"
    for name in ("mode_a", "mode_b", "game_only"):
        c = _ctx(r, name)
        assert c["side"] == "mainline", name
        assert c["maybe"]["irq"]["why"] in ("set_and_go", "unseen_guess"), name
    assert _ctx(r, "both_sub")["side"] == "both"
    for name in ("v1", "v2", "v3"):
        assert _ctx(r, name)["side"] == "irq", name


def test_main_line_cell_webs_split() -> None:
    r = _traced(run("irq_sides"))
    (p,) = [c for c in r.of("cell_profile") if c.data["cell"] == "$0004"]
    webs = p.data["site_webs"]
    assert len(webs) == 2 and all(w.get("local") for w in webs)


def test_a_parallel_table_bounds_a_guessed_index() -> None:
    r = run("table_parallel_bound")
    assert r.gate == "PASS"
    (sm,) = [s.data for s in r.of("state_machine") if s.data.get("table") == hx(r.sym("fns"))]
    assert sm["bound"] == {"basis": "parallel_table", "count": 3}
    assert [s["target"] for s in sm["states"]] == [hx(r.sym(n)) for n in ("f1", "f2", "f3")]


def test_a_shared_pointer_keeps_the_loop_counter_per_site() -> None:
    r = run("voice_loop_shared_ptr")
    assert r.gate == "PASS"
    (sm,) = [s for s in r.of("state_machine") if s.data.get("table") == hx(r.sym("fns"))]
    assert sm.data["bound"] == {"basis": "loop_counter", "count": 3}
    assert [s["target"] for s in sm.data["states"]] == [hx(r.sym(n)) for n in ("f1", "f2", "f3")]
    # the index range follows `txa / asl / tay` to the Y-indexed load
    (ir,) = [x for x in r.of("index_range") if x.data["site"] == hx(r.sym("loop") + 3)]
    assert ir.data["reg"] == "y" and ir.data["values"] == [[0, 0], [2, 2], [4, 4]]


def test_a_handler_that_resets_the_stack_is_interrupt_code() -> None:
    """Such a handler is a restart and an interrupt root: its walk stops at every other restart,
    not at itself."""
    r = run("irq_stack_reset")
    assert r.gate == "PASS"
    for name in ("irq", "only_here"):
        c = _ctx(r, name)
        assert c["side"] == "irq" and c["handlers"] == [hx(r.sym("irq"))], name
    blocks, entries = sides.reach_from(r.res.view, r.sym("irq"))
    assert r.sym("only_here") in entries
    # the other restart is where the main line starts again: the interrupt's walk ends there
    assert not {r.sym("again"), r.sym("wait")} & blocks
    got = {b for b, names in sides.compute(r.res.view).blocks.items()
           if f"handler:{hx(r.sym('irq'))}" in names}  # fmt: skip
    assert got == blocks

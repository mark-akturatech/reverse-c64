"""The `routine_context` and `routine_shapes` passes."""

from __future__ import annotations

from typing import Any

from conftest import needs_kickass
from programs import Ran, run
from rc64.analyze.util import hx, parse_hex

pytestmark = needs_kickass


def _ctx(r: Ran, name: str) -> dict[str, Any]:
    rec = r.get(f"routine_context:r:{hx(r.sym(name))}")
    assert rec is not None, name
    return rec.data


def _cells(rs: list[list[str]]) -> set[int]:
    return {a for s, e in rs for a in range(parse_hex(s), parse_hex(e))}


def test_one_context_per_routine() -> None:
    r = run("ctx_phases")
    assert r.gate == "PASS" and r.res.converged
    ids = {c.id for c in r.of("routine_context")}
    assert ids == {f"routine_context:{x.id}" for x in r.of("routine")}


def test_phases_and_sides() -> None:
    r = run("ctx_phases")
    init, frame, tick = _ctx(r, "init"), _ctx(r, "frame"), _ctx(r, "tick")
    assert init["phase"] == "init" and "why" not in init and init["side"] == "mainline"
    assert _ctx(r, "start")["phase"] == "init"
    assert frame["phase"] == "steady" and frame["why"]["reason"] == "loop"
    assert frame["why"]["caller"] == f"r:{hx(r.sym('start'))}"
    assert frame["why"]["loop"].startswith(f"loop:{hx(r.sym('loop'))}")
    assert tick["phase"] == "steady" and tick["side"] == "irq"
    assert tick["why"] == {"reason": "irq", "handler": hx(r.sym("irq"))}
    # a callee of steady code is steady, citing its caller
    assert _ctx(r, "draw")["why"]["reason"] == "caller"


def test_read_and_write_sets() -> None:
    r = run("ctx_phases")
    init = _ctx(r, "init")
    # `peek` reads `seed` before anything writes it: so does its caller
    assert r.sym("seed") in _cells(init["reads"])
    # `mode` is stored before it is read on every path
    assert r.sym("mode") in _cells(init["writes"])
    assert r.sym("mode") not in _cells(init["reads"])
    # I/O registers are not cells
    assert not {a for a in _cells(_ctx(r, "peek")["writes"]) if 0xD000 <= a < 0xE000}
    # the entry reads `counter` through `frame` (INC reads first)
    assert r.sym("counter") in _cells(_ctx(r, "start")["reads"])


def test_state_machine_context() -> None:
    r = run("ctx_phases")
    (sm,) = r.of("state_machine")
    assert _ctx(r, "draw")["states"] == [
        {"machine": sm.id, "variable": hx(r.sym("mode")), "key": "value", "values": [2]}
    ]
    assert _ctx(r, "frame")["states"] == []


def test_shape_families() -> None:
    r = run("ctx_shapes")
    assert r.gate == "PASS"
    shape = {s.data["routine"]: s.data["hash"] for s in r.of("routine_shape")}
    p1, p2, p3 = (shape[f"r:{hx(r.sym(n))}"] for n in ("p1", "p2", "p3"))
    assert len(p1) == 12 and p1 == p2 and p3 != p1
    (fam,) = r.of("shape_family")
    assert fam.id == f"shape_family:{p1}" and fam.authority == "derived"
    assert fam.data["members"] == [f"r:{hx(r.sym('p1'))}", f"r:{hx(r.sym('p2'))}"]
    assert all(s.data["length"] for s in r.of("routine_shape"))

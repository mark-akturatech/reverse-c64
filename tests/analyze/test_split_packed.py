"""`split_packed` on purpose-built programs (static-splitters group 10)."""

from __future__ import annotations

from conftest import needs_kickass
from programs import Ran, run

pytestmark = needs_kickass


def ok(name: str) -> Ran:
    r = run(name)
    assert r.gate == "PASS", f"{name}: the rebuilt program is not byte-identical"
    assert r.res.converged, f"{name}: did not converge ({r.res.still_changing})"
    return r


def test_the_depacker_run_bounds_the_packed_block() -> None:
    r = ok("packed_rle")
    packed, after = r.sym("packed"), r.sym("after")
    (m,) = [m for m in r.of("idiom_match") if m.data["family"] == "decruncher"]
    assert (m.data["source"], m.data["dest"]) == ("$00FB", "$00FD")
    (p,) = r.of("piece.packed")
    assert (p.data["start"], p.data["end"]) == (f"${packed:04X}", f"${after:04X}")
    assert (p.data["kind"], p.data["basis"]) == ("packed", "depacker")
    assert m.id in p.supports
    (sp,) = r.of("split.packed")
    # 5 + 200 + 3 + 48 bytes from $C000
    assert sp.data["unpacks_to"] == ["$C000", "$C100"]
    assert r.of("unknown.split_packed") == []
    o = r.obj(packed + 3)
    assert (o.data["start"], o.data["end"], o.data["kind"]) == (
        f"${packed:04X}",
        f"${after:04X}",
        "packed",
    )
    assert r.obj(after).data["kind"] != "packed"


def test_a_depacker_that_never_ends_keeps_only_the_start() -> None:
    r = ok("packed_runaway")
    packed, after = r.sym("packed"), r.sym("after")
    (p,) = r.of("piece.packed")
    # the end is the next boundary other evidence gives: the table the program reads itself
    assert (p.data["start"], p.data["end"]) == (f"${packed:04X}", f"${after:04X}")
    assert p.authority == "inferred" and "unpacks_to" not in p.data
    (u,) = r.of("unknown.split_packed")
    assert u.data["kind"] == "packed_end" and u.data["where"] == f"${packed:04X}"
    assert "step_budget" in u.data["why"] and "split.packed_steps" in u.data["settle"]
    assert r.obj(after).data["kind"] != "packed"

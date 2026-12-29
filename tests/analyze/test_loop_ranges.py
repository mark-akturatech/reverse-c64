"""Index ranges inside a loop: a site that is not in the loop's only latch
comes before that latch's step and test in every iteration."""

from __future__ import annotations

from conftest import needs_kickass
from programs import run
from rc64.analyze.util import hx

pytestmark = needs_kickass


def test_a_site_jumped_over_to_the_step_never_sees_the_exit_value() -> None:
    r = run("loop_skip_step")
    assert r.gate == "PASS"
    rng = r.get(f"index_range:{hx(r.sym('read'))}")
    assert rng is not None and rng.data["values"] == [[0, 16]]

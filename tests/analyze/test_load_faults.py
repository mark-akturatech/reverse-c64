"""Faults `rc64 load` met on real disks (load-faults), on purpose-built programs."""

from __future__ import annotations

from conftest import needs_kickass
from programs import run_snapshot

pytestmark = needs_kickass


def test_a_stub_generated_over_text_settles_and_calls_the_kernal() -> None:
    # the screen's spaces decode as `JSR $2020`; the stub copy stores the operands of those
    # instructions, which become vectors and entries that walk more screen, one round late:
    # the runner freezes them absent (their support alternates with them) and the run settles
    r = run_snapshot("stub_over_text")
    assert r.gate == "PASS"
    assert r.res.converged, r.res.still_changing
    assert any(p["why"].endswith("frozen at absent") for p in r.res.parked)
    # the KERNAL under the snapshot's RAM is no entry, and nothing is rejected as not program
    assert [x.id for x in r.of("rejected_target") if x.data["why"] == "not_program_ram"] == []
    assert r.get("entry:$FFBA") is None and r.get("entry:$FFBD") is None
    assert r.get(f"entry:${r.sym('start'):04X}") is not None

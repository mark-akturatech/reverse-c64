"""A simulated run only adds: every record of the analysis without a trace is
still there with a simulated (machine recorder) trace, at the same authority and with the same
data. The trace may add records and add to a record (the runs under `seen`, a source of an
entry, a support); it never retracts, demotes or narrows one."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run
from tracehelp import machine_trace, with_traces

sys.path.insert(0, str(Path(__file__).parent.parent / "trace"))
from test_machine_recorder import standin_kernal  # noqa: E402

pytestmark = needs_kickass
# keys a trace may add to an existing record, and lists it may add members to
ADDED = frozenset({"seen", "sources", "port", "port_simulated"})
GROWS = {("entry", "sources"), ("object", "beat")}  # (what an object beat: one more loser)
# what changed since the previous analysis of the workspace: not a fact of this one
# (the digest folds the other records, which are checked themselves; a traced entry gains a
# source there as it does in `entry`)
SKIPPED = frozenset({"lineage", "program_digest"})


def lost(base: Ran, traced: Ran) -> list[str]:
    """Every way a record of `base` is missing, weaker or different in `traced`."""
    out: list[str] = []
    now = {r.id: r for r in traced.res.view.all()}
    for old in base.res.view.all():
        if old.type in SKIPPED:
            continue
        new = now.get(old.id)
        if new is None:
            out.append(f"{old.id}: gone")
            continue
        if new.authority != old.authority:
            out.append(f"{old.id}: {old.authority} became {new.authority}")
        if not set(old.supports) <= set(new.supports):
            out.append(f"{old.id}: lost supports {sorted(set(old.supports) - set(new.supports))}")
        for k, v in old.data.items():
            got: Any = new.data.get(k)
            if (old.type, k) in GROWS and got is not None and all(x in got for x in v):
                continue
            if got != v:
                out.append(f"{old.id}: {k} was {v!r}, is {got!r}")
        extra = set(new.data) - set(old.data) - ADDED
        if extra:
            out.append(f"{old.id}: gained {sorted(extra)}")
    return out


def _simulated(name: str, frames: int = 20) -> tuple[Ran, Ran]:
    base = run(name)
    return base, with_traces(base, {"t": machine_trace(base, frames, rom=standin_kernal())})


# programs whose simulated run sees what the static analysis has in another form: a patch, an
# RTS dispatch, an indirect jump, interrupts, a banked-out KERNAL, an RTS-trick, a jam
PROGRAMS = (
    "trace_reuse",
    "trace_dispatch",
    "trace_hidden",
    "trace_skip",
    "irq_install",
    "patched_jsr",
    "patched_jmp_entry",
    "patched_branch",
    "rts_dispatch",
    "table_dispatch_six",
    "int_jump_call",
    "kbctx_raster_irq",
)


@pytest.mark.parametrize("name", PROGRAMS)
def test_a_simulated_trace_leaves_every_static_record_in_place(name: str) -> None:
    base, r = _simulated(name)
    assert r.gate == "PASS"
    assert r.of("trace_exec"), "the run recorded nothing"
    assert lost(base, r) == []


def test_start_up_code_written_over_later_keeps_what_it_proved() -> None:
    """The Archon case: its start-up code installs the vectors and is a buffer afterwards. The
    run sees the bytes change; that must not make the instruction patched code, whose operand
    the state walk gives up (the vector's value, its target and the routine behind it went)."""
    base, r = _simulated("trace_reuse")
    start, tick = base.sym("start"), base.sym("tick")
    (seen,) = r.of("patch_seen")
    assert seen.authority == "inferred" and seen.data["cell"] == f"${start + 1:04X}"
    assert seen.data["values"] == [0] and seen.data["evidence"] == "simulated"
    assert r.of("patched_ins") == [] and r.of("generated_region") == []
    v = r.get(f"vector_value:$0334>${tick:04X}@${base.sym('tick') - 3:04X}")
    assert v is not None and v.authority == "derived"
    assert [x.authority for x in r.of("routine") if x.data["entry"] == f"${tick:04X}"] == [
        "derived"
    ]
    # the same from an observed run: still no patched code (a run cannot say the byte ever
    # executed with its new value), and nothing the static analysis proved is lost
    tr = machine_trace(base, 20, rom=standin_kernal())
    tr.recorder = "vice"
    obs = with_traces(base, {"t": tr})
    assert obs.gate == "PASS" and obs.of("patched_ins") == []
    assert [p.authority for p in obs.of("patch_seen")] == ["observed"]
    assert {x.id for x in base.of("ins")} <= {x.id for x in obs.of("ins")}
    v = obs.get(v.id)
    assert v is not None and v.authority == "observed"


def test_a_simulated_patched_call_does_not_make_the_image_target_a_guess() -> None:
    """A simulated run that saw a `JSR` leave for another address than its operand (the
    recorder calls it patched) gives a candidate, not a value at the site: with one there
    the walker would stop trusting the image's operand."""
    from rc64.trace.tracefile import Transfer  # noqa: PLC0415
    from tracehelp import addr, hand_trace  # noqa: PLC0415

    base = run("trace_hidden")
    site = addr(base, "odd+5")  # jsr proven
    tr = hand_trace(base, "machine", ["start", "odd+5"])
    tr.phases[0].transfers[site] = Transfer("patched", None, {base.sym("hidden")})
    r = with_traces(base, {"t": tr})
    assert r.gate == "PASS" and lost(base, r) == []
    hidden = f"${base.sym('hidden'):04X}"
    assert not [x for x in r.of("vector_value") if x.data["target"] == hidden]
    assert r.get(f"vector_candidate:${site + 1:04X}>{hidden}") is not None
    call = r.get(f"edge:${site:04X}>${base.sym('proven'):04X}:call")
    assert call is not None and call.authority == "derived" and "image_operand" not in call.data

"""Vector tracking, the interrupt model and `smc` take what runs saw: an observed
transfer is an edge and a `vector_value`, an observed interrupt entry is a `handler_root` with
its source and `$01`, and an observed patch backs `patched_ins`. Authority follows the trace;
every program still round-trips."""

from __future__ import annotations

import sys
from pathlib import Path

from conftest import needs_kickass
from programs import Ran, run
from rc64.trace.tracefile import Handler, Patch, Trace, Transfer, Values
from tracehelp import addr, hand_trace, machine_trace, with_traces

sys.path.insert(0, str(Path(__file__).parent.parent / "trace"))
from test_machine_recorder import standin_kernal  # noqa: E402

pytestmark = needs_kickass
MOVES = ("up", "down", "left", "right")
HIDDEN = ("start", "start+3", "start+4", "over", "odd+2", "odd+5", "odd+8")


def _dispatch(recorder: str) -> tuple[Ran, Ran]:
    base = run("trace_dispatch")
    events = [{"frame": 1 + 2 * i, "joy2": [m]} for i, m in enumerate(MOVES)]
    tr = machine_trace(base, 10, events)
    tr.recorder = recorder  # (hand-made `observed`: what a VICE run of the same input saw)
    return base, with_traces(base, {"t": tr})


def test_an_observed_dispatch_gives_four_targets_and_four_entries() -> None:
    base, r = _dispatch("vice")
    assert r.gate == "PASS"
    site = f"${base.sym('go') + 8:04X}"
    at_site = [v for v in r.of("vector_value") if v.data.get("site") == site]
    assert [v.data["target"] for v in at_site] == [f"${base.sym(m):04X}" for m in MOVES]
    for v in at_site:
        assert v.authority == "observed" and "trace_transfer:" + site in v.supports
        assert v.data["seen"] == {"runs": ["t"], "evidence": "observed"}
    for m in MOVES:
        (e,) = [x for x in r.of("entry") if x.data["addr"] == f"${base.sym(m):04X}"]
        assert e.authority == "observed" and "vector:stack" in e.data["sources"]
    edges = [x for x in r.of("edge") if x.data["src"] == site]
    assert len(edges) == 4 and {x.data["kind"] for x in edges} == {"rts_dispatch"}
    assert {x.authority for x in edges} == {"observed"}


def test_a_simulated_dispatch_adds_its_runs_and_no_authority() -> None:
    base, r = _dispatch("machine")
    assert r.gate == "PASS"
    site = f"${base.sym('go') + 8:04X}"
    was = {v.id: v.authority for v in base.of("vector_value")}
    now = {v.id: v.authority for v in r.of("vector_value")}
    assert was == now
    (v, *_rest) = [v for v in r.of("vector_value") if v.data.get("site") == site]
    assert v.data["seen"] == {"runs": ["t"], "evidence": "simulated"}


def _jump(base: Ran, recorder: str, target: str) -> Trace:
    tr = hand_trace(base, recorder, HIDDEN)
    tr.phases[0].transfers[addr(base, "odd+8")] = Transfer("jmp_ind", 0xFB, {addr(base, target)})
    return tr


def test_an_unresolved_jump_takes_its_observed_target() -> None:
    base = run("trace_hidden")
    site, hidden = f"${base.sym('odd') + 8:04X}", f"${base.sym('hidden'):04X}"
    assert not [e for e in base.of("edge") if e.data["src"] == site]
    r = with_traces(base, {"t": _jump(base, "vice", "hidden")})
    assert r.gate == "PASS"
    v = r.get(f"vector_value:$00FB>{hidden}@{site}")
    assert v is not None and v.authority == "observed" and v.data["hardware"] is False
    (e,) = [e for e in r.of("edge") if e.data["src"] == site]
    assert (e.data["dst"], e.data["kind"], e.authority) == (hidden, "indirect_jump", "observed")
    (rt,) = [x for x in r.of("routine") if x.data["entry"] == hidden]
    assert rt.authority == "derived"  # (reached by the observed edge; no run executed it)
    # a run shows some of the places a jump goes: the value is marked, and the routine that
    # jumps still leaves for an unknown routine as it did (its summary is as it was)
    assert v.data["partial"] is True
    start = f"summary:${base.sym('start'):04X}"
    assert r.get(start).data["havoc"] == base.get(start).data["havoc"]  # type: ignore[union-attr]


def test_a_simulated_target_is_a_candidate_and_the_code_it_ran_is_inferred() -> None:
    """The machine recorder can be wrong: where it saw a jump go is a `vector_candidate`, not
    a value at the site, an edge or an entry. The code it executed there is inferred code
    through the walk's `exec_head`."""
    base = run("trace_hidden")
    site, hidden = f"${base.sym('odd') + 8:04X}", f"${base.sym('hidden'):04X}"
    tr = _jump(base, "machine", "hidden")
    sim = with_traces(base, {"t": tr})
    assert sim.gate == "PASS"
    assert not [v for v in sim.of("vector_value") if v.data["target"] == hidden]
    assert not [e for e in sim.of("edge") if e.data["src"] == site]
    assert not [x for x in sim.of("entry") if x.data["addr"] == hidden]
    c = sim.get(f"vector_candidate:$00FB>{hidden}")
    assert c is not None and c.authority == "inferred" and c.data["site"] == site
    assert c.data["seen"] == {"runs": ["t"], "evidence": "simulated"}
    # with the target's code executed too: an inferred entry from the walk, inferred code
    more = hand_trace(base, "machine", (*HIDDEN, "hidden", "again", "again+3", "again+4"))
    more.phases[0].transfers = tr.phases[0].transfers
    ran = with_traces(base, {"t": more})
    (en,) = [x for x in ran.of("entry") if x.data["addr"] == hidden]
    assert en.authority == "inferred" and en.data["sources"] == ["trace_exec_simulated"]
    assert [i.authority for i in ran.of("ins") if i.data["addr"] == hidden] == ["inferred"]
    assert not [e for e in ran.of("edge") if e.data["src"] == site] and ran.gate == "PASS"


def test_a_simulated_target_inside_a_proven_instruction_changes_nothing() -> None:
    base = run("trace_hidden")
    inside = f"${base.sym('proven') + 1:04X}"
    r = with_traces(base, {"t": _jump(base, "machine", "proven+1")})
    assert r.gate == "PASS"
    assert not [v for v in r.of("vector_value") if v.data["target"] == inside]
    assert r.get(f"vector_candidate:$00FB>{inside}") is not None
    assert {x.id for x in r.of("ins")} == {x.id for x in base.of("ins")}


def test_a_simulated_handler_the_stores_do_not_give_is_no_handler_root() -> None:
    base = run("trace_hidden")
    tr = hand_trace(base, "machine", HIDDEN)
    h = Handler(base.sym("proven"), 0xFFFE, 0x0314, {"raster"}, Values([0x37]))
    tr.phases[0].handlers[h.key] = h
    r = with_traces(base, {"t": tr})
    assert r.gate == "PASS" and r.of("handler_root") == [] and r.of("irq_handler") == []
    assert r.get(f"vector_candidate:$0314>${base.sym('proven'):04X}") is not None
    # an observed one is a root
    tr.recorder = "vice"
    obs = with_traces(base, {"t": tr})
    (root,) = obs.of("handler_root")
    assert root.authority == "observed" and root.data["sources"] == ["raster"]


def test_the_handler_root_carries_the_source_and_the_port_seen() -> None:
    base = run("irq_install")
    r = with_traces(base, {"t": machine_trace(base, 6, rom=standin_kernal())})
    assert r.gate == "PASS"
    (h,) = r.of("handler_root")
    assert h.data["addr"] == f"${base.sym('irq'):04X}" and h.data["cell"] == "$0314"
    assert h.data["port"] == [0x37] and h.data["sources"] == ["cia1"]
    assert h.data["seen"] == {"runs": ["t"], "evidence": "simulated"}
    assert h.authority == "derived"  # (the store proves it; the simulated run adds no proof)
    (e,) = r.of("irq_entry")
    assert e.data["seen"]["$0001"] == "$37" and e.data["seen"]["authority"] == "derived"
    assert e.data["state"] == base.of("irq_entry")[0].data["state"]
    assert r.unknowns("contradiction") == []


def test_a_port_the_entry_state_excludes_is_a_contradiction() -> None:
    base = run("irq_install")
    irq = base.sym("irq")
    tr = hand_trace(base, "vice", ["irq"])
    h = Handler(irq, 0xFFFE, 0x0314, {"raster"}, Values([0x36]))
    tr.phases[0].handlers[h.key] = h
    r = with_traces(base, {"t": tr})
    assert r.gate == "PASS"
    (root,) = r.of("handler_root")
    assert root.authority == "observed" and root.data["port"] == [0x36]
    (u,) = r.unknowns("contradiction")
    assert u.type == "unknown.irq_model" and u.authority == "observed"
    assert u.data["detail"]["derived"] == "$37" and u.data["detail"]["observed"] == "$36"
    assert r.of("irq_entry")[0].data["state"] == base.of("irq_entry")[0].data["state"]


def test_an_observed_patch_backs_patched_ins() -> None:
    base = run("patched_jsr")
    r = with_traces(base, {"t": machine_trace(base, 2, rom=standin_kernal())})
    assert r.gate == "PASS"
    lo = r.get(f"patched_ins:${base.sym('call'):04X}:1")
    assert lo is not None and lo.authority == "derived"
    assert lo.data["seen"]["values"] == [base.sym("worker") & 0xFF]
    assert lo.data["seen"]["evidence"] == "simulated" and "trace_patch:$0819" in lo.supports
    # a patch no store was found for is a `patch_seen` of the trace's authority and no
    # `patched_ins`: a run does not say the byte ever executed with its new value
    hid = run("trace_hidden")
    tr = hand_trace(hid, "vice", HIDDEN)
    tr.phases[0].patches[addr(hid, "odd+3")] = Patch(Values([0x21]), {addr(hid, "start")})
    assert not hid.of("patched_ins")
    r2 = with_traces(hid, {"t": tr})
    assert r2.gate == "PASS" and not r2.of("patched_ins")
    (p,) = r2.of("patch_seen")
    assert p.authority == "observed" and p.data["cell"] == f"${addr(hid, 'odd+3'):04X}"
    assert p.data["sites"] == [f"${hid.sym('start'):04X}"] and p.data["role"] == "operand_lo"
    assert p.data["values"] == [0x21] and p.data["evidence"] == "observed"
    # the instruction is not what the image holds for the whole run: the run does not fix its
    # decode, and the static decode stands
    assert [i.authority for i in r2.of("ins") if i.data["addr"] == p.data["ins"]] == ["derived"]


def test_what_only_a_simulated_run_saw_keeps_its_standing_beside_an_observed_run() -> None:
    """An observed run pressed up; a simulated run of the same input pressed all four. The
    dispatch record is observed (a VICE run took it), but only `up` is an observed target: the
    others are listed apart and keep the standing the static analysis gave them (`derived`
    here), never `observed`. The same holds for the values seen at an instruction
    (`ins_simulated`)."""
    base = run("trace_dispatch")
    sim = machine_trace(base, 10, [{"frame": 1 + 2 * i, "joy2": [m]} for i, m in enumerate(MOVES)])
    obs = machine_trace(base, 4, [{"frame": 1, "joy2": ["up"]}])
    obs.recorder = "vice"
    r = with_traces(base, {"obs": obs, "sim": sim})
    assert r.gate == "PASS"
    site = f"${base.sym('go') + 8:04X}"
    (t,) = [x for x in r.of("trace_transfer") if x.data["site"] == site]
    assert t.authority == "observed" and t.data["runs"] == ["obs", "sim"]
    assert t.data["targets"] == [f"${base.sym('up'):04X}"]
    assert t.data["targets_simulated"] == [f"${base.sym(m):04X}" for m in MOVES[1:]]
    at_site = {v.data["target"]: v for v in r.of("vector_value") if v.data.get("site") == site}
    for m in MOVES:
        v = at_site[f"${base.sym(m):04X}"]
        (e,) = [x for x in r.of("entry") if x.data["addr"] == f"${base.sym(m):04X}"]
        assert (v.authority == "observed") == (m == "up"), m
        assert (e.authority == "observed") == (m == "up"), m
        assert (v.data["seen"]["evidence"] == "observed") == (m == "up"), m
    # at `go`, X is the direction pressed: 0 to 3 in the simulated run, only 0 in the observed
    find = f"${base.sym('go'):04X}"
    (tv,) = [x for x in r.of("trace_value") if find in x.data["ins"]]
    assert tv.authority == "observed" and tv.data["ins"][find]["x"] == [0]
    assert tv.data["ins_simulated"][find]["x"] == [0, 1, 2, 3]
    st = r.get(f"state:{find}")
    assert st is not None and st.data.get("seen", {}).get("authority") != "inferred"


def test_a_ring_of_handlers_is_proven_from_its_one_proving_writer() -> None:
    # the simulated run shows both handlers' code first, as a guess; the mainline's store proves
    # `top`, whose store then proves `bottom`: nothing alternates and nothing is parked
    base = run("irq_ring_two")
    r = with_traces(base, {"t": machine_trace(base, 10, [])})
    assert r.gate == "PASS" and r.res.converged and not r.res.parked
    top, bottom = (f"${base.sym(n):04X}" for n in ("top", "bottom"))
    now = {v.id: v.authority for v in r.of("vector_value")}
    assert now == {f"vector_value:$FFFE>{t}": "derived" for t in (top, bottom)}
    assert {h.data["addr"]: h.authority for h in r.of("handler_root")} == {
        top: "derived",
        bottom: "derived",
    }

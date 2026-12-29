"""The `irq_model` pass and its feedback into the oracle, on purpose-built programs: one test
per scenario of the interrupt-model spec and of the machine-state additions."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from conftest import needs_kickass
from programs import Ran, run
from rc64 import pipeline
from rc64.analyze.util import hx, parse_hex
from rc64.load import roms
from rc64.store.workspace import Workspace

pytestmark = needs_kickass

VIC = ["vic.lightpen", "vic.raster", "vic.sprite_bg", "vic.sprite_sprite"]
CIA1 = ["cia1.alarm", "cia1.flag", "cia1.serial", "cia1.timer_a", "cia1.timer_b"]


def ok(name: str) -> Ran:
    r = run(name)
    assert r.gate == "PASS", f"{name}: the rebuilt program is not byte-identical"
    assert r.res.converged, f"{name}: did not converge ({r.res.still_changing})"
    return r


def handler(r: Ran, label: str) -> dict[str, Any]:
    h = r.get(f"irq_handler:{hx(r.sym(label))}")
    assert h is not None, [x.id for x in r.of("irq_handler")]
    return h.data


def sources(r: Ran) -> dict[str, dict[str, Any]]:
    (s,) = r.of("irq_sources")
    return s.data["sources"]  # type: ignore[no-any-return]


def cells(r: Ran, kind: str = "irq") -> dict[str, dict[str, Any]]:
    c = r.get(f"irq_cells:{kind}")
    assert c is not None
    return c.data["cells"]  # type: ignore[no-any-return]


def state(r: Ran, addr: int) -> dict[str, str]:
    st = r.get(f"state:{hx(addr)}")
    assert st is not None
    return st.data["state"]  # type: ignore[no-any-return]


def test_registry() -> None:
    from rc64.analyze.passes import stages

    names = [p.name for p in stages()["analysis"]]
    assert names.index("irq_model") == names.index("vector_tracking") + 1
    mine = {"irq_handler", "irq_chain", "irq_cells", "irq_entry", "irq_race", "irq_sources"}
    for p in (q for st in stages().values() for q in st):
        assert p.name == "irq_model" or not (set(p.produces) & mine), p.name
        assert not (p.name == "irq_model" and p.stub)


def test_no_handler_writes_only_the_sources() -> None:
    r = ok("irq_setup")
    assert not any(r.of(t) for t in ("irq_handler", "irq_chain", "irq_cells", "irq_entry"))
    s = sources(r)
    assert s["cia1.timer_a"]["seed"] is True and s["vic.raster"]["seed"] is False
    assert s["vic.raster"]["enables"] == [hx(r.sym("setup") + 8)]


def test_kernal_exit() -> None:
    r = ok("irq_install")
    h = handler(r, "irq")
    assert h["kind"] == "irq" and h["vectors"] == ["$0314"]
    (ex,) = h["exits"]
    assert (ex["kind"], ex["target"]) == ("jump", "$EA31")
    assert h["preserves"] == {"A": True, "X": True, "Y": True, "by": "the KERNAL stub"}
    assert h["routines"] == [hx(r.sym("irq"))]


def test_register_not_preserved() -> None:
    h = handler(ok("irq_not_preserved"), "irq")
    assert h["vectors"] == ["$FFFE"] and h["exits"][0]["kind"] == "rti"
    assert h["preserves"]["A"] is False and h["preserves"]["X"] is True


def test_a_register_the_handler_changes_is_unknown_where_it_can_be_taken() -> None:
    r = ok("irq_not_preserved")
    before = r.get(f"state:{hx(r.sym('loop') - 1)}")  # the CLI: interrupts still masked
    loop = r.get(f"state:{hx(r.sym('loop'))}")
    assert before is not None and loop is not None
    assert before.data["state"]["A"] == "$08"
    assert "A" not in loop.data["state"]  # the handler leaves $01 there, and anything later


def test_a_handler_that_pushes_and_pulls_all_three_keeps_them() -> None:
    r = ok("irq_framed_dispatch")
    h = handler(r, "irq")
    assert {ex["kind"] for ex in h["exits"]} == {"rti"} and len(h["exits"]) == 2
    assert h["preserves"] == {"A": True, "X": True, "Y": True, "by": "the handler"}
    loop = r.get(f"state:{hx(r.sym('loop'))}")
    assert loop is not None and loop.data["state"]["A"] == "$08"


def test_line_above_255() -> None:
    r = ok("irq_line_high")
    h = handler(r, "irq")
    assert h["lines"] == [272] and not h["line_unknown"]
    # a handler that never changes the vector: a chain of one, at its own line
    (c,) = r.data("irq_chain")
    assert c["members"] == [hx(r.sym("irq"))] and not c["cycle"]
    assert c["schedule"] == [{"handler": hx(r.sym("irq")), "lines": [272]}]


def test_source_decoding_by_write_mode() -> None:
    r = ok("irq_sources")
    s, start = sources(r), r.sym("start")
    # $7F to a CIA interrupt register clears every mask: disabled there, not enabled
    for n in CIA1:
        assert s[n]["disables"] == [hx(start + 3)] and not s[n]["enables"]
        assert s[n.replace("cia1", "cia2")]["disables"] == [hx(start + 6)]
    assert s["vic.raster"]["enables"] == [hx(start + 11)]
    assert s["vic.sprite_bg"]["disables"] == [hx(start + 11)]
    h = handler(r, "irq")
    # ASL $D019 acknowledges and enables nothing; LDA $DC0D acknowledges CIA 1
    assert h["acks"] == sorted(CIA1 + VIC) and not h["enables"] and not h["disables"]
    assert s["vic.raster"]["acks"] == [hx(r.sym("irq"))]
    assert s["cia1.timer_a"]["acks"] == [hx(r.sym("irq") + 3)]


def test_two_handler_chain() -> None:
    r = ok("irq_chain_two")
    top, bottom = hx(r.sym("top")), hx(r.sym("bottom"))
    assert handler(r, "top")["installs_next"] == [bottom]
    assert handler(r, "bottom")["installs_next"] == [top]
    (c,) = r.data("irq_chain")
    assert c["members"] == [top, bottom] and c["cycle"] and c["order"] == "line"
    assert c["starts"] == [hx(r.sym("start") + 13)]
    assert c["schedule"] == [
        {"handler": top, "lines": [50]},
        {"handler": bottom, "lines": [250]},
    ]
    # the second handler is taken wherever the first can be: it has entry points too
    e = r.get(f"irq_entry:{bottom}")
    assert e is not None and e.data["count"] > 0


def test_constant_flag_and_the_wait_loop() -> None:
    r = ok("irq_flag")
    flag = hx(r.sym("frame_done"))
    assert cells(r)[flag]["values"] == ["$01"]
    assert state(r, r.sym("wait") + 3)["A"] == "{$00,$01}"  # after LDA frame_done
    assert not r.of("infeasible")
    assert r.obj(r.sym("wait") + 5).data["class"] == "code"  # the INC after the loop
    c = r.get(f"cell_class:{flag}")
    assert c is not None and c.data["class"] == "shared"
    assert not r.of("irq_race")  # a one-byte flag is no race


def test_counter_is_unknown() -> None:
    r = ok("irq_shared_counter")
    assert cells(r)[hx(r.sym("ticks"))]["values"] is None
    assert "A" not in state(r, r.sym("wait") + 3)


def test_saved_and_restored_scratch_is_not_an_irq_cell() -> None:
    r = ok("irq_scratch_restore")
    c = cells(r)
    assert "$00FB" not in c and c[hx(r.sym("ticks"))]["values"] is None
    assert state(r, r.sym("loop") + 2)["A"] == "$12"  # mainline's $FB is its own


def test_pointer_pair_race() -> None:
    r = ok("irq_race_ptr")
    (race,) = r.data("irq_race")
    loop = r.sym("loop")
    assert race["cell"] == "$00FB" and race["mainline"] == [[hx(loop + 2), hx(loop + 6)]]
    assert race["interrupt"] == [hx(r.sym("irq") + 2)]


def test_nmi_cell_is_volatile_under_sei() -> None:
    r = ok("nmi_counter")
    assert handler(r, "nmi")["kind"] == "nmi"
    assert hx(r.sym("count")) in cells(r, "nmi")
    st = state(r, r.sym("loop") + 4)  # after LDA count, between SEI and CLI
    assert st["I"] == "1" and "A" not in st


def test_a_state_names_the_handlers_that_may_write_a_cell() -> None:
    # an IRQ cell: named where the interrupt can be taken, not while I is known set
    r = ok("callee_clears_irq_mask")
    marker, irq = hx(r.sym("marker")), hx(r.sym("irq"))
    kept = r.get(f"state:{hx(r.sym('kept'))}")
    assert kept is not None and kept.data["state"][marker] == "$05"
    assert kept.data["state"]["I"] == "1" and "irq_writers" not in kept.data
    loop = r.get(f"state:{hx(r.sym('loop'))}")
    assert loop is not None and loop.data["state"][marker] == "$05"  # (the main line's value)
    assert loop.data["irq_writers"] == {irq: [marker]}
    # an NMI cell: named whatever I is
    r = ok("nmi_counter")
    count, nmi = hx(r.sym("count")), hx(r.sym("nmi"))
    masked = r.get(f"state:{hx(r.sym('loop') + 1)}")
    assert masked is not None and masked.data["state"]["I"] == "1"
    assert masked.data["state"][count] == "$00" and masked.data["irq_writers"] == {nmi: [count]}


def test_handler_entry_under_banked_out_roms() -> None:
    r = ok("irq_banked_entry")
    e = r.get(f"irq_entry:{hx(r.sym('irq'))}")
    assert e is not None and e.data["state"]["$0001"] == "$35"
    assert state(r, r.sym("irq"))["$0001"] == "$35"  # not the seed's $37
    # the vector is written between SEI and CLI: no instruction there is an entry point
    start, loop = r.sym("start"), r.sym("loop")
    for s, _e in e.data["points"]:
        assert not (start <= int(s[1:], 16) < loop)


def test_mutual_dependency_settles() -> None:
    r = ok("irq_feedback_loop")
    assert not [u for u in r.unknowns() if "flip" in u.data["kind"] or "park" in u.data["kind"]]
    c = cells(r)
    assert c[hx(r.sym("echo"))]["values"] == ["$00", "$01", "$02", "$03"]


def _records(res: Any, types: tuple[str, ...]) -> dict[str, tuple[Any, ...]]:
    return {
        r.id: (r.type, r.authority, r.data, r.supports)
        for r in res.view.all()
        if r.type in types or r.type.startswith("irq_")
    }


def test_cold_and_warm_agree(tmp_path: Path) -> None:
    r = ok("irq_chain_two")
    shutil.copytree(r.ws.root, tmp_path / "ws")
    ws = Workspace(tmp_path / "ws")
    saved = roms.search_dirs
    roms.search_dirs = list
    try:
        cold = pipeline.analyze(ws, use_cache=True)
        warm = pipeline.analyze(ws, use_cache=True)
    finally:
        roms.search_dirs = saved
    assert cold.log[0] == "cold run: no cache" and warm.log[0].startswith("warm start")
    types = ("state", "entry_state")
    assert _records(warm, types) == _records(cold, types) == _records(r.res, types)


def test_no_arm_is_called_infeasible_before_the_model_has_seen_the_handler() -> None:
    r = ok("irq_arm_before_model")
    # (before: the fall-through at `irq`'s branch was called infeasible in round 2, on the seed,
    # the walk dropped `seen`, the arm was withdrawn in round 3 and `seen` came back in round 4)
    flips = [j for j in r.res.journal if j["type"] == "infeasible"]
    assert not flips, flips
    assert not r.of("infeasible")
    assert r.sym("seen") in {parse_hex(i.data["addr"]) for i in r.of("ins")}
    assert r.res.rounds <= 5  # (6 before; 4 until the port rule, whose port settles a round later)


def test_a_handlers_store_through_a_pointer_is_interrupt_written() -> None:
    r = ok("irq_pointer_store")
    flag = hx(r.sym("flag"))
    assert flag in cells(r)  # (not listed before: `(zp),y` was not counted)
    assert not r.of("infeasible")  # (before: the fall-through at `irq`'s `BEQ`)
    assert r.sym("seen") in {parse_hex(i.data["addr"]) for i in r.of("ins")}


def test_a_handler_store_no_run_lists_writes_every_cell_it_reaches() -> None:
    r = ok("irq_unknown_store")
    # `flag` is set only through the handler's pointer from a timer: unknown in the main line
    # and at the handler's next entry (before: `infeasible:$0820:fallthrough`)
    assert not r.of("infeasible"), [x.id for x in r.of("infeasible")]
    assert "$00" not in state(r, r.sym("loop")).get(hx(r.sym("flag")), "?")
    (c,) = [x for x in r.of("irq_cells") if x.data.get("unlisted")]
    assert c.data["unlisted"][0]["roots"] == [hx(r.sym("irq"))]


def test_a_handlers_run_of_a_shared_callee_is_no_place_it_is_taken() -> None:
    r = ok("irq_shared_callee_entry")
    copy = hx(r.sym("copy"))
    # `show` and its callee `put` run once more without the handler's call (I set): that run
    # is where the handler can be taken, so the unknown of the first round does not keep
    # itself (before: unknown for good)
    e = r.get(f"irq_entry:{hx(r.sym('irq'))}")
    assert e is not None
    assert e.data["state"].get(copy) == "{$00,$05}"
    assert state(r, r.sym("put")).get(copy) == "{$00,$05}"

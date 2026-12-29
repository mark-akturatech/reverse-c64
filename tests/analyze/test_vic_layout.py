"""The `vic_layout` pass on purpose-built programs: one test per scenario of the vic-layout spec."""

from __future__ import annotations

from typing import Any

from programs import Ran, run, run_cart, run_snapshot
from rc64.analyze.util import hx


def ok(name: str) -> Ran:
    r = run(name)
    assert r.gate == "PASS", f"{name}: the rebuilt program is not byte-identical"
    assert r.res.converged, f"{name}: did not converge ({r.res.still_changing})"
    return r


def layouts(r: Ran) -> list[dict[str, Any]]:
    return r.data("vic_layout_fact")


def bases(r: Ran) -> set[tuple[Any, ...]]:
    return {(d["bank"], d["screen"], d["charset"]) for d in layouts(r)}


def sinks(r: Ran) -> set[tuple[str, str]]:
    return {
        (s.data["kind"], s.data["start"])
        for s in r.of("sink")
        if any(str(e).startswith("vic:") for e in s.data["evidence"])
    }


def test_registry_order() -> None:
    from rc64.analyze.passes import stages

    names = [p.name for p in stages()["analysis"]]
    assert not next(p for p in stages()["analysis"] if p.name == "vic_layout").stub
    for later in ("memory_roles", "sinks", "detectors"):
        assert names.index("vic_layout") < names.index(later)
    assert names.index("smc") < names.index("vic_layout")
    mine = {"vic_bank", "vic_layout_fact", "vic_exclusion", "vic_sprite"}
    for p in (q for st in stages().values() for q in st):
        if p.name != "vic_layout":
            assert not (set(p.produces) & mine), p.name


def test_two_routines_two_layouts() -> None:
    r = ok("vic_two_layouts")
    # the charset of the seed layout is the character ROM: no RAM charset
    assert bases(r) == {("$4000", "$4400", "$6000"), ("$0000", "$0400", "$1000")}
    by = {d["bank"]: d for d in layouts(r)}
    assert by["$0000"]["seed"] and by["$0000"]["charset_rom"]
    assert by["$4000"]["sites"] == [hx(r.sym("high") + 7)] and not by["$4000"]["seed"]
    assert {b.data["bank"] for b in r.of("vic_bank")} == {"$0000", "$4000"}


def test_data_direction() -> None:
    r = ok("vic_ddr")
    assert {b.data["bank"] for b in r.of("vic_bank")} == {"$0000"}
    assert all(d["bank"] == "$0000" for d in layouts(r))


def test_register_table_copy() -> None:
    r = ok("vic_reg_copy")
    (lay,) = [d for d in layouts(r) if d["copies"]]
    assert (lay["screen"], lay["charset"]) == ("$0400", "$3000")
    (c,) = r.of("copy")
    assert lay["copies"] == [c.id]
    rec = next(x for x in r.of("vic_layout_fact") if x.data["copies"])
    assert c.id in rec.supports


def test_unknown_d018() -> None:
    r = ok("vic_unknown_d018")
    unknown = [d for d in layouts(r) if d["unknown"]]
    assert unknown and all(d["screen"] is None and d["charset"] is None for d in unknown)
    assert all(d["bank"] == "$0000" for d in unknown)
    # no sink comes from the unknown layout: only the seed's screen
    assert sinks(r) == set()
    (b,) = r.of("vic_bank")
    assert b.data["bank"] == "$0000" and b.data["support"]
    (u,) = r.unknowns("register_value")
    assert u.data["where"] == f"{hx(r.sym('start') + 6)}:$D018"
    assert u.type == "unknown.vic_layout"


def test_raster_split_names_its_handlers() -> None:
    r = ok("vic_raster_split")
    by = {d["charset"]: d for d in layouts(r)}
    top, bottom = hx(r.sym("top")), hx(r.sym("bottom"))
    assert by["$2000"]["contexts"] == [f"handler:{top}"]
    assert f"handler:{bottom}" in by["$1000"]["contexts"]
    assert f"handler:{top}" not in by["$1000"]["contexts"]


def test_sprite_slot_under_one_screen() -> None:
    r = ok("vic_sprite_two_screens")
    assert {d["screen"] for d in layouts(r)} == {"$0400", "$4400"}
    (s,) = r.data("vic_sprite")
    assert (s["slot"], s["screen"], s["shapes"]) == (0, "$0400", ["$2000"])
    assert s["multicolour"] is True and s["enabled"] is True
    assert s["site"] == hx(r.sym("point") + 2)


def test_untouched_machine_has_bank_0_and_the_rom_zone() -> None:
    r = ok("irq_install")
    (b,) = r.of("vic_bank")
    assert b.data["bank"] == "$0000"
    (z,) = r.data("vic_exclusion")
    assert (z["start"], z["end"]) == ("$1000", "$2000")
    (lay,) = r.of("vic_layout_fact")
    assert lay.authority == "derived" and lay.data["seed"]
    assert not any(k == "charset" for k, _s in sinks(r))


def test_snapshot_seed_layout_is_observed() -> None:
    r = run_snapshot("snap_banks_basic", fill=0xEA)
    (lay,) = r.of("vic_layout_fact")
    assert lay.authority == "observed" and lay.data["seed"] and not lay.data["sites"]


def test_ultimax_has_no_rom_zone_and_maps_3000_to_romh() -> None:
    r = run_cart("cart_ultimax", exrom=1, game=0)
    assert r.gate == "PASS"
    zones = r.data("vic_exclusion")
    assert zones and all(z["reason"].startswith("the cartridge") for z in zones)
    assert all(z["maps_to"] == "$F000" for z in zones)
    from rc64.analyze.data.vic import VicConfig

    assert VicConfig.cpu_ranges(0x3000, 0x1000) == [(0xF000, 0x10000)]


def test_same_screen_from_every_consumer() -> None:
    r = ok("vic_bank_ddr")
    roles = {(x.data["start"], x.data["role"]) for x in r.of("role") if x.data["role"] == "screen"}
    assert roles == {("$4400", "screen")}
    assert any(d["screen"] == "$4400" for d in layouts(r))


def test_bank_rule_beats_a_sprite_guess_outside_the_bank() -> None:
    r = ok("vic_bank_prune")
    far, frames = r.sym("far"), r.sym("frames")
    assert {b.data["bank"] for b in r.of("vic_bank")} == {"$0000"}
    beaten = [
        c.data
        for c in r.of("contradiction")
        if c.data.get("why") == "not in a selected VIC bank" or "selected VIC bank" in str(c.data)
    ]
    assert any(hx(far) in str(d) for d in beaten), r.data("contradiction")
    assert r.obj(far).data.get("kind") != "sprites"
    # the copy's source keeps its kind from the copy, wherever it lies
    assert r.obj(frames).data["kind"] == "sprites"
    # and walked code is never pruned into data
    assert r.obj(r.sym("start")).data["class"] == "code"


def test_a_bank_set_first_is_the_only_bank_later_stores_show() -> None:
    r = ok("vic_bank_once")
    by = {(d["bank"], d["charset"]): d for d in layouts(r)}
    # $D018 = $1C and the handler's $1E are stored after the bank moved to $4000: no bank-0
    # layout holds them (the bank the machine started with is gone by then)
    assert ("$4000", "$7000") in by and ("$4000", "$7800") in by
    assert not [k for k in by if k[0] == "$0000" and k[1] in ("$3000", "$3800")]
    assert by["$0000", "$1000"]["seed"]
    assert "handler:" + hx(r.sym("irq")) in by["$4000", "$7800"]["contexts"]


def test_a_store_called_before_and_after_the_bank_change_shows_in_both() -> None:
    r = ok("vic_bank_late")
    by = {(d["bank"], d["charset"]): d for d in layouts(r)}
    show = hx(r.sym("show") + 2)
    assert show in by["$0000", "$3000"]["sites"] and show in by["$4000", "$7000"]["sites"]
    # the store after the change is in the new bank only
    assert ("$4000", "$7800") in by and ("$0000", "$3800") not in by


def test_a_live_handler_before_setup_gives_only_a_weak_layout() -> None:
    r = run_snapshot("snap_bank_nmi", fill=0)
    assert r.gate == "PASS" and r.res.converged
    by = {(d["bank"], d["charset"]): f for f in r.of("vic_layout_fact") for d in [f.data]}
    # the handler's store after the program set the bank: a fact
    assert by["$4000", "$7800"].authority == "derived" and "weak" not in by["$4000", "$7800"].data
    # the same store in the bank the snapshot started with: only if the NMI comes first
    weak = by["$0000", "$3800"]
    assert weak.authority == "inferred" and "interrupt" in weak.data["weak"]
    (root,) = r.of("handler_root")
    assert root.data["addr"] == hx(r.sym("nmi")) and root.authority == "observed"
    # so the bytes at $3800 are a guessed charset (they lose to nothing here, but name no kind
    # for other claims), and no store is given a charset role there
    sink = r.get("sink:charset:$3800:$4000")
    assert sink is not None and sink.authority == "inferred"
    assert r.obj(r.sym("glyphs")).authority == "inferred"
    firm = r.get("sink:charset:$7800:$8000")
    assert firm is not None and firm.authority == "derived"


def test_read_modify_write_keeps_the_other_bits() -> None:
    """`LDA $D011 / AND #$7F / STA $D011` leaves the mode bits as the machine had them."""
    r = run("vic_rmw_d011")
    assert r.gate == "PASS"
    lays = {v.id: v for v in r.of("vic_layout_fact")}
    assert set(lays) == {"vic_layout:$0000:vm1:cb2:000", "vic_layout:$0000:vm1:cb4:000"}
    mine = lays["vic_layout:$0000:vm1:cb4:000"]
    assert mine.data["bitmap_mode"] is False and mine.data["unknown"] == []
    assert mine.data["charset"] == "$2000" and mine.authority == "derived"
    assert [s.data["kind"] for s in r.of("sink")] == ["charset"]


def _seen_d018(rec: str) -> tuple[Ran, Ran]:
    """`vic_seen_d018` with a run (`rec`: machine or vice) that saw A = $18 at its store."""
    from tracehelp import hand_trace, with_traces

    base = ok("vic_seen_d018")
    tr = hand_trace(base, rec, ["start", "start+3", "start+6"], {"start+6": {"a": [0x18]}})
    return base, with_traces(base, {"t": tr})


def test_a_machine_run_gives_an_unknown_store_its_value() -> None:
    base, r = _seen_d018("machine")
    assert r.gate == "PASS"
    (lay,) = [x for x in r.of("vic_layout_fact") if x.data["charset"] == "$2000"]
    assert lay.authority == "inferred" and lay.data["sites"] == [hx(r.sym("start") + 6)]
    assert ("charset", "$2000") in sinks(r)
    (sk,) = [s for s in r.of("sink") if s.data["kind"] == "charset" and s.data["start"] == "$2000"]
    assert sk.authority == "inferred"  # (a guess: it rests on a run's value)
    # the static facts stay: the unknown layout and the open question, which lists the value
    assert [d for d in layouts(r) if d["unknown"]] == [d for d in layouts(base) if d["unknown"]]
    (u,) = r.unknowns("register_value")
    assert u.data["detail"] == {"seen": "$18", "authority": "inferred"}


def test_a_vice_run_gives_an_observed_layout() -> None:
    _base, r = _seen_d018("vice")
    (lay,) = [x for x in r.of("vic_layout_fact") if x.data["charset"] == "$2000"]
    assert lay.authority == "observed"


def test_a_run_that_did_not_reach_the_store_gives_nothing() -> None:
    from tracehelp import hand_trace, with_traces

    base = ok("vic_seen_d018")
    assert not [u for u in base.unknowns("register_value") if "detail" in u.data]
    r = with_traces(base, {"t": hand_trace(base, "machine", ["start", "start+3"])})
    assert bases(r) == bases(base) and sinks(r) == set()

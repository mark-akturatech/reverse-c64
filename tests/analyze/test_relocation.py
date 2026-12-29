"""Data a program moves or copies through pointers: the paged copy form, sinks carried back to
a moved block, stores through a pointer the caller sets, and the frame sets of an offset table
(found while building static-splitters on Archon)."""

from __future__ import annotations

from conftest import needs_kickass
from programs import Ran, run, run_snapshot
from rc64.analyze.data import frame_grids
from rc64.analyze.split.common import row
from rc64.analyze.util import hx

pytestmark = needs_kickass


def ok(name: str) -> Ran:
    r = run(name)
    assert r.gate == "PASS", f"{name}: the rebuilt program is not byte-identical"
    assert r.res.converged, f"{name}: did not converge ({r.res.still_changing})"
    return r


def test_a_paged_pointer_copy_is_one_exact_copy() -> None:
    r = ok("paged_copy")
    image = r.sym("image")
    c = r.get(f"copy:{hx(image)}>$C000")
    assert c is not None and c.authority == "derived"
    # two pages and the $30 bytes of the last loop
    assert (c.data["len"], c.data["form"], c.data["src_end"]) == (0x230, "paged", hx(image + 0x230))
    assert len(c.data["sites"]) == 4


def test_moved_bytes_are_what_the_copy_is_used_as() -> None:
    r = ok("paged_copy")
    image = r.sym("image")
    # the program shows 256 bytes of the copy at $C000: those bytes of the image are screen data
    s = r.get(f"sink:screen_data:{hx(image)}:{hx(image + 0x100)}")
    assert s is not None and s.data["evidence"] == ["relocated"]
    assert f"copy:{hx(image)}>$C000" in s.supports and "copy:$C000>$0400" in s.supports
    o = r.obj(image + 0x40)
    assert (o.data["start"], o.data["end"], o.data["kind"]) == (
        hx(image),
        hx(image + 0x230),
        "screen_data",
    )
    assert r.obj(r.sym("after")).data.get("kind") != "screen_data"


def test_a_pointer_the_caller_sets_and_moves_on_is_followed() -> None:
    r = ok("sprite_area")
    (ps,) = r.of("pointer_store")
    assert (ps.data["starts"], ps.data["len"], ps.data["advance"]) == (["$3000"], 63, [64])
    assert ps.authority == "inferred"  # nothing says how many times it is moved on
    (role,) = [x for x in r.of("role") if x.data["role"] == "sprite_shape"]
    assert (role.data["start"], role.data["end"], role.authority) == ("$3000", "$303F", "inferred")
    # so the frames the routine copies there are sprites, as a guess, inside proven bounds
    f0 = r.sym("f0")
    sink = r.get(f"sink:sprites:{hx(f0)}:{hx(f0 + 189)}")
    assert sink is not None and sink.authority == "inferred" and sink.data["evidence"] == ["flow"]
    o = r.obj(f0 + 70)
    assert (o.data["start"], o.data["end"], o.data["kind"]) == (hx(f0), hx(f0 + 189), "sprites")
    assert o.authority == "derived" and o.data["kind_guess"] == sink.id
    sp = r.get(f"split.sprites:{hx(f0)}")
    assert sp is not None and sp.data["rows"] == [row(63, 3, "sprite", mode="unknown")]


def test_shapes_off_the_grid_are_a_guessed_run() -> None:
    r = ok("sprites_offgrid")
    shapes = r.sym("shapes")
    c = r.get(f"cand:sprites:{hx(shapes)}")
    assert (
        c is not None and c.data["end"] == hx(shapes + 256) and c.data["params"] == {"stored": True}
    )
    o = r.obj(shapes + 100)
    assert (o.data["start"], o.data["end"], o.data["kind"]) == (
        hx(shapes),
        hx(shapes + 256),
        "sprites",
    )
    assert o.authority == "inferred"
    # frames count from the set's own start, whatever grid guesses overlap it
    sp = r.get(f"split.sprites:{hx(shapes)}")
    row0 = sp.data["rows"][0] if sp is not None else {}
    assert (row0.get("bytes"), row0.get("repeat")) == (64, 4)


def test_bases_closer_than_their_frames_are_a_set_of_their_own() -> None:
    # thirteen bases 32 or 64 apart, then sets of 15 frames of 54 bytes every 810
    weapons = [0x095D + 32 * i for i in (0, 1, 2, 3, 4, 5, 7, 8, 9, 10, 12, 13, 15)]
    icons = [0x0BAE + 810 * i for i in range(4)]
    assert frame_grids.close_bases(weapons + icons, 810, 54) == [(weapons, 32)]
    # bases on the frame grid of their neighbours are frames of that set, not a new one
    assert frame_grids.close_bases([0x0BAE, 0x0BAE + 540, 0x0BAE + 810], 810, 54) == []
    assert frame_grids.grid([0, 54, 108, 162, 8, 16], [8, 54]) == 54
    assert frame_grids.grid([0, 54, 108], [54]) is None


def test_a_sweeping_store_spares_the_cpu_port() -> None:
    r = ok("port_sweep")
    p = r.get(f"state_port:{hx(r.sym('after'))}")
    assert p is not None and p.data["port"] == "$F6"


def test_a_loop_the_program_leaves_is_not_where_it_settles() -> None:
    r = run_snapshot("snap_bank_delay", fill=0)
    assert r.gate == "PASS" and r.res.converged
    by = {(d["bank"], d["charset"]): f for f in r.of("vic_layout_fact") for d in [f.data]}
    assert by["$4000", "$7800"].authority == "derived"
    # the delay loop runs in the starting bank, but the program is not there for good
    assert by["$0000", "$3800"].authority == "inferred"
    sink = r.get("sink:charset:$3800:$4000")
    assert sink is not None and sink.authority == "inferred"


def test_marked_shapes_are_one_set_and_padding_stops_at_them() -> None:
    r = run("sprites_marker")
    assert r.gate == "PASS"
    s = r.sym("shapes")
    (c,) = [x for x in r.of("cand") if x.data["kind"] == "sprites"]
    assert (c.data["start"], c.data["end"]) == (hx(s), hx(s + 128))
    pads = [x for x in r.of("cand") if x.data["kind"] == "padding" and x.data["end"] == hx(s)]
    assert len(pads) == 1
    o = r.get(f"d:{hx(s)}")
    assert o is not None and o.data["kind"] == "sprites" and o.data["end"] == hx(s + 128)

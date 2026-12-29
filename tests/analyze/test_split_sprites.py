"""`split_sprites` on purpose-built programs (static-splitters group 3)."""

from __future__ import annotations

from conftest import needs_kickass
from programs import Ran, run
from rc64.analyze.split.common import row

pytestmark = needs_kickass


def ok(name: str) -> Ran:
    r = run(name)
    assert r.gate == "PASS", f"{name}: the rebuilt program is not byte-identical"
    assert r.res.converged, f"{name}: did not converge ({r.res.still_changing})"
    return r


def test_vic_fetched_shapes_are_one_multicolour_set() -> None:
    r = ok("sprites_vic")
    shapes = r.sym("shapes")
    (sp,) = r.of("split.sprites")
    assert (sp.data["start"], sp.data["end"], sp.data["kind"]) == ("$2000", "$2200", "sprites")
    assert sp.data["rows"] == [row(64, 8, "sprite", mode="multicolour")]
    assert sp.authority == "derived" and sp.data["stride_basis"] == "vic"
    assert any(s.startswith("sink:sprites:") for s in sp.supports)
    assert r.of("piece.sprites") == []
    o = r.obj(shapes + 300)
    assert (o.data["start"], o.data["end"], o.data["kind"]) == ("$2000", "$2200", "sprites")
    pre = r.get("preview:d:$2000")
    assert pre is not None and pre.authority == "derived"
    d = pre.data
    assert (d["generator"], d["stride"], d["count"], d["mode"]) == ("sprites", 64, 8, "multicolour")
    assert (d["width"], d["height"]) == (24, 21)
    assert d["colours"]["multicolour0"] == {"value": 5, "assumed": False}
    assert d["colours"]["multicolour1"] == {"value": 2, "assumed": False}
    assert d["colours"]["background"]["assumed"] is True


def test_stride_54_sets_with_table_groups_and_a_disjoint_run() -> None:
    r = ok("sprites_stride54")
    a, b = r.sym("set_a"), r.sym("set_b")
    sa, sb = r.get(f"split.sprites:${a:04X}"), r.get(f"split.sprites:${b:04X}")
    assert sa is not None and sb is not None
    assert sa.data["rows"] == [row(54, 9, "sprite", mode="unknown")]
    assert sb.data["rows"] == [row(54, 6, "sprite", mode="unknown")]
    assert sa.authority == sb.authority == "derived"
    assert sa.data["stride_basis"] == "offset_table"
    # the table's entries are groups of the run they point into, never objects
    assert [g["start"] for g in sa.data["groups"]] == [f"${a + i * 162:04X}" for i in range(3)]
    assert [g["start"] for g in sb.data["groups"]] == [f"${b + i * 162:04X}" for i in range(2)]
    assert all(g["by"] and g["by"][0].startswith("acc:") for g in sa.data["groups"])
    # one table reaches two disjoint runs: each is claimed as a set of its own
    pieces = {p.data["start"]: p for p in r.of("piece.sprites")}
    assert set(pieces) == {f"${a:04X}", f"${b:04X}"}
    assert all(p.data["basis"] == "pointer_entry" and p.authority == "derived"
               for p in pieces.values())  # fmt: skip
    oa, ob = r.obj(a + 200), r.obj(b + 200)
    assert (oa.data["start"], oa.data["end"]) == (f"${a:04X}", f"${a + 486:04X}")
    assert (ob.data["start"], ob.data["end"]) == (f"${b:04X}", f"${b + 324:04X}")
    assert oa.data["kind"] == ob.data["kind"] == "sprites"
    assert oa.data["bounds"]["start"]["basis"] == "split.sprites"
    pre = r.get(f"preview:d:${a:04X}")
    assert pre is not None
    assert (pre.data["stride"], pre.data["height"], pre.data["count"]) == (54, 18, 9)
    # the gap between the sets belongs to neither
    assert r.obj(r.sym("gap")).data["kind"] != "sprites"


def test_a_last_frame_cut_by_code_is_63_bytes() -> None:
    r = ok("sprites_short_tail")
    (sp,) = r.of("split.sprites")
    assert sp.data["end"] == f"${r.sym('tail'):04X}"
    assert sp.data["rows"] == [
        row(64, 3, "sprite", mode="unknown"),
        row(63, 1, "sprite", mode="unknown"),
    ]
    lay = r.get("layout:d:$2000")
    assert lay is not None and lay.data["rows"] == sp.data["rows"]
    pre = r.get("preview:d:$2000")
    assert pre is not None and pre.data["count"] == 4
    assert r.obj(r.sym("tail")).data["class"] == "code"


def test_detector_shapes_are_guessed_frames() -> None:
    r = ok("detectors")
    sprite = r.sym("sprite")
    sp = r.get(f"split.sprites:${sprite:04X}")
    assert sp is not None and sp.authority == "inferred"
    assert sp.data["rows"] == [row(64, 1, "sprite", mode="unknown")]
    assert sp.data["stride_basis"] == "guess"
    lay = r.get(f"layout:d:${sprite:04X}")
    assert lay is not None and lay.authority == "inferred"
    # the block the SID player reads is no sprite: no split over it
    assert r.get(f"split.sprites:${r.sym('tune'):04X}") is None


def test_two_sinks_over_one_start_are_one_set() -> None:
    # the VIC shows a 64-byte frame at `shapes`, a copy moves 256 bytes from there: one run
    r = ok("sprites_overlap")
    shapes = r.sym("shapes")
    sets = [s for s in r.of("split.sprites") if s.data["start"] == f"${shapes:04X}"]
    assert len(sets) == 1
    (sp,) = sets
    assert sp.data["end"] == f"${shapes + 256:04X}"
    assert sp.data["rows"] == [row(64, 4, "sprite", mode="unknown")]
    assert sp.data["stride"] == 64 and sp.authority == "derived"
    assert {"copy:" in c for c in sp.supports} == {True, False}


def test_overlapping_strides_that_disagree_keep_the_stronger_and_are_only_inferred() -> None:
    from rc64.analyze.split.sprites import Run, _overlap  # noqa: PLC0415

    a, b = Run(0x3000, 0x3040, 64, "vic"), Run(0x3000, 0x3000 + 4 * 54, 54, "offset_table")
    _overlap(a, b)
    assert (a.start, a.end, a.stride, a.basis, a.conflict) == (
        0x3000,
        0x30D8,
        54,
        "offset_table",
        True,
    )
    g, c = Run(0x3000, 0x3100, 256, "copy"), Run(0x3000, 0x3040, 64, "guess")
    _overlap(g, c)  # a guess gives way, and the copy's 256 stays until better evidence
    assert (g.end, g.stride, g.conflict) == (0x3100, 256, False)

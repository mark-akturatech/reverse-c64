"""Splitter plumbing: the registry slots, piece claims in `resolve`, the `layouts` pass and the
layout integrity checks (static-splitters group 1)."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, rerun, run
from rc64.analyze.base import RunContext, StoreView
from rc64.analyze.finish.integrity import Integrity
from rc64.analyze.finish.layouts import Layouts
from rc64.analyze.passes import stages
from rc64.analyze.split.common import FAMILIES, fold, framed, hex_rows, row, size_of
from rc64.analyze.split.sprites import SplitSprites
from rc64.load.image import Image
from rc64.store.records import Record

ORDER = [f"split_{f}" for f in FAMILIES]


def test_registry_order_and_no_partition_input() -> None:
    passes = stages()["analysis"]
    names = [p.name for p in passes]
    at = [names.index(n) for n in ORDER]
    assert at == sorted(at) and at == list(range(at[0], at[0] + 8)), names
    assert names.index("detectors") < at[0] and at[-1] < names.index("proposals")
    for p in passes:
        if p.name in ORDER:
            fam = p.name.removeprefix("split_")
            assert p.produces == {f"piece.{fam}", f"split.{fam}"}, p.name
            assert "object" not in p.needs | p.uses, f"{p.name} reads the partition"
    finish = [p.name for p in stages()["finish"]]
    assert finish.index("labels") < finish.index("layouts") < finish.index("integrity")


def test_row_helpers() -> None:
    assert framed(200, 64, "sprite") == [row(64, 3, "sprite"), row(8)]
    assert hex_rows(40) == [row(16, 2), row(8)]
    assert fold([row(8, 1, "glyph"), row(8, 2, "glyph"), row(8)]) == [row(8, 3, "glyph"), row(8)]
    assert size_of(framed(200, 64, "sprite")) == 200


# ---- resolve ---------------------------------------------------------------------------------


def _with_pieces(monkeypatch: pytest.MonkeyPatch, authority: str) -> Ran:
    base = run("split_piece")
    shapes = base.sym("shapes")

    def fake(self: SplitSprites, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        sinks = [s.id for s in view.of("sink") if s.data["kind"] == "sprites"]
        yield self.split(shapes, shapes + 256, "sprites", [row(64, 4, "sprite")], "derived", sinks)
        yield self.piece(shapes + 128, shapes + 256, "sprites", "pointer_entry", authority, sinks)

    monkeypatch.setattr(SplitSprites, "run", fake)
    r = rerun(base)
    assert r.gate == "PASS" and r.res.converged
    return r


@needs_kickass
def test_a_derived_piece_cuts_the_run_in_two(monkeypatch: pytest.MonkeyPatch) -> None:
    r = _with_pieces(monkeypatch, "derived")
    shapes = r.sym("shapes")
    a, b = r.obj(shapes), r.obj(shapes + 128)
    assert (a.id, b.id) == ("d:$2000", "d:$2080")
    assert a.data["end"] == "$2080" and b.data["end"] == "$2100"
    assert a.data["kind"] == b.data["kind"] == "sprites"
    assert b.data["bounds"]["start"] == {"basis": "split.sprites", "by": ["piece.sprites:$2080"]}
    assert a.data["bounds"]["end"]["basis"] == "split.sprites"
    assert a.data["bounds"]["start"]["basis"] == "vic"
    lay = r.get("layout:d:$2080")
    assert lay is not None and lay.data["rows"] == [row(64, 2, "sprite")]
    assert lay.data["source"] == "split.sprites:$2000" and lay.authority == "derived"


@needs_kickass
def test_an_inferred_piece_does_not_cut(monkeypatch: pytest.MonkeyPatch) -> None:
    r = _with_pieces(monkeypatch, "inferred")
    o = r.obj(r.sym("shapes") + 128)
    assert (o.data["start"], o.data["end"]) == ("$2000", "$2100")
    assert "piece.sprites:$2080" in [b["by"] for b in o.data["beat"]]


@needs_kickass
def test_without_a_split_every_sink_is_its_own_object() -> None:
    r = run("split_piece")
    assert r.gate == "PASS"
    assert r.get("layout:d:$0801") is not None


# ---- layouts ---------------------------------------------------------------------------------


def _view(objects: list[tuple[int, int, str]], splits: list[Record]) -> StoreView:
    v = StoreView()
    img = Image()
    lo, hi = min(o[0] for o in objects), max(o[1] for o in objects)
    img.put(lo, bytes(a & 0xFF for a in range(lo, hi)))
    v.artifacts["image"] = img
    objs = {}
    for s, e, kind in objects:
        oid = f"d:${s:04X}"
        data = {"class": "data", "start": f"${s:04X}", "end": f"${e:04X}", "kind": kind}
        objs[oid] = Record(oid, "object", "derived", data)
    v.replace("object", objs)
    for r in splits:
        v.replace(r.type, {**v.map(r.type), r.id: r})
    return v


def _split(fam: str, s: int, e: int, kind: str, rows: list[Any], auth: str = "derived") -> Record:
    data = {"start": f"${s:04X}", "end": f"${e:04X}", "kind": kind, "rows": rows, "groups": []}
    return Record(f"split.{fam}:${s:04X}", f"split.{fam}", auth, data)


def _layouts(v: StoreView) -> dict[str, Record]:
    out = {r.id: r for r in Layouts().run(v, RunContext(b"", "t"))}
    v.replace("layout", {k: r for k, r in out.items() if r.type == "layout"})
    v.replace("preview", {k: r for k, r in out.items() if r.type == "preview"})
    return out


def test_layout_sums_to_the_extent() -> None:
    v = _view([(0x2000, 0x2200, "sprites")], [_split("sprites", 0x2000, 0x2200, "sprites",
                                                     [row(64, 8, "sprite")])])  # fmt: skip
    out = _layouts(v)
    lay = out["layout:d:$2000"]
    assert lay.data["rows"] == [row(64, 8, "sprite")] and size_of(lay.data["rows"]) == 512
    assert lay.authority == "derived" and lay.data["source"] == "split.sprites:$2000"
    pre = out["preview:d:$2000"]
    assert (pre.data["generator"], pre.data["stride"], pre.data["count"]) == ("sprites", 64, 8)
    assert pre.data["colours"]["background"] == {"value": 0, "assumed": True}


def test_a_row_cut_by_the_object_boundary_is_shortened() -> None:
    v = _view([(0x3000, 0x30F0, "sprites")], [_split("sprites", 0x3000, 0x3100, "sprites",
                                                     [row(64, 4, "sprite")])])  # fmt: skip
    rows = _layouts(v)["layout:d:$3000"].data["rows"]
    assert [(r["bytes"], r["repeat"], r["format"]) for r in rows] == [
        (64, 3, "sprite"),
        (48, 1, "hex"),
    ]


def test_an_object_no_splitter_covered_is_fill() -> None:
    lay = _layouts(_view([(0x2000, 0x2028, "table")], []))["layout:d:$2000"]
    assert lay.data["rows"] == [row(16, 2), row(8)]
    assert lay.data["source"] == "none" and lay.authority == "derived"
    assert "preview:d:$2000" not in _layouts(_view([(0x2000, 0x2028, "table")], []))


def test_competing_splits_derived_first() -> None:
    v = _view(
        [(0x2000, 0x2040, "table")],
        [
            _split("text", 0x2000, 0x2040, "text",
                   [row(64, 1, "text", encoding="petscii_upper")], "inferred"),
            _split("tables", 0x2000, 0x2040, "table", [row(2, 32, "word")]),
        ],
    )  # fmt: skip
    lay = _layouts(v)["layout:d:$2000"]
    assert lay.data["rows"] == [row(2, 32, "word")]
    assert [(b["by"], b["lost_to"]) for b in lay.data["beat"]] == [
        ("split.text:$2000", "split.tables:$2000")
    ]


def test_text_that_does_not_round_trip_becomes_hex() -> None:
    # bytes $00-$3F: $00 has no petscii_upper character
    v = _view([(0x2000, 0x2010, "text")], [_split("text", 0x2000, 0x2010, "text",
                                                  [row(16, 1, "text", encoding="petscii_upper")],
                                                  "inferred")])  # fmt: skip
    (r,) = _layouts(v)["layout:d:$2000"].data["rows"]
    assert r["format"] == "hex"


def _integrity(v: StoreView) -> list[str]:
    v.replace("label", {})
    return [r.data["message"] for r in Integrity().run(v, RunContext(b"", "t"))]


def test_integrity_names_a_layout_that_does_not_sum() -> None:
    v = _view([(0x2000, 0x2200, "sprites")], [])
    _layouts(v)
    assert _integrity(v) == []
    lay = v.map("layout")["layout:d:$2000"]
    bad = Record(lay.id, "layout", "derived", {**lay.data, "rows": [row(16, 31), row(14)]})
    v.replace("layout", {lay.id: bad})
    assert _integrity(v) == ["the layout of d:$2000 sums to 510 bytes, the object has 512"]


def test_integrity_wants_a_layout_per_data_object_and_real_objects() -> None:
    v = _view([(0x2000, 0x2200, "sprites")], [])
    _layouts(v)
    lay = v.map("layout")["layout:d:$2000"]
    ghost = Record("layout:d:$9000", "layout", "derived", {**lay.data, "object": "d:$9000"})
    v.replace("layout", {ghost.id: ghost})
    msgs = _integrity(v)
    assert any("d:$9000, which is no object" in m for m in msgs)
    assert any("data object d:$2000 has no layout" in m for m in msgs)


# ---- rc64 show data, rc64 status -------------------------------------------------------------


@needs_kickass
def test_show_data_prints_bounds_layout_and_preview(capsys: pytest.CaptureFixture[str]) -> None:
    from rc64.cli import main

    r = run("detectors")
    chars = r.sym("chars")
    assert main(["show", "data", f"${chars:04X}", "-w", str(r.ws.root)]) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"d:${chars:04X}  ${chars:04X}-")
    assert "kind charset" in out and "basis " in out
    assert "layout  [" in out and f"+0     ${chars:04X}" in out
    assert "preview  [" in out and "generator charset" in out
    assert "bytes (256 of" in out
    # by id, and an address in the middle of the object
    assert main(["show", "data", f"d:${chars:04X}", "-w", str(r.ws.root)]) == 0
    assert capsys.readouterr().out == out
    assert main(["show", "data", f"${chars + 9:04X}", "-w", str(r.ws.root)]) == 0
    assert capsys.readouterr().out == out


@needs_kickass
def test_show_data_refuses_an_address_in_code(capsys: pytest.CaptureFixture[str]) -> None:
    from rc64.cli import main

    r = run("detectors")
    start = r.sym("start")
    assert main(["show", "data", f"${start:04X}", "-w", str(r.ws.root)]) == 1
    err = capsys.readouterr().err
    assert f"c:${start:04X}" in err and "not a data object" in err


@needs_kickass
def test_status_counts_layouts_and_previews() -> None:
    from rc64.cli_ws import status_lines

    r = run("detectors")
    lines = status_lines(r.ws)
    graphics = [
        o for o in r.of("object") if o.data.get("kind") in ("sprites", "charset", "screen_data")
    ]
    # (the one aligned block that only looks like a shape gets no picture)
    assert f"previews: {len(graphics) - 1} of {len(graphics)} graphics objects" in lines
    assert any(ln.startswith("layouts: ") and " data objects described (" in ln for ln in lines)

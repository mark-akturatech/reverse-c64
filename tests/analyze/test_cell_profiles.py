"""The `cell_profiles` pass on `ctx_cells.asm`: one cell per use shape."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64 import pipeline
from rc64.analyze import passes
from rc64.analyze.util import hx
from rc64.store.workspace import Workspace

pytestmark = needs_kickass

SHAPED = {
    "flag": {"flag", "tog"},
    "counter": {"count", "tog", "wlo", "whi"},
    "enum": {"mode"},
    "index": {"idx"},
    "pointer": {"ptr"},
    "shadow": {"border"},
    "param": {"arg"},
}


def _p(r: Ran, name: str) -> dict[str, Any]:
    rec = r.get(f"cell_profile:{hx(r.sym(name))}")
    assert rec is not None, name
    return rec.data


def _r(r: Ran, name: str) -> str:
    return f"r:{hx(r.sym(name))}"


def test_one_profile_per_classed_cell() -> None:
    r = run("ctx_cells")
    assert r.gate == "PASS" and r.res.converged
    cells = {c.data["cell"] for c in r.of("cell_class")}
    assert {p.data["cell"] for p in r.of("cell_profile")} == cells
    assert all(p.id == f"cell_profile:{p.data['cell']}" for p in r.of("cell_profile"))


def test_cell_classes_unchanged_without_the_pass(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    r = run("ctx_cells")
    before = {c.id: (c.authority, c.data) for c in r.of("cell_class")}
    st = passes.stages()
    st["finish"] = [p for p in st["finish"] if p.name != "cell_profiles"]
    monkeypatch.setattr(passes, "stages", lambda: st)
    shutil.copytree(r.ws.root, tmp_path / "ws")
    view = pipeline.analyze(Workspace(tmp_path / "ws")).view
    assert not view.of("cell_profile")
    assert {c.id: (c.authority, c.data) for c in view.of("cell_class")} == before


def test_a_counter() -> None:
    r = run("ctx_cells")
    p = _p(r, "count")
    assert p["stores"] == {"$00": [hx(r.sym("init") + 2), hx(r.sym("f1") - 3)]}
    assert set(p["ops"]) == {"store", "inc"} and p["ops"]["inc"] == [hx(r.sym("frame"))]
    assert p["steps"] == {"+1": [hx(r.sym("frame"))]}
    assert set(p["compares"]) == {"$28"}
    assert p["writers"] == sorted([_r(r, "init"), _r(r, "frame")])
    assert p["write_class"] == "steady" and p["why"] == {"writer": _r(r, "frame")}
    assert "tests" not in p  # (the branch follows the compare, not the load)


def test_a_flag_and_a_mask() -> None:
    r = run("ctx_cells")
    p = _p(r, "flag")
    assert set(p["stores"]) == {"$00", "$01"} and p["tests"]
    assert p["shapes"]["flag"]["rule"] == "pair_0_1"
    assert set(p["tests"]) <= set(p["shapes"]["flag"]["sites"])
    b = _p(r, "bits")
    assert list(b["masks"]) == ["$04"] and "shapes" not in b


def test_an_enum_an_index_and_a_pointer() -> None:
    r = run("ctx_cells")
    m = _p(r, "mode")
    assert set(m["stores"]) == {"$00", "$01", "$02", "$03"}
    assert m["shapes"]["enum"]["rule"] == "stores_3" and "flag" not in m["shapes"]
    i = _p(r, "idx")
    assert i["indexes"] == {hx(r.sym("table")): [hx(r.sym("f3") + 3)]}
    lo, hi = _p(r, "ptr"), r.get("cell_profile:$00FC")
    assert hi is not None
    assert lo["partner"]["cell"] == "$00FC" and lo["partner"]["half"] == "lo"
    assert lo["partner"]["basis"] == "pointer" and hi.data["partner"]["half"] == "hi"
    assert lo["shapes"]["pointer"]["pointer"] == "pointer:$00FB"
    assert _r(r, "frame") in lo["readers"]  # the indirect load reads the pointer
    assert lo["web_count"] == 1 and not lo["webs"][0]["local"]


def test_a_shadow_and_write_classes() -> None:
    r = run("ctx_cells")
    s = _p(r, "border")
    assert s["copied_to"] == {"$D020": [hx(r.sym("irq") + 3)]}
    assert _r(r, "irq") in s["readers"]
    assert _p(r, "initonly")["write_class"] == "init"
    assert _p(r, "idx")["write_class"] == "init"
    n = _p(r, "never")
    assert n["write_class"] == "never" and n["writers"] == [] and "open" not in n


def test_a_carry_pair() -> None:
    r = run("ctx_cells")
    lo = _p(r, "wlo")
    assert lo["partner"] == {
        "cell": hx(r.sym("whi")),
        "half": "lo",
        "basis": "inc_carry",
        "sites": [hx(r.sym("f5")), hx(r.sym("f5") + 5)],
    }
    assert _p(r, "whi")["partner"]["half"] == "hi"


def test_webs() -> None:
    r = run("ctx_cells")
    tmp = r.get("cell_profile:$0002")
    assert tmp is not None
    assert tmp.data["web_count"] == 3
    assert tmp.data["webs"] == [
        {"routines": [_r(r, n)], "local": True} for n in sorted(("s1", "s2", "s3"), key=r.sym)
    ]
    assert tmp.data["site_web_count"] == 3
    assert [(w["routines"], w["local"], len(w["sites"])) for w in tmp.data["site_webs"]] == [
        ([_r(r, n)], True, 2) for n in sorted(("s1", "s2", "s3"), key=r.sym)
    ]
    g = _p(r, "initonly")  # one writer, two routines that read it first
    assert g["webs"] == [{"all": True, "local": False}] and g["web_count"] == 1
    assert sorted([*g["readers"], *g["writers"]]) == sorted(
        [_r(r, "init"), _r(r, "frame"), _r(r, "irq")]
    )


def test_each_shape_on_its_cells_only() -> None:
    r = run("ctx_cells")
    names = {hx(v): k for k, v in r.symbols.items()}
    got: dict[str, set[str]] = {s: set() for s in SHAPED}
    for p in r.of("cell_profile"):
        for s in p.data.get("shapes", {}):
            got[s].add(names.get(p.data["cell"], p.data["cell"]))
    assert got == SHAPED


def test_param_cites_the_routine_and_call_sites() -> None:
    r = run("ctx_cells")
    sh = _p(r, "arg")["shapes"]["param"]
    assert sh["routines"] == [_r(r, "put")]
    calls = [hx(r.sym("f4") - 3)] + [hx(r.sym("frame") - 4)]
    assert sh["sites"] == sorted(calls)


def test_open_on_two_readings() -> None:
    r = run("ctx_cells")
    t = _p(r, "tog")
    assert set(t["shapes"]) == {"flag", "counter"}
    assert t["open"] == [{"q": "shapes", "shapes": ["flag", "counter"]}]
    assert all("open" not in p.data for p in r.of("cell_profile") if p.data["cell"] != t["cell"])


def test_authority_is_the_weakest_cited() -> None:
    r = run("ctx_cells")
    for p in r.of("cell_profile"):
        assert f"cell_class:{p.data['cell']}" in p.supports
        assert set(p.data["writers"]) <= set(p.supports)
        assert p.authority == "derived"


def test_webs_inside_one_routine() -> None:
    """Instruction-level webs: two values in one routine are two webs; a cell
    read on entry is one shared web, and a value of the reader's own a local web beside it."""
    r = run("cell_webs")
    tmp = r.get("cell_profile:$0003")
    assert tmp is not None and tmp.data["site_web_count"] == 2
    assert all(w["local"] and w["routines"] == [_r(r, "two")] for w in tmp.data["site_webs"])
    two = r.sym("two")
    assert [w["sites"] for w in tmp.data["site_webs"]] == [
        [hx(two + 3), hx(two + 5)],
        [hx(two + 13), hx(two + 15)],
    ]
    v = r.get("cell_profile:$0004")
    assert v is not None and v.data["site_web_count"] == 2
    shared, own = v.data["site_webs"]
    assert not shared["local"] and sorted(shared["routines"]) == sorted(
        [_r(r, "setv"), _r(r, "getv")]
    )
    assert own["local"] and own["routines"] == [_r(r, "getv")]
    getv = r.sym("getv")
    assert own["sites"] == [hx(getv + 7), hx(getv + 9)]

"""The `call_args` pass on `ctx_print.asm`: a printer called with four
constant message numbers and one unknown."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64 import pipeline
from rc64.analyze.finish import call_walk
from rc64.analyze.util import hx
from rc64.store.workspace import Workspace
from rc64.trace.sandbox import parse_value

pytestmark = needs_kickass

TEXTS = ["PRESS FIRE", "GAME OVER", "GET READY", "HIGH SCORE"]


def _sites(r: Ran) -> list[int]:
    """The five `JSR print` sites, in address order."""
    p = r.sym("print")
    return sorted(
        int(i.data["addr"][1:], 16)
        for i in r.of("ins")
        if i.data["mn"] == "jsr" and i.data["op"] == p
    )


def _arg(r: Ran, site: int) -> dict[str, Any]:
    rec = r.get(f"call_arg:{hx(site)}")
    assert rec is not None, hx(site)
    return rec.data


def test_each_constant_site_reaches_its_string() -> None:
    r = run("ctx_print")
    assert r.gate == "PASS"
    sites = _sites(r)
    assert len(sites) == 5 and {c.data["site"] for c in r.of("call_arg")} == {hx(s) for s in sites}
    table = r.sym("msgs")
    for n, site in enumerate(sites[:4]):
        a = _arg(r, site)
        assert a["callee"] == f"r:{hx(r.sym('print'))}" and a["contexts"] == [hx(site)]
        assert a["inputs"]["A"] == f"${n:02X}"
        sel = {s["base"]: s for s in a["selects"]}
        assert sel[hx(table)]["addresses"] == [hx(table + 2 * n)]
        assert sel[hx(table + 1)]["addresses"] == [hx(table + 2 * n + 1)]
        (word,) = a["words"]
        assert len(word["by"]) == 2  # the table entry and the pointer agree
        (reach,) = a["reaches"]
        assert reach["kind"] == "screen_data" and reach["text"] == TEXTS[n]
        rec = r.get(f"call_arg:{hx(site)}")
        assert rec is not None and reach["object"] in rec.supports


def test_the_unknown_site_selects_nothing() -> None:
    r = run("ctx_print")
    a = _arg(r, _sites(r)[4])
    assert a["inputs"]["A"] == "unknown"
    assert all("addresses" not in s for s in a["selects"])
    assert "words" not in a and "reaches" not in a
    rec = r.get(f"call_arg:{hx(_sites(r)[4])}")
    assert rec is not None and rec.authority == "derived"


def test_inputs_agree_with_the_state_at_the_site() -> None:
    """The cross-check: a register a `call_arg` gives is the `state` record's value there."""
    r = run("ctx_print")
    checked = 0
    for c in r.of("call_arg"):
        st = r.get(f"state:{c.data['site']}")
        assert st is not None
        for reg, v in c.data.get("inputs", {}).items():
            if reg not in ("A", "X", "Y"):
                continue
            s = st.data["state"].get(reg)
            if v == "unknown":
                assert s is None
                continue
            assert s is not None and parse_value(s) == parse_value(v)
            checked += 1
    assert checked == 4


def test_no_value_from_a_run() -> None:
    r = run("ctx_print")
    for c in r.of("call_arg"):
        assert not any(s.startswith("trace") for s in c.supports)


def test_a_capped_walk_selects_nothing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    r = run("ctx_print")
    monkeypatch.setattr(call_walk, "MAX_VISITS", 5)
    shutil.copytree(r.ws.root, tmp_path / "ws")
    view = pipeline.analyze(Workspace(tmp_path / "ws")).view
    args = view.of("call_arg")
    assert len(args) == 5
    for c in args:
        assert c.data["capped"] is True and c.data["visits"] == 5
        assert "selects" not in c.data and "reaches" not in c.data


def test_values_under_stated_assumptions() -> None:
    """An NMI handler that hands back no register makes A unknown at each site, and a store
    through an unknown pointer makes the table's bytes unknown: the block's A and the bytes as
    loaded are given under `assumes`, never as proven inputs, and the record is `inferred`."""
    r = run("ctx_print_havoc")
    assert r.gate == "PASS"
    sites = _sites(r)
    table = r.sym("msgs")
    (h,) = r.of("irq_handler")
    for n, site in zip((2, 3), sites, strict=True):
        rec = r.get(f"call_arg:{hx(site)}")
        assert rec is not None and rec.authority == "inferred"
        a = rec.data
        assert a["inputs"]["A"] == "unknown" and a["written"] == {"A": f"${n:02X}"}
        assert a["assumes"]["interrupts_keep"] == ["A"] and a["assumes"]["handlers"] == [h.id]
        assert a["assumes"]["as_loaded"] == [hx(table + 2 * n), hx(table + 2 * n + 1)]
        assert h.id in rec.supports
        (reach,) = a["reaches"]
        assert reach["text"] == TEXTS[n]


def test_a_tail_call_that_jumps_back_is_followed() -> None:
    """The loop of `scan` goes on through `step`, which jumps back into it: the read in the
    loop sees both table entries during the one call (a machine run showed the second)."""
    r = run("ctx_tail_back")
    assert r.gate == "PASS"
    tab = r.sym("tab")
    rec = r.get(f"call_arg:{hx(r.sym('start'))}")
    assert rec is not None
    (sel,) = rec.data["selects"]
    assert sel["addresses"] == [hx(tab), hx(tab + 1)]

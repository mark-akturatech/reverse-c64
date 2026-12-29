"""The sandbox machine and `sandbox.run` on purpose-built programs."""

from __future__ import annotations

from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64.analyze.util import hx
from rc64.load import roms
from rc64.store.records import Record
from rc64.trace import check, sandbox
from rc64.trace.sandbox import Step

pytestmark = needs_kickass


@pytest.fixture(autouse=True)
def no_roms(monkeypatch: pytest.MonkeyPatch) -> None:
    """No ROM images, whatever the machine has installed."""
    monkeypatch.setattr(roms, "search_dirs", list)


def go(r: Ran, label: str = "start", **kw: Any) -> dict[str, Any]:
    v = r.res.view
    return sandbox.run(v, v.artifact("image"), [Step(r.sym(label))], **kw)


def test_banked_out_kernal_reads_ram() -> None:
    r = run("sb_bank_ram")
    rep = go(r)
    assert rep["exit"]["reason"] == "returned"
    seen = next(d for d in rep["memory"] if d["addr"] == hx(r.sym("seen")))
    assert (seen["before"], seen["after"]) == ("$FF", "$00")  # RAM at $E000 is empty
    assert {"start": "$E000", "end": "$E001", "assumed": False} in rep["reads"]


def test_raster_read_is_assumed() -> None:
    rep = go(run("sb_raster"))
    assert {"start": "$D012", "end": "$D013", "assumed": True} in rep["reads"]
    assert any("assumed" in line and "$D012" in line for line in check.text(rep))


def test_rom_missing_stops_the_run() -> None:
    rep = go(run("call_rom"))
    assert (rep["exit"]["reason"], rep["exit"]["pc"]) == ("rom_missing", "$FFD2")


def test_endless_loop_hits_the_step_budget() -> None:
    r = run("irq_flag")
    rep = go(r, max_steps=2000)
    assert rep["exit"]["reason"] == "step_budget"
    assert rep["exit"]["hottest_block"] == hx(r.sym("wait"))


def test_lowest_member_with_its_reason() -> None:
    r = run("sb_set_context")
    rep = go(r, "show")
    c = next(c for c in rep["seeding"] if c["what"] == "$0001")
    assert (c["abstract"], c["value"], c["reason"]) == ("{$35,$37}", "$35", "lowest member")
    assert "$0001: {$35,$37} -> $35 (lowest member)" in "\n".join(check.text(rep))
    seen = next(d for d in rep["memory"] if d["addr"] == hx(r.sym("seen")))
    assert seen["after"] == "$35"


def test_set_wins() -> None:
    r = run("sb_set_context")
    rep = go(r, "show", sets={"$01": 0x37})
    c = next(c for c in rep["seeding"] if c["what"] == "$0001")
    assert (c["value"], c["reason"]) == ("$37", "command line")
    seen = next(d for d in rep["memory"] if d["addr"] == hx(r.sym("seen")))
    assert seen["after"] == "$37"


def test_unknown_context_lists_the_contexts() -> None:
    r = run("two_callers_01")
    with pytest.raises(sandbox.SandboxError) as e:
        go(r, "show", context="nope")
    assert "$0821:$0812" in str(e.value) and "$0821:$0819" in str(e.value)
    rep = go(r, "show", context="$0821:$0819")
    assert rep["context"] == "$0821:$0819"
    assert next(d for d in rep["memory"] if d["addr"] == "$0400")["after"] == "$35"


def test_indirect_target_is_listed() -> None:
    r = run("vector_two_writers")
    rep = go(r, check=True)
    (i,) = rep["indirect"]
    assert (i["site"], i["cell"]) == (hx(r.sym("go")), hx(r.sym("vec")))
    assert i["target"] == hx(r.sym("one")) and rep["check"] == []


def test_unwalked_instructions_are_listed() -> None:
    r = run("cell_no_jmp")
    rep = go(r, check=True)
    assert rep["unwalked"] == [hx(r.sym("handler"))]  # its RTS is the return
    (d,) = rep["check"]
    assert d["kind"] == "unwalked" and "indirect jump" in d["open"]


def test_init_then_play_fifty_times() -> None:
    r = run("sb_init_play")
    v = r.res.view
    seq = [Step(r.sym("init")), Step(r.sym("play"), 50)]
    rep = sandbox.run(v, v.artifact("image"), seq)
    assert len(rep["runs"]) == 51 and all(x["exit"] == "returned" for x in rep["runs"])
    count = next(d for d in rep["memory"] if d["addr"] == hx(r.sym("count")))
    assert (count["before"], count["after"]) == ("$FF", "$32")
    assert count["sites"] == sorted([hx(r.sym("init") + 2), hx(r.sym("play"))])
    assert rep["exit"]["steps"] == 2 + 50 * 2  # the returning RTS is not run
    assert (rep["authority"], rep["source"]) == ("observed", "sandbox")


class Narrowed:
    """A view whose summary for one routine was narrowed by hand."""

    def __init__(self, base: Any, rid: str, cells: dict[str, str]) -> None:
        self.base, self.rid, self.cells = base, rid, cells

    def of(self, rtype: str) -> list[Record]:
        out = self.base.of(rtype)
        if rtype != "summary":
            return out  # type: ignore[no-any-return]
        return [
            Record(
                s.id, s.type, s.authority, {**s.data, "cells": {**s.data["cells"], **self.cells}}
            )
            if s.id == self.rid
            else s
            for s in out
        ]


def test_check_agrees_with_a_true_summary() -> None:
    r = run("callee_sets_01")
    rep = go(r, "bank_out", check=True)
    assert rep["check"] == [] and check.text(rep)[-1] == "check: agrees"


def test_check_names_a_cell_outside_a_narrowed_summary() -> None:
    r = run("callee_sets_01")
    e = r.sym("bank_out")
    view = Narrowed(r.res.view, f"summary:{hx(e)}", {"$0001": "sets $36"})
    rep = sandbox.run(view, r.res.view.artifact("image"), [Step(e)], check=True)
    (d,) = rep["check"]
    assert (d["what"], d["value"], d["summary"]) == ("$0001", "$35", "sets $36")
    assert "$0001 is $35 on return" in check.text(rep)[-1]


def test_summary_texts() -> None:
    assert check.allows("preserves", 5, 5) and not check.allows("preserves", 5, 6)
    assert check.allows("sets {$35,$37}", 0, 0x37) and not check.allows("sets {$35,$37}", 0, 0x36)
    assert check.allows("sets %0000x0xx", 0, 0x0B) and not check.allows("sets %0000x0xx", 0, 0x10)
    assert check.allows("transforms and $7F", 0x9B, 0x1B)
    assert check.allows("transforms and $0F or $F0 +1", 0x00, 0xF1)
    assert check.allows("transforms +1", 0xFF, 0x00) and check.allows("transforms -1", 0, 0xFF)
    assert check.allows("transforms and $F8 bits $07 unknown", 0xFF, 0xFA)
    assert check.allows("clobbers", 1, 2) and check.allows("copies A", 1, 2)

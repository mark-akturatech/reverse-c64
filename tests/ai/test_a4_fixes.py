"""The ai-variables follow-ups: pair prefixes, pair names, KB system cells,
pokes that cannot fail, renamed tool names in prose, data decoded as code."""

from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from conftest import needs_kickass
from programs import run
from rc64.ai import poke_tests, pokes, var_check, var_groups, var_packet, var_write
from rc64.analyze.finish.cell_profiles import CellProfiles
from rc64.analyze.finish.cell_shapes import CellUse
from rc64.analyze.util import hx
from rc64.facts import Facts
from rc64.render import prose
from rc64.semantics import naming
from rc64.semantics.system_cells import system_cells
from rc64.store.records import Record
from rc64.store.workspace import Workspace, semantics_records


def _facts(r: Any) -> Facts:
    return Facts.load(r.ws)


@needs_kickass
def test_a_pair_takes_one_prefix() -> None:
    r = run("cell_pairs")
    f = _facts(r)
    lo, hi = r.sym("lo"), r.sym("hi")
    prof = var_groups.profiles(f)
    assert prof[lo].data["partner"]["cell"] == hx(hi)
    # the low byte's steps back `cnt__` for the high byte too
    assert naming.prefix_refusal("cnt__ticks_hi", hi, f) is None
    g = var_groups.group_of(f, hx(lo))
    assert set(g.cells) == {lo, hi}
    answer = {
        "cells": [
            {"cell": hx(lo), "label": "cnt__ticks_lo", "purpose": "Ticks, low byte.",
             "cites": [f"cell_profile:{hx(lo)}"]},
            {"cell": hx(hi), "label": "data__count_hi", "purpose": "Ticks, high byte.",
             "cites": [f"cell_profile:{hx(hi)}"]},
        ]
    }  # fmt: skip
    codes = {x.code for x in var_check.check(answer, f, r.ws, g.gid)}
    assert "pair_names_differ" in codes
    answer["cells"][1]["label"] = "cnt__ticks_hi"
    codes = {x.code for x in var_check.check(answer, f, r.ws, g.gid)}
    assert "pair_names_differ" not in codes


@needs_kickass
def test_a_kb_system_cell_keeps_its_kb_name(tmp_path: Path) -> None:
    r = run("cell_pairs")
    f = _facts(r)
    assert system_cells(f) == {0x0314: "CINV", 0x0315: "CINV_hi"}
    assert all(0x0314 not in g.cells for g in var_groups.groups(f))
    shutil.copytree(r.ws.root, tmp_path / "ws")
    ws = Workspace(tmp_path / "ws")
    f = Facts.load(ws)
    assert var_write.system_names(ws, f) == ["v:$0314", "v:$0315"]
    recs = semantics_records(ws.semantics())
    assert recs["v:$0314"]["label"] == "CINV" and recs["v:$0315"]["label"] == "CINV_hi"
    assert var_write.system_names(ws, Facts.load(ws)) == []  # (already written)


def test_an_avoid_of_the_patched_call_cannot_fail() -> None:
    ins = {0x2000: {"mn": "jsr", "mode": "abs", "op": 0x3000, "len": 3}}
    p = {"kind": "patch", "bytes": [{"addr": "$2000", "value": "$EA"}]}
    assert pokes.removed(p, ins) == {0x2000, 0x3000}
    step = {"variants": [{"executed": [{"start": "$3000", "end": "$3010"}]}]}
    ran = poke_tests.Run("s", step, None, "live")
    gone = poke_tests.Run("t", {"variants": [{"executed": []}]}, None, "live")
    v, why = poke_tests.verdict(
        {"kind": "avoid", "addr": "$3000"}, ran, gone, pokes.removed(p, ins)
    )
    assert v == "unconfirmed" and "cannot fail" in why
    v, _ = poke_tests.verdict({"kind": "avoid", "addr": "$3000"}, ran, gone)
    assert v == "confirmed"


def test_the_last_byte_of_an_executed_range_ran() -> None:
    # (probe.ran writes the end of a range as its last byte: an rts that ends one ran)
    step = {"variants": [{"executed": [{"start": "$9291", "end": "$92A8"}]}]}
    run = poke_tests.Run("s", step, None, "live")
    assert poke_tests.executed(run, "$9291") and poke_tests.executed(run, "$92A8")
    assert not poke_tests.executed(run, "$92A9") and not poke_tests.executed(run, "$9290")


def test_prose_takes_the_current_names() -> None:
    names = {"zp_10": "data__checksum", "sub_8d16": "draw_board"}
    text = "Adds A to zp_10 and calls sub_8d16; zp_100 and dat_zp_10 stay."
    assert prose.renamed(text, names) == (
        "Adds A to data__checksum and calls draw_board; zp_100 and dat_zp_10 stay."
    )
    p = prose.read({"r:$0810": {"header": "Clears zp_10."}}, names)
    assert p.headers[0x0810] == "Clears data__checksum."


def test_data_decoded_as_code_is_no_access_site() -> None:
    spans = [(0x0800, 0x0900, "derived"), (0xD400, 0xD440, "inferred")]
    assert var_packet.real_code(spans, 0x0810)
    assert not var_packet.real_code(spans, 0x4C3D)  # (in no code object)
    assert not var_packet.real_code(spans, 0xD405)  # (a guess of code over the SID)


@needs_kickass
def test_a_carry_chain_is_one_group() -> None:
    r = run("cell_pairs")
    f = _facts(r)
    cells = [r.sym(n) for n in ("f0", "f1", "f2")]
    assert {(cells[0], cells[1]), (cells[1], cells[2])} <= var_groups.carry_links(f)
    assert var_groups.group_of(f, hx(cells[0])).cells == tuple(cells)


def test_neighbours_that_are_sums_of_their_own_are_no_pair() -> None:
    r = run("cell_no_pairs")
    of = {p.data["cell"]: p.data.get("partner") for p in r.of("cell_profile")}
    assert {f"${r.sym(n):04X}" for n in ("x1", "x2", "x3")} <= set(of)
    assert all(of[f"${r.sym(n):04X}"] is None for n in ("x1", "x2", "x3"))


def test_a_picture_that_reads_as_an_undocumented_instruction_points_nowhere() -> None:
    def pairs(writers: list[Any], authority: str, mn: str) -> bool:
        p = CellProfiles()
        p.ps = {0x12: CellUse(), 0x13: CellUse()}
        ins = Record("ins:$2000", "ins", authority, {"addr": "$2000", "mn": mn})
        p.chance = {0x2000} if p.guessed(ins) else set()
        ptr = Record("pointer:$0012", "pointer", "inferred",
                     {"lo": "$0012", "hi": "$0013", "uses": ["$2000"],
                      "writers": writers})  # fmt: skip
        view: Any = SimpleNamespace(of=lambda _t: [ptr])
        p._pointers(view)
        return p.ps[0x12].partner is not None

    assert not pairs([], "inferred", "slo")
    assert pairs([], "derived", "slo") and pairs([], "inferred", "lda")
    assert pairs([{"lo_store": "$1000"}], "inferred", "slo")

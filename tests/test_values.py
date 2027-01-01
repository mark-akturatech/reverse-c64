"""Numbers that stand for something, by name: colors, addresses in short, table bases that lie in
the code before the table, and the constants an answer gives (`rc64.values`)."""

from __future__ import annotations

import atexit
import functools
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64 import pipeline
from rc64.facts import Facts
from rc64.render import addresses, bases, constants, sprite_records
from rc64.render.output import Output
from rc64.render.source import Renderer
from rc64.semantics import tables
from rc64.store.workspace import Workspace
from rc64.style import wording
from rc64.values import answer, record
from rc64.values.packet import Desk

pytestmark = needs_kickass


NAMES = {"pages": "data__page_list", "sets": "data__set_list", "hues": "data__hue_list",
         "kinds": "data__kind_list"}  # fmt: skip


@functools.cache
def _named() -> Workspace:
    """The program with names for its tables and for the area its pages lead to."""
    r = run("numbers", 0x1000)
    root = Path(tempfile.mkdtemp(prefix="rc64-numbers-"))
    atexit.register(shutil.rmtree, root, True)
    shutil.copytree(r.ws.root, root / "ws")
    ws = Workspace(root / "ws")
    sem = {f"d:${r.sym(n):04X}": {"label": label} for n, label in NAMES.items()}
    sem["v:$5800"] = {"label": "data__graphics"}
    ws.write_json(ws.semantics_path, ws.semantics() | sem, "semantics")
    pipeline.analyze(ws)
    return ws


def _facts(r: Ran, more: dict[str, Any] | None = None) -> Facts:
    f = tables.load(_named(), moves=True)
    return f.with_semantics({**f.semantics, **more}) if more else f


def _text(out: Output) -> str:
    return "\n".join(ln for lines in out.files.values() for ln in lines)


def _site(r: Ran, value: int, nth: int = 0) -> str:
    ins = Facts.load(r.ws).ins()
    at = [a for a, i in sorted(ins.items()) if i["mode"] == "imm" and i["op"] == value]
    return f"${at[nth]:04X}"


def test_a_color_is_named_only_where_every_store_is_of_a_color() -> None:
    src = _text(Renderer(_facts(run("numbers", 0x1000))).render("t"))
    assert "lda #WHITE" in src and "BLACK,WHITE,LIGHT_BLUE" in src
    assert "ldx #LIGHT_BLUE" in src and "ldx #RED" in src  # (a branch in between)
    first = src.index("lda #WHITE")
    assert "lda #$00" in src[first : first + 400]  # (the zero that clears a cell too)


def test_an_operand_in_front_of_its_table_is_written_from_the_table() -> None:
    r = run("numbers", 0x1000)
    f = _facts(r)
    assert {t - (t + off) for t, _n, off in bases.before(f).values()} == {1}
    src = _text(Renderer(f).render("t"))
    assert "data__page_list-1,x" in src and "data__set_list-1,x" in src


def test_pages_and_character_set_bits_are_written_from_the_place() -> None:
    f = _facts(run("numbers", 0x1000))
    src = _text(Renderer(f).render("t"))
    assert ">data__graphics" in src and ">(data__graphics+$0800)" in src
    assert "charset_bits(data__graphics)" in src


def _answer(r: Ran) -> dict[str, Any]:
    k = r.sym("kinds")
    return {"groups": [{
        "what": "kinds of thing", "base": "decimal",
        "names": [{"name": "KIND_SHIP", "value": 13}, {"name": "KIND_PLANE", "value": 8}],
        "uses": [{"at": _site(r, 13), "as": "KIND_SHIP"}],
        "bytes": [{"from": f"${k:04X}", "to": f"${k + 2:04X}"}], "cells": []}],
        "also": [], "functions": [], "letters": [], "tables": [], "pictures": [], "strips": [],
        "packed": [], "drawn": [], "labels": [], "records": [], "scales": [], "tunes": [],
        "kept": [], "left": [], "note": None}  # fmt: skip


def test_an_answer_names_a_number_only_where_it_says() -> None:
    r = run("numbers", 0x1000)
    f = _facts(r, {"_program": {"values": _answer(r)}})
    src = _text(Renderer(f).render("t"))
    assert ".const KIND_SHIP = 13" in src and src.count("cmp #KIND_SHIP") == 1
    assert "cmp #$0D" in src and "KIND_SHIP,KIND_PLANE,KIND_SHIP" in src
    flat = Renderer(f).render("t", flat=True)  # (no question to a model moves)
    assert "KIND_SHIP" not in _text(flat) and "#WHITE" not in _text(flat)


def test_a_name_the_facts_give_too_is_defined_once() -> None:
    out = constants.Constants(values={"TOOTH_COUNT": 8})
    record._define(out, "sizes", [("TOOTH_COUNT", "8", 8), ("LIMIT", "3", 3)])
    record._define(out, "sizes again", [("LIMIT", "3", 3)])
    assert out.blocks == [("sizes", [("LIMIT", "3", 3)])]
    assert out.values == {"TOOTH_COUNT": 8, "LIMIT": 3}


def test_what_an_answer_is_refused_for() -> None:
    r = run("numbers", 0x1000)
    d = Desk.of(r.ws, _facts(r))
    assert not [x for x in answer.check(_answer(r), d) if x.code != "not_answered"]

    def codes(change: Any) -> set[str]:
        a = _answer(r)
        change(a["groups"][0], a)
        return {x.code for x in answer.check(a, d)}

    assert "wrong_value" in codes(lambda g, a: g["uses"][0].update({"as": "KIND_PLANE"}))
    assert "no_number" in codes(lambda g, a: g["uses"][0].update(at="$1000", **{"as": "KIND_SHIP"})
                                or g["uses"][0].update(at="$0002"))  # fmt: skip
    assert "name" in codes(lambda g, a: g["names"][0].update(name="SHIP"))
    assert "name" in codes(lambda g, a: g["names"][0].update(name="VALUE_SHIP"))
    assert "unused" in codes(lambda g, a: g.update(uses=[], bytes=[]))
    also = {"at": _site(r, 13, 1), "as": "<data__graphics"}
    assert "wrong_value" in codes(lambda g, a: a.update(also=[also]))


def test_the_scanner_knows_a_bare_address() -> None:
    assert wording.BARE.match("    sta $0500,x")
    assert wording.WRONG_BASE.match("    adc D6510,x")
    assert not wording.BARE.match("    lda #$05") and not wording.WRONG_BASE.match("    sta D6510")


def test_a_table_of_whole_sprites_shows_each_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(addresses, "within", lambda f, s, e: False)
    monkeypatch.setattr(tables, "width", lambda f, oid: 64)

    def rows(name: str) -> list[tuple[int, int, str, str]]:
        facts = SimpleNamespace(semantics={}, of=lambda kind: [], memo={})
        r = SimpleNamespace(packet=False, flat=False, f=facts, names=lambda: {0x1000: name},
                            img=SimpleNamespace(read=lambda a: 0x18), objects=[],
                            constants=None, dispatched={})  # fmt: skip
        return list(sprite_records.rows(r, "d:$1000", 0x1000, 0x1080))

    got = rows("data__frog_sprite_list")
    assert len(got) == 2 * 22 and got[0][2] == ".byte %00011000,%00011000,%00011000"
    assert got[0][3].startswith("...##......##......##...") and "frame 1" in got[22][3]
    assert not sprite_records.pictures("data__sprite_x_pos_list")
    # a sprite nothing shows, named by an answer alone, its empty end left out
    said = SimpleNamespace(of=lambda _t: [], memo={}, semantics={})
    one = SimpleNamespace(packet=False, flat=False, f=said, internal={0x1000},
                          names=lambda: {0x1000: "data__unused_block_sprite"})  # fmt: skip
    assert sprite_records.shape(one, "u:$1000", 0x1000, 0x1017)
    assert not sprite_records.shape(one, "u:$1000", 0x1000, 0x1080)
    # another wide table is cut to lines a reader can see
    monkeypatch.setattr(addresses, "table", lambda r, s, e, w: iter(
        [(a, a + w, ".byte " + ",".join(["$18"] * w)) for a in range(s, e, w)]))  # fmt: skip
    monkeypatch.setattr(constants, "pieces", lambda c, s, e: [(s, e)])
    assert {b - a for a, b, _t, _n in rows("data__lane_list")} == {16}


def test_a_rom_address_in_a_formula_is_written_by_its_name() -> None:
    from types import SimpleNamespace

    from rc64.values import record

    f: Any = SimpleNamespace(image=SimpleNamespace(loaded=lambda a: a == 0xEB49))
    assert record._rom("<$EB48", f) == ("<SHFLOG", {"SHFLOG": 0xEB48})
    assert record._rom("<$EB4A", f) == ("<$EB4A", {})  # (inside the routine: no name of its own)
    f.image.loaded = lambda a: True  # the program's own bytes lie there
    assert record._rom("<$EB48", f) == ("<$EB48", {})

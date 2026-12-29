"""The `notes` pass on `ctx_notes.asm`: each note class on its site,
no meaning where the use does not support one, and the old records untouched."""

from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64 import pipeline
from rc64.analyze import passes
from rc64.analyze.finish import notes_consts
from rc64.analyze.finish.notes import loop_text
from rc64.analyze.finish.notes_consts import colour_names, inputs, kernal_mapped
from rc64.analyze.util import hx
from rc64.facts import Facts
from rc64.store.workspace import Workspace


def _site(r: Ran, label: str, offset: int = 0) -> int:
    return r.sym(label) + offset


def _note(r: Ran, site: int, cls: str) -> dict[str, Any]:
    rec = r.get(f"note:{hx(site)}:{cls}")
    assert rec is not None, f"no {cls} note at {hx(site)}"
    assert rec.data["site"] == hx(site) and rec.data["class"] == cls
    return dict(rec.data)


def _classes_at(r: Ran, site: int) -> set[str]:
    return {n.data["class"] for n in r.of("note") if n.data["site"] == hx(site)}


@needs_kickass
def test_copy_and_its_loop() -> None:
    r = run("ctx_notes")
    assert r.gate == "PASS"
    loop = _note(r, r.sym("copy"), "loop")
    assert loop["text"] == "X from $05 down to $00, 6 passes"
    assert loop["values"]["registers"] == [
        {"reg": "x", "init": [5], "step": -1, "last": 0, "count": 6}
    ]
    copy = _note(r, _site(r, "copy", 3), "copy")  # the `STA dst,X`
    assert copy["values"]["moves"] == [{"len": 6, "src": r.sym("src"), "dst": r.sym("dst")}]
    assert copy["text"] == f"copies 6 bytes from {hx(r.sym('src'))} to {hx(r.sym('dst'))}"
    rec = r.get(f"note:{hx(_site(r, 'copy', 3))}:copy")
    assert rec is not None and any(s.startswith("copy:") for s in rec.supports)


@needs_kickass
def test_fill() -> None:
    r = run("ctx_notes")
    fill = _note(r, r.sym("fill"), "fill")
    assert fill["values"]["moves"] == [{"len": 16, "dst": r.sym("buf"), "value": 0}]
    assert fill["text"] == f"fills 16 bytes at {hx(r.sym('buf'))} with $00"


@needs_kickass
def test_colour_through_a_shadow() -> None:
    r = run("ctx_notes")
    store = _site(r, "fill", 8)  # LDA #$07 / STA shadow after the fill loop
    got = _note(r, store, "colour")
    assert got["text"] == "yellow (copied to $D020)"
    assert got["values"]["value"] == 7 and got["values"]["register"] == 0xD020
    rec = r.get(f"note:{hx(store)}:colour")
    assert rec is not None and f"cell_profile:{hx(r.sym('shadow'))}" in rec.supports


@needs_kickass
def test_char_after_a_screen_load_and_a_bound() -> None:
    r = run("ctx_notes")
    row = r.sym("row")
    assert _classes_at(r, row + 2) == {"fill"}  # STA $0400,X of #$20: the fill says it
    bound = _note(r, row + 6, "bound")  # CPX #40
    assert bound["text"] == "40: screen columns"
    assert bound["values"]["indexes"] == [row + 2]
    cmp = row + 13  # LDA $0400 / CMP #$20
    assert _note(r, cmp, "char")["values"] == {
        "value": 0x20,
        "encoding": "screencode_upper",
        "load": row + 10,
    }


@needs_kickass
def test_no_bound_on_a_plain_compare() -> None:
    r = run("ctx_notes")
    plain = [i for i in r.of("ins") if i.data["mn"] == "cmp" and i.data["op"] == 0x28]
    assert len(plain) == 1
    assert _classes_at(r, int(plain[0].data["addr"][1:], 16)) == set()


@needs_kickass
def test_kernal_call() -> None:
    r = run("ctx_notes")
    (site,) = [
        int(i.data["addr"][1:], 16)
        for i in r.of("ins")
        if i.data["mn"] == "jsr" and i.data["op"] == 0xFFD2
    ]
    got = _note(r, site, "kernal")
    assert got["text"] == 'KERNAL output a character: A=$41 "A"'
    assert got["values"]["A"] == 0x41 and got["values"]["symbol"] == "CHROUT"
    assert "PETSCII" in got["values"]["access"]


@needs_kickass
def test_selects_through_the_printer() -> None:
    r = run("ctx_notes")
    calls = sorted(
        int(i.data["addr"][1:], 16)
        for i in r.of("ins")
        if i.data["mn"] == "jsr" and i.data["op"] == r.sym("print")
    )
    texts = [_note(r, c, "selects")["text"] for c in calls]
    assert texts == ['selects "PRESS FIRE"', 'selects "GET READY"']
    rec = r.get(f"note:{hx(calls[0])}:selects")
    assert rec is not None and f"call_arg:{hx(calls[0])}" in rec.supports


@needs_kickass
def test_authority_is_the_weakest_cited() -> None:
    r = run("ctx_notes")
    rank = {"inferred": 0, "derived": 1, "observed": 2}
    for n in r.of("note"):
        cited = [r.get(s) for s in n.supports]
        floor = min(rank[c.authority] for c in cited if c is not None)
        assert rank[n.authority] <= floor, n.id


@needs_kickass
def test_old_records_unchanged_without_the_pass(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    r = run("ctx_notes")
    assert r.of("note")
    before = {c.id: (c.authority, c.data) for t in ("annotation", "reg_write") for c in r.of(t)}
    st = passes.stages()
    st["finish"] = [p for p in st["finish"] if p.name != "notes"]
    monkeypatch.setattr(passes, "stages", lambda: st)
    shutil.copytree(r.ws.root, tmp_path / "ws")
    view = pipeline.analyze(Workspace(tmp_path / "ws")).view
    assert not view.of("note")
    after = {c.id: (c.authority, c.data) for t in ("annotation", "reg_write") for c in view.of(t)}
    assert after == before


def test_loop_with_no_bound() -> None:
    values, text = loop_text({"reg": "y", "init": [0], "step": 1, "ranged": False})
    assert text == "Y from $00, step +1, bound unknown"
    assert values["bound"] == "unknown" and "count" not in values


def test_colour_names_and_banking() -> None:
    assert colour_names()[7] == "yellow" and len(colour_names()) == 16
    assert kernal_mapped("$37", 0xFFD2) == "certain"
    assert kernal_mapped("$35", 0xFFD2) is None  # HIRAM clear: RAM at $E000
    assert kernal_mapped("?", 0xFFD2) == "maybe"


def test_kernal_inputs_from_the_access_line() -> None:
    assert inputs({"access": {"write": "A=length, X/Y=low/high address"}}) == {"a", "x", "y"}
    assert inputs({"access": {"read": "A = char, 0 if none"}}) == set()  # an output only


# ---- rendering (source-render delta) ------------------------------------------------------


@needs_kickass
def test_notes_render_after_the_annotation() -> None:
    r = run("ctx_notes")
    assert r.gate == "PASS"  # comments only: the bytes are the same
    src = r.main_asm(orig=True)  # (the orig tree: the address column)
    store = next(ln for ln in src.splitlines() if "copies 6 bytes" in ln)
    assert store.lstrip().startswith("sta ") and "$0813" in store
    assert "from $" not in store.split("//")[1].split("$0813")[0]  # labels, not addresses
    assert "40: screen columns" not in src  # `bound` is not on the allow-list
    assert 'selects "PRESS FIRE"' in src


def test_string_comments_only_for_text() -> None:
    from rc64.render.datafiles import string_comments
    from rc64.store.records import Record

    def tv(*strings: tuple[str, str, str], obj: str = "d:$1000") -> Record:
        rows = [{"start": s, "text": t, "rendered": how} for s, t, how in strings]
        data = {"object": obj, "strings": rows}
        return Record(f"text_value:{obj}", "text_value", "inferred", data, (), "t")

    got = string_comments(
        [
            tv(
                ("$1000", "HELLO", "bytes"),
                ("$1006", "SHOWN", "text"),
                ("$100C", "AB", "bytes"),
                ("$1010", "@@@@@", "bytes"),
                ("$1016", "Q{$15}{$15}U", "bytes"),
                ("$1020", "GAME{$A0}OVER", "bytes"),
            ),
            tv(("$2000", "GUESSED TEXT", "bytes"), obj="d:$2000"),  # a detector guess only
        ],
        {"d:$1000"},
    )
    assert got == {0x1000: '// "HELLO"', 0x1020: '// "GAME{$A0}OVER"'}


def test_only_a_loop_that_steps_the_index_fills_a_table() -> None:
    r = run("store_by_argument")
    assert r.gate == "PASS"
    facts = Facts.load(r.ws)
    assert facts.of("fill"), "the facts still say which bytes the stores reach"
    said = [str(n.data["text"]) for n in facts.of("note") if n.data["class"] == "fill"]
    assert said == ["fills 10 bytes at $0500 with $01"]


def test_no_character_at_a_cell_used_as_a_variable() -> None:
    def rec(**data: object) -> SimpleNamespace:
        return SimpleNamespace(id="x", data=data)

    c = object.__new__(notes_consts.Constants)
    c.xref = {n: {"base": a, "mode": "abs"} for n, a in enumerate(("$0044", "$0701", "$0547"))}
    c.profiles = {0x0701: rec(steps={"inc": 1}), 0x0547: rec(compares={"$20": 1})}
    with patch.object(notes_consts, "is_cell", lambda x: True):
        assert [c._variable(n) for n in (0, 1, 2, None)] == [True, True, False, False]

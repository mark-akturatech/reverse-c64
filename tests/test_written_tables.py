"""Tables written as what they are, from the lines an answer gives (`rc64.values.written`)."""

from __future__ import annotations

import atexit
import copy
import functools
import shutil
import tempfile
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import run
from rc64 import cli, pipeline
from rc64.analyze.util import hx
from rc64.semantics import tables
from rc64.store.workspace import Workspace
from rc64.values import answer, written
from rc64.values.packet import Desk

pytestmark = needs_kickass


@functools.cache
def _ws() -> tuple[Workspace, dict[str, int]]:
    r = run("written_tables", 0x1000)
    root = Path(tempfile.mkdtemp(prefix="rc64-written-"))
    atexit.register(shutil.rmtree, root, True)
    shutil.copytree(r.ws.root, root / "ws")
    ws = Workspace(root / "ws")
    at = {n: r.sym(n) for n in ("start", "words", "edges", "runs", "blocks", "width")}
    sem = {f"d:{hx(a)}": {"label": f"data__{n}_list"} for n, a in at.items() if n != "start"}
    ws.write_json(ws.semantics_path, ws.semantics() | sem, "semantics")
    pipeline.analyze(ws)
    return ws, at


def _answer(d: Desk, at: dict[str, int]) -> dict[str, Any]:
    gap = next(a for a in sorted(d.immediates) if d.immediates[a] == 4)
    rest = [hx(a) for a in sorted(d.must) if a != gap]
    names = [("EDGE_FIRST", 42), ("EDGE_SPACING", 64), ("EDGE_WIDTH", 14), ("EDGE_COUNT", 5)]
    return {
        "groups": [
            {"what": "the edges", "base": "decimal", "uses": [], "bytes": [], "cells": [],
             "names": [{"name": n, "value": v} for n, v in names]},
            {"what": "widths", "base": "decimal", "bytes": [], "cells": [],
             "names": [{"name": "GROUP_TRIM", "value": 4}],
             "uses": [{"at": hx(gap), "as": "GROUP_TRIM"}]},
        ],
        "also": [],
        "functions": [{"name": "chars_for_set", "params": ["chars", "set"],
                       "gives": "chars*16 + set"}],
        "letters": [{"name": "status_text", "letters": "AFLOSTWIMER=0123456789", "first": 51}],
        "tables": [
            {"at": hx(at["words"]), "count": None,
             "rows": ['status_text("FAST")', 'status_text("ALOATA")']},
            {"at": hx(at["edges"]), "count": "EDGE_COUNT",
             "rows": [".byte <(EDGE_FIRST + i*EDGE_SPACING), "
                      "<(EDGE_FIRST + i*EDGE_SPACING + EDGE_WIDTH)"]},
            {"at": hx(at["runs"]), "count": None,
             "rows": [".byte 32, WHITE", ".byte 8, RED", ".byte 80, LIGHT_GREEN", ".byte 0"]},
            {"at": hx(at["blocks"]), "count": None,
             "rows": [".byte chars_for_set(3, 1), chars_for_set(5, 1)"]},
        ],
        "pictures": [], "strips": [], "packed": [], "drawn": [], "labels": [], "records": [],
        "scales": [], "tunes": [],
        "kept": [{"at": [*rest, *(hx(s) for s in d.tables if s not in at.values())],
                  "why": "counts"}],
        "left": [{"cell": c, "why": "plain amounts"} for c in d.asked],
        "note": None,
    }  # fmt: skip


@functools.cache
def _desk() -> Desk:
    ws, _at = _ws()
    return Desk.of(ws, tables.load(ws, moves=True))


def test_the_source_shows_what_the_bytes_are() -> None:
    ws, at = _ws()
    a = _answer(_desk(), at)
    assert [f.text() for f in answer.check(a, _desk())] == []
    answer.write(ws, a, "sha256:" + "0" * 64)
    for step in ("build", "verify"):  # (the assembler gives the same bytes)
        assert cli.main([step, str(ws.root)]) == 0
    text = "\n".join(p.read_text() for p in sorted(ws.root.glob("src/*.asm")))
    for line in ('status_text("FAST")', ".byte 80, LIGHT_GREEN", "chars_for_set(3, 1)",
                 "for (var i = 0; i < EDGE_COUNT; i++) {", ".const EDGE_SPACING = 64",
                 "sbc #GROUP_TRIM", "cpy #RASTER-SP0X", '"AFLOSTWIMER=0123456789"',
                 ".function chars_for_set(chars, set) { .return chars*16 + set }"):  # fmt: skip
        assert line in text, line
    assert ".byte $00,$11,$22,$33" not in text and ".byte $11,$22,$33" in text  # (what is behind)


@pytest.mark.parametrize(
    ("where", "change", "code"),
    [
        ("tables", lambda a: a["tables"][0]["rows"].__setitem__(0, 'status_text("SLOW")'),
         "wrong_value"),
        ("tables", lambda a: a["tables"][0]["rows"].__setitem__(0, 'status_text("FAZT")'),
         "wrong_value"),
        ("tables", lambda a: a["tables"][1].update(count="6"), "wrong_value"),
        ("tables", lambda a: a["tables"][2]["rows"].append(".fill 3, 0"), "wrong_value"),
        ("tables", lambda a: a["functions"][0].update(gives="chars*8 + set"), "wrong_value"),
        ("names", lambda a: a["letters"][0].update(name="status"), "name"),
        ("kept", lambda a: a["kept"].clear(), "not_answered"),
        ("tables", lambda a: a["tables"].pop(), "not_answered"),
    ],
)  # fmt: skip
def test_what_is_refused(where: str, change: Any, code: str) -> None:
    a = copy.deepcopy(_answer(_desk(), _ws()[1]))
    change(a)
    assert code in {f.code for f in answer.check(a, _desk())}, where


def test_the_arguments_of_a_line() -> None:
    assert written.arguments("f(1, 2), <(a + 1), 3") == ["f(1, 2)", "<(a + 1)", "3"]
    t = written.Terms({"WHITE": 1}, {}, dict(written.STANDARD))
    assert written.gives(".byte -4, WHITE", t) == [0xFC, 1]
    assert written.gives('reverse_text("A1")', t) == [0x81, 0xB1]
    assert written.gives(".word $1234 + 1", t) == [0x35, 0x12]

"""`rc64 lint` (run-hardening 5a.5): each code on a rendered source with the fault written into it,
and nothing on the source as rendered."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64 import lint
from rc64.analyze.util import hx
from rc64.cli import main
from rc64.facts import Facts
from rc64.render import prose
from rc64.store.workspace import Workspace

pytestmark = needs_kickass


def _copy(r: Ran, tmp: Path) -> Workspace:
    shutil.copytree(r.ws.root, tmp / "ws")
    return Workspace(tmp / "ws")


def _swap(ws: Workspace, old: str, new: str) -> None:
    """Write a fault into the rendered source, line for line."""
    hit = 0
    for p in lint.files(ws.root):
        t = p.read_text()
        hit += t.count(old)
        p.write_text(t.replace(old, new))
    assert hit, old


def _found(ws: Workspace, sem: dict[str, Any] | None = None) -> set[tuple[str, str]]:
    f = Facts.load(ws)
    f = f.with_semantics(sem) if sem is not None else f
    return {(x.code, x.text) for x in lint.workspace(ws, f)}


@pytest.mark.parametrize("name", ["kb_names", "under_io", "voice_records", "irq_sides"])
def test_a_rendered_source_is_clean(name: str) -> None:
    assert _found(run(name).ws) == set()


def test_numbers_the_kb_names(tmp_path: Path) -> None:
    ws = _copy(run("kb_names"), tmp_path)
    _swap(ws, "jsr CLEAR+2", "jsr $A660")
    _swap(ws, "sta EXTCOL\n", "sta $D020\n")
    assert _found(ws) == {("raw_address", "$A660"), ("raw_address", "$D020"),
                          ("io_not_named", "sta $D020")}  # fmt: skip


def test_a_chip_access_named_as_ram(tmp_path: Path) -> None:
    ws = _copy(run("kb_names"), tmp_path)
    _swap(ws, "sta EXTCOL\n", "sta dat_0900+50976\n")
    assert ("io_not_named", "sta dat_0900+50976") in _found(ws)


def test_names_an_answer_gave_and_names_nothing_has(tmp_path: Path) -> None:
    r = run("kb_names")
    ws = _copy(r, tmp_path)
    at = hx(r.sym("count"))
    tool = Facts.load(ws).labels()[r.sym("count")]
    _swap(ws, "sta EXTCOL\n", "sta EXTCOL  // as old_border_name says\n")
    sem = {f"d:{at}": {"label": "cnt__frames"}}
    assert _found(ws, sem) == {("tool_name_answered", tool), ("prose_name", "old_border_name")}


def test_a_tool_note_beside_an_analysts_comment(tmp_path: Path) -> None:
    r = run("kb_names")
    ws = _copy(r, tmp_path)
    at = next(hx(a) for a, i in Facts.load(ws).ins().items() if i.get("op") == 0xDD04)
    start = f"r:{hx(r.sym('start'))}"
    sem = {start: {"label": "start_up", "comments": {at: "shortest pulse"}}}
    assert ("note_doubled", "timer A latch low byte set to $FE") in _found(ws, sem)


def test_a_field_named_after_one_record(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    r = run("voice_records")
    ws = _copy(r, tmp_path)
    w, at = str(ws.root), hx(r.sym("length"))
    assert main(["set", "-w", w, "label", f"d:{at}", "data__voice_1_length"]) == 0
    assert main(["analyze", w]) == 0 and main(["build", w]) == 0
    capsys.readouterr()
    assert main(["lint", w, "--json"]) == 1
    got = json.loads(capsys.readouterr().out)
    assert got["counts"] == {"entry_name": 1}
    assert main(["set", "-w", w, "label", f"d:{at}", "data__note_length"]) == 0
    assert main(["analyze", w]) == 0 and main(["build", w]) == 0 and main(["lint", w]) == 0


def test_ids_of_the_store_stay_out_of_the_prose(tmp_path: Path) -> None:
    ws = _copy(run("kb_names"), tmp_path)
    _swap(ws, "sta EXTCOL\n", "sta EXTCOL  // as kb:c64:DD04 and ins:$0811 say\n")
    assert {c for c, _t in _found(ws)} == {"citation"}
    text = "Like a turbo loader (kb:topic:tape), see [ins:$0811] and (a note)."
    sem = {"r:$0810": {"header": text, "comments": {"$0811": text}}}
    p = prose.read(sem)
    assert p.inline == {0x0811: "Like a turbo loader, see and (a note)."}
    assert "kb:" not in p.headers[0x0810]


def test_names_no_line_uses_are_counted_apart(tmp_path: Path) -> None:
    ws = _copy(run("cold_io"), tmp_path)
    facts = Facts.load(ws)
    main_file = ws.root / "src" / "program.asm"
    filler = facts.labels()[0xD000]  # (bytes beneath the chips: no line names them)
    source = main_file.read_text()
    assert f"{filler}:" not in source  # the renderer prints no label nothing uses
    assert "unused" not in lint.tool_names(ws.root, facts)
    main_file.write_text(source + f"{filler}:\n")
    before = lint.tool_names(ws.root, facts)
    main_file.write_text(source + f"{filler}:\n    .word {filler}\n")
    after = lint.tool_names(ws.root, facts)
    assert before["unused"] == 1 and "unused" not in after
    assert sum(before.values()) == sum(after.values())

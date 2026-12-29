"""`rc64 set`: one checked write path, stamped with the facts, guarded by
the naming validator, the comment linter and a lock."""

from __future__ import annotations

import json
import multiprocessing
import shutil
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64.analyze.util import hx
from rc64.cli import main
from rc64.semantics import lint, lock, setter
from rc64.semantics.naming import Refused
from rc64.store.workspace import Workspace

pytestmark = needs_kickass


def _ws(r: Ran, tmp_path: Path) -> Workspace:
    shutil.copytree(r.ws.root, tmp_path / "ws")
    return Workspace(tmp_path / "ws")


def _sem(ws: Workspace) -> dict[str, Any]:
    return json.loads(ws.semantics_path.read_text())  # type: ignore[no-any-return]


def _refused(ws: Workspace, *args: Any) -> str:
    before = ws.semantics_path.read_text()
    with pytest.raises(Refused) as exc:
        setter.apply(ws, *args)
    assert ws.semantics_path.read_text() == before  # a refusal leaves the file alone
    return exc.value.code


def test_set_and_delete_a_label(tmp_path: Path) -> None:
    r = run("calls_three")
    ws = _ws(r, tmp_path)
    key = f"r:{hx(r.sym('a1'))}"
    setter.apply(ws, "label", key, "flash_border")
    sem = _sem(ws)
    assert sem["_version"] == 2 and sem[key]["label"] == "flash_border"
    wf = sem[key]["written_for"]
    assert wf["entry"] == hx(r.sym("a1")) and len(wf["blocks"]) == 12 and len(wf["facts"]) == 12
    setter.apply(ws, "purpose", key, "flashes the border")
    setter.apply(ws, "label", key, None)
    assert "label" not in _sem(ws)[key] and _sem(ws)[key]["purpose"] == "flashes the border"
    setter.apply(ws, "purpose", key, None)
    assert key not in _sem(ws)


def test_first_write_upgrades_and_keeps_earlier_records(tmp_path: Path) -> None:
    r = run("calls_three")
    ws = _ws(r, tmp_path)
    ws.semantics_path.write_text(json.dumps({"l:$4000": {"label": "named_address"}}))
    setter.apply(ws, "purpose", f"r:{hx(r.sym('a2'))}", "flashes the screen")
    sem = _sem(ws)
    assert sem["_version"] == 2 and sem["l:$4000"] == {"label": "named_address"}


def test_unknown_id_and_tool_fields_are_refused(tmp_path: Path) -> None:
    r = run("calls_three")
    ws = _ws(r, tmp_path)
    key = f"r:{hx(r.sym('a1'))}"
    assert _refused(ws, "purpose", "d:$1234", "x") == "unknown_id"
    assert _refused(ws, "status", key, "verified") == "tool_field"
    assert _refused(ws, "produced_by", key, "me") == "tool_field"
    assert _refused(ws, "colour", key, "red") == "unknown_field"
    setter.apply(ws, "status", key, "reviewed")
    assert _sem(ws)[key]["status"] == "reviewed"


def test_object_stamp_and_confirm(tmp_path: Path) -> None:
    r = run("calls_three")
    ws = _ws(r, tmp_path)
    obj = r.obj(0x0801)
    setter.apply(ws, "label", obj.id, "data__basic_stub_line")
    wf = _sem(ws)[obj.id]["written_for"]
    assert (wf["class"], wf["end"], wf["kind"]) == ("data", obj.data["end"], obj.data["kind"])
    sem = _sem(ws)
    sem[obj.id]["written_for"] = {"class": "data", "end": "$0803", "kind": "table"}
    ws.semantics_path.write_text(json.dumps(sem))
    setter.apply(ws, "confirm", obj.id, None)
    after = _sem(ws)[obj.id]
    assert after["written_for"]["end"] == obj.data["end"]
    assert after["label"] == "data__basic_stub_line"


def test_structured_fields_take_json(tmp_path: Path) -> None:
    r = run("calls_three")
    ws = _ws(r, tmp_path)
    key = f"r:{hx(r.sym('a1'))}"
    setter.apply(ws, "open_questions", key, '["why twice?"]')
    assert _sem(ws)[key]["open_questions"] == ["why twice?"]
    assert _refused(ws, "open_questions", key, "not json") == "bad_json"


def test_comment_keys_are_instruction_starts_in_the_routine(tmp_path: Path) -> None:
    r = run("calls_three")
    ws = _ws(r, tmp_path)
    a1 = r.sym("a1")
    key = f"r:{hx(a1)}"
    setter.apply(ws, "comment", key, "border shows the frame count", hx(a1))
    assert _sem(ws)[key]["comments"] == {hx(a1): "border shows the frame count"}
    assert _refused(ws, "comment", key, "x y", hx(a1 + 1)) == "not_instruction_start"
    assert _refused(ws, "comment", key, "x y", hx(r.sym("a2"))) == "not_instruction_start"
    setter.apply(ws, "comment", key, None, hx(a1))
    assert key not in _sem(ws)


@pytest.mark.parametrize(
    ("text", "at", "rule"),
    [
        ("load the counter", "a1", "mechanical_verb"),
        ("stores the frame count", "a1", "mechanical_verb"),
        ("back to the caller", "a1_rts", "trivial_instruction"),
        ("inc $d020", "a1", "restates_instruction"),
        ("jumps to $C000 when done", "a1", "raw_address"),
    ],
)
def test_comment_linter_rules(tmp_path: Path, text: str, at: str, rule: str) -> None:
    r = run("calls_three")
    ws = _ws(r, tmp_path)
    a1 = r.sym("a1")
    addr = a1 + 3 if at == "a1_rts" else a1
    assert _refused(ws, "comment", f"r:{hx(a1)}", text, hx(addr)) == rule


def test_hardware_register_in_a_comment_is_allowed(tmp_path: Path) -> None:
    r = run("calls_three")
    ws = _ws(r, tmp_path)
    a1 = r.sym("a1")
    setter.apply(ws, "comment", f"r:{hx(a1)}", "the border ($D020) is the progress bar", hx(a1))


def test_header_rules(tmp_path: Path) -> None:
    r = run("calls_three")
    ws = _ws(r, tmp_path)
    key = f"r:{hx(r.sym('a1'))}"
    assert _refused(ws, "header", key, "// flash") == "header_slashes"
    assert _refused(ws, "header", key, "called from $C000") == "raw_address"
    setter.apply(ws, "header", key, "runs at raster line $00F8 of every frame")


@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("1st", "bad_identifier"),
        ("lda", "mnemonic_collision"),
        ("byte", "keyword_collision"),
        ("flash_c0de", "address_suffix"),
        ("extcol", "duplicate_name"),
    ],
)
def test_naming_rules(tmp_path: Path, name: str, code: str) -> None:
    r = run("calls_three")
    ws = _ws(r, tmp_path)
    assert _refused(ws, "label", f"r:{hx(r.sym('a1'))}", name) == code


def test_own_address_suffix_and_hex_words_are_fine(tmp_path: Path) -> None:
    r = run("calls_three")
    ws = _ws(r, tmp_path)
    a1, a2 = r.sym("a1"), r.sym("a2")
    setter.apply(ws, "label", f"r:{hx(a1)}", f"flash_{a1:04x}")
    setter.apply(ws, "label", f"r:{hx(a2)}", "draw_face")  # `face` is a word, not an address
    assert _refused(ws, "label", f"r:{hx(r.sym('a3'))}", "DRAW_FACE") == "duplicate_name"


def test_cnt_prefix_needs_a_counting_write(tmp_path: Path) -> None:
    r = run("inc_not_read")
    ws = _ws(r, tmp_path)
    setter.apply(ws, "label", f"v:{hx(r.sym('cell'))}", "cnt__frames")
    assert _refused(ws, "label", f"v:{hx(r.sym('other'))}", "cnt__moves") == "prefix_unsupported"
    r2 = run("counter_many_callers")
    ws2 = _ws(r2, tmp_path / "b")
    assert _refused(ws2, "label", "v:$0400", "cnt__calls") == "prefix_unsupported"


def test_ptr_flag_and_fn_affixes(tmp_path: Path) -> None:
    r = run("vector_two_writers")
    ws = _ws(r, tmp_path)
    cell = next(x for x in r.of("xref") if x.data["mn"] == "jmp" and x.data["mode"] == "ind")
    key = f"v:{cell.data['base']}"
    setter.apply(ws, "label", key, "ptr__handler_fn")
    # house style: `_fn` goes with `ptr__`, and a cell takes a role prefix
    assert _refused(ws, "label", key, "temp__handler_fn") == "suffix_needs_prefix"
    # `data__` only where no closer prefix fits: the profile's one shape is `pointer`
    assert _refused(ws, "label", key, "data__handler") == "prefix_unsupported"
    assert _refused(ws, "label", key, "handler") == "missing_prefix"
    # the cell's profile has the `pointer` shape (a jump vector is a pointer pair), so `ptr__`
    # stands on it; it is tested by no instruction, so `flag__` does not
    setter.apply(ws, "label", key, "ptr__handler")
    assert _refused(ws, "label", key, "flag__handler") == "prefix_unsupported"
    assert _refused(ws, "label", key, "idx__handler") == "prefix_unsupported"


def test_layout_must_sum_to_the_extent() -> None:
    lint.layout([{"bytes": 54, "repeat": 285, "label": "icon"}], 285 * 54)
    with pytest.raises(Refused) as exc:
        lint.layout([{"bytes": 54, "repeat": 286}], 285 * 54)
    assert (
        exc.value.code == "layout_sum" and "15444" in str(exc.value) and "15390" in str(exc.value)
    )
    with pytest.raises(Refused) as exc:
        lint.layout([{"bytes": 1, "label": "a"}, {"bytes": 1, "label": "A"}], 2)
    assert exc.value.code == "layout_label"


def test_layout_through_the_setter(tmp_path: Path) -> None:
    r = run("calls_three")
    ws = _ws(r, tmp_path)
    obj = r.obj(0x0801)
    n = int(obj.data["end"][1:], 16) - 0x0801
    setter.apply(ws, "layout", obj.id, json.dumps([{"bytes": n, "label": "stub"}]))
    assert _refused(ws, "layout", obj.id, json.dumps([{"bytes": n + 1}])) == "layout_sum"


def _write(root: str, key: str, field: str, value: str) -> None:
    setter.apply(Workspace(Path(root)), field, key, value)


def test_two_writers_both_land(tmp_path: Path) -> None:
    r = run("calls_three")
    ws = _ws(r, tmp_path)
    k1, k2 = f"r:{hx(r.sym('a1'))}", f"r:{hx(r.sym('a2'))}"
    ctx = multiprocessing.get_context("fork")
    ps = [
        ctx.Process(target=_write, args=(str(ws.root), k1, "purpose", "one")),
        ctx.Process(target=_write, args=(str(ws.root), k2, "purpose", "two")),
    ]
    for p in ps:
        p.start()
    for p in ps:
        p.join()
    sem = _sem(ws)
    assert sem[k1]["purpose"] == "one" and sem[k2]["purpose"] == "two"


def test_a_held_lock_times_out_and_leaves_the_file(tmp_path: Path) -> None:
    r = run("calls_three")
    ws = _ws(r, tmp_path)
    before = ws.semantics_path.read_text()
    with lock.locked(ws), pytest.raises(lock.LockTimeout), lock.locked(ws, timeout=0.2):
        pass
    assert ws.semantics_path.read_text() == before


def test_cli_set_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    r = run("calls_three")
    ws = _ws(r, tmp_path)
    key = f"r:{hx(r.sym('a1'))}"
    w = ["-w", str(ws.root)]
    assert main(["set", "label", key, "flash_border", *w]) == 0
    assert main(["set", "label", key, "lda", *w]) == 1
    assert "mnemonic_collision" in capsys.readouterr().err
    assert main(["set", "label", key, *w]) == 2
    assert main(["set", "comment", key, hx(r.sym("a1")), "border is the progress bar", *w]) == 0
    assert main(["set", "confirm", key, *w]) == 0
    assert main(["set", "label", key, "null", *w]) == 0
    assert "label" not in _sem(ws)[key]

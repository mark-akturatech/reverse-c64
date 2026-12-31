"""The variable pass: groups, packet, answer checks, records with versions,
game variables in the findings log, recording and replay, and web names rendered as `.label`
aliases, on the test program `lives_game` (a lives counter, a score, a scratch zero-page cell in
two routines and a cell two routines share). Answers are synthetic: no model is called."""

from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64.ai import var_check, var_groups, var_packet, var_write
from rc64.cli import main
from rc64.facts import Facts
from rc64.semantics import setter
from rc64.store.workspace import Workspace

pytestmark = needs_kickass


def _ran() -> Ran:
    r = run("lives_game")
    assert r.gate == "PASS"
    return r


def _copy(r: Ran, tmp: Path, name: str = "wombatprog") -> Workspace:
    dest = tmp / name
    shutil.copytree(r.ws.root, dest)
    return Workspace(dest)


def _a(r: Ran, sym: str, off: int = 0) -> str:
    return f"${r.sym(sym) + off:04X}"


def _rid(r: Ran, sym: str) -> str:
    return f"r:{_a(r, sym)}"


def lives_answer(r: Ran) -> dict[str, Any]:
    gid = f"cell:{_a(r, 'lives')}"
    return {
        "cells": [{"cell": _a(r, "lives"), "label": "cnt__lives", "purpose": "Lives left.",
                   "game_variable": {"role": "lives", "text": "Starts at 3; 0 ends the game."},
                   "cites": [f"cell_profile:{_a(r, 'lives')}"]}],
        "open_questions": [], "findings": [],
    } if gid else {}  # fmt: skip


def scratch_answer() -> dict[str, Any]:
    return {
        "cells": [{"cell": "$00FB", "label": "temp__digit", "purpose": "Scratch for a digit.",
                   "webs": [{"web": 1, "label": "temp__lives_digit", "purpose": "Lives digit."},
                            {"web": 2, "label": "temp__score_digit", "purpose": "Score digit."}],
                   "cites": ["cell_profile:$00FB"]}],
        "open_questions": [], "findings": [],
    }  # fmt: skip


def test_groups() -> None:
    r = _ran()
    gs = {g.gid: g for g in var_groups.groups(Facts.load(r.ws))}
    assert f"cell:{_a(r, 'lives')}" in gs and "cell:$00FB" in gs
    # cells used by exactly the same routines are one group (the score routine's two screen cells)
    assert any(len(g.cells) > 1 for g in gs.values())
    m = var_groups.group_of(Facts.load(r.ws), _a(r, "lives"))
    assert m.cells == (r.sym("lives"),)


def test_packet_same_on_copies(tmp_path: Path) -> None:
    r = _ran()
    a, b = _copy(r, tmp_path, "quollone"), _copy(r, tmp_path, "quolltwo")
    ta = var_packet.build(a, Facts.load(a), "cell:$00FB")
    tb = var_packet.build(b, Facts.load(b), "cell:$00FB")
    assert ta == tb and var_packet.key(ta) == var_packet.key(tb)
    assert "quoll" not in ta and "web 2 (local)" in ta and "> " in ta


def test_checks(tmp_path: Path) -> None:
    r = _ran()
    ws = _copy(r, tmp_path)
    f = Facts.load(ws)
    assert var_check.check(scratch_answer(), f, ws, "cell:$00FB") == []
    bad = scratch_answer()
    bad["cells"][0]["webs"].pop()
    assert [x.code for x in var_check.check(bad, f, ws, "cell:$00FB")] == ["webs_missing"]
    gid = f"cell:{_a(r, 'lives')}"
    good = lives_answer(r)
    assert var_check.check(good, f, ws, gid) == []
    wrong = copy.deepcopy(good)
    wrong["cells"][0]["label"] = "flag__is_alive"
    assert "prefix_unsupported" in [x.code for x in var_check.check(wrong, f, ws, gid)]
    web = copy.deepcopy(good)
    web["cells"][0]["webs"] = [{"web": 1, "label": "x", "purpose": "y"}]
    assert [x.code for x in var_check.check(web, f, ws, gid)] == ["webs_not_separate"]
    missing = copy.deepcopy(good)
    missing["cells"] = []
    assert [x.code for x in var_check.check(missing, f, ws, gid)] == ["missing_cell"]
    nocite = copy.deepcopy(good)
    nocite["cells"][0]["cites"] = [_rid(r, "start")]
    assert [x.code for x in var_check.check(nocite, f, ws, gid)] == ["no_cite"]


def test_write_versions_and_game_variable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    r = _ran()
    ws = _copy(r, tmp_path)
    gid = f"cell:{_a(r, 'lives')}"
    key = f"v:{_a(r, 'lives')}"
    got = var_write.write(ws, lives_answer(r), "sha256:" + "1" * 64, Facts.load(ws), gid)
    assert not got["unchanged"] and got["game_variables"] == 1
    again = copy.deepcopy(lives_answer(r))
    again["cells"][0]["label"] = "cnt__lives_left"
    var_write.write(ws, again, "sha256:" + "2" * 64, Facts.load(ws), gid)
    rec = ws.semantics()[key]
    assert rec["label"] == "cnt__lives_left" and rec["ai"]["version"] == 2
    assert rec["ai"]["history"][-1]["label"] == "cnt__lives"
    with pytest.raises(var_write.VariableError) as e:  # back to an earlier name, no new cite
        var_write.write(ws, lives_answer(r), "sha256:" + "3" * 64, Facts.load(ws), gid)
    assert e.value.findings[0].code == "flip_back"
    # the same answer carried, or stored for a packet that came back: today's name stays, and the
    # answer counts as written
    came = {"from": "sha256:" + "1" * 64, "decision": "carry"}
    how: list[tuple[str, dict[str, Any]]] = [
        ("3", {"carried": came}),
        ("1", {}),
        ("4", {"stored": True}),
    ]
    for n, more in how:
        k = "sha256:" + n * 64
        var_write.write(ws, lives_answer(r), k, Facts.load(ws), gid, **more)
        assert ws.semantics()[key]["label"] == "cnt__lives_left"
        assert var_write.write(ws, lives_answer(r), k, Facts.load(ws), gid)["unchanged"]
    assert main(["ai", "variables", "show", "--game", str(ws.root)]) == 0
    assert "lives" in capsys.readouterr().out


def test_a_name_a_routine_gave_the_cell_first_can_come_back(tmp_path: Path) -> None:
    # a routine's answer names the cell (no version, no evidence), the variable pass renames it,
    # and its next answer agrees with the routine's: no version of this pass had that name
    r = _ran()
    ws = _copy(r, tmp_path)
    gid, key = f"cell:{_a(r, 'lives')}", f"v:{_a(r, 'lives')}"
    setter.apply(ws, "label", key, "cnt__planes_left")
    for n, name in ((1, "cnt__lives"), (2, "cnt__planes_left")):
        a = copy.deepcopy(lives_answer(r))
        a["cells"][0]["label"] = name
        var_write.write(ws, a, "sha256:" + str(n) * 64, Facts.load(ws), gid)
    assert ws.semantics()[key]["label"] == "cnt__planes_left"


def test_record_and_replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = _ran()
    ws = _copy(r, tmp_path)
    ans = tmp_path / "a.json"
    ans.write_text(json.dumps(scratch_answer()))
    store = tmp_path / "store.jsonl"
    args = ["--store", str(store)]
    assert main(["ai", "variables", "record", "cell:$00FB", str(ws.root), "--answer", str(ans),
                 *args]) == 0  # fmt: skip
    rec = json.loads(store.read_text().splitlines()[-1])
    assert rec["actions"] == [["ai", "variables", "write", "cell:$00FB"]]
    fresh = _copy(r, tmp_path, "fresh")
    monkeypatch.setenv("RC64_AI_MODE", "replay")
    assert main(["ai", "variables", "write", "cell:$00FB", str(fresh.root), *args]) == 0
    assert fresh.semantics()["v:$00FB"]["label"] == "temp__digit"
    assert main(["ai", "variables", "write", f"cell:{_a(r, 'lives')}", str(fresh.root),
                 *args]) == 11  # fmt: skip


def test_web_names_render(tmp_path: Path) -> None:
    r = _ran()
    ws = _copy(r, tmp_path)
    var_write.write(ws, scratch_answer(), "sha256:" + "4" * 64, Facts.load(ws), "cell:$00FB")
    shared = var_groups.group_of(Facts.load(ws), _a(r, "shared"))
    uses = {
        "cells": [
            {"cell": f"${c:04X}", "label": f"cnt__shared_{i}", "purpose": "Shared.",
             "uses": ["the lives drawer steps it", "the score drawer shows it"],
             "cites": [f"cell_profile:${c:04X}"]}
            for i, c in enumerate(shared.cells)
        ],
        "open_questions": [], "findings": [],
    }  # fmt: skip
    assert var_check.check(uses, Facts.load(ws), ws, shared.gid) == []
    var_write.write(ws, uses, "sha256:" + "5" * 64, Facts.load(ws), shared.gid)
    assert main(["analyze", str(ws.root)]) == 0
    assert main(["build", str(ws.root)]) == 0
    assert main(["verify", str(ws.root)]) == 0
    var = (ws.root / "src" / "variables.asm").read_text()
    assert ".label temp__lives_digit = $FB" in var and ".label temp__score_digit = $FB" in var
    body = "\n".join(p.read_text() for p in (ws.root / "src").glob("*.asm"))
    assert "sta temp__lives_digit" in body and "lda temp__score_digit" in body
    assert "// Shared: every use of this cell." in body


def test_variable_batches(tmp_path: Path) -> None:
    """`rc64 ai batch run --pass variables`: groups left until each answer is written; nothing
    left settles with no session (ai-batches)."""
    from rc64.ai import batch, plan

    r = _ran()
    ws = _copy(r, tmp_path)
    cfg = plan.load_tiers(None)
    st = batch.variable_status(ws, cfg, None, {"cell:$00FB"})
    assert [x["subject"] for x in st["left"]] == ["cell:$00FB"] and not st["fixpoint"]
    text = batch.prompt(ws, ["cell:$00FB"], "t", None, None, "variables")
    assert text.startswith(f"/re-variables {ws.root} cell:$00FB")
    f = Facts.load(ws)
    var_write.write(ws, scratch_answer(), var_packet.key(var_packet.build(ws, f, "cell:$00FB")),
                    f, "cell:$00FB")  # fmt: skip
    st = batch.variable_status(ws, cfg, None, {"cell:$00FB"})
    assert st["left"] == [] and st["fixpoint"]

    def never(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("no session when nothing is left")

    o = batch.Options(only={"cell:$00FB"}, pass_="variables", run="t")
    assert batch.run(ws, o, runner=never, say=lambda _s: None) == (0, batch.SETTLED)


def test_operand_bytes_are_not_variables() -> None:
    """A patched operand byte is named by its instruction's `smc__` label, never as a variable:
    the source cannot define a label inside an instruction (a4-medium's `$0AEA` broke a build)."""
    from rc64.semantics import naming
    from rc64.semantics.naming import Refused

    r = run("counted_operand")
    f = Facts.load(r.ws)
    cell = r.sym("ctr") + 1
    assert naming.inside_instruction(f, cell) == r.sym("ctr")
    assert all(cell not in g.cells for g in var_groups.groups(f))
    with pytest.raises(Refused) as e:
        naming.check("cnt__sweeps", f"v:${cell:04X}", f, {})
    assert e.value.code == "inside_instruction"


def _recorded(ws: Workspace, tmp: Path, what: str, gid: str, answer: dict[str, Any]) -> None:
    """The answer recorded in the workspace's own store (its task done), not written."""
    ans = tmp / f"{what}.json"
    ans.write_text(json.dumps(answer))
    assert main(["ai", what, "record", gid, str(ws.root), "--answer", str(ans)]) == 0


def test_a_recorded_answer_not_written_is_left_to_write(tmp_path: Path) -> None:
    """A stop between record and write never ends as given up and settled."""
    from rc64.ai import batch, plan

    ws = _copy(_ran(), tmp_path)
    _recorded(ws, tmp_path, "variables", "cell:$00FB", scratch_answer())
    cfg = plan.load_tiers(None)
    # (writing costs no call: the models allowed do not matter)
    st = batch.variable_status(ws, cfg, {"none"}, {"cell:$00FB"})
    assert st["left"] == [{"subject": "cell:$00FB", "write_only": True}]
    assert st["given_up"] == [] and not st["fixpoint"] and st["order"] == ["cell:$00FB"]
    assert "cell:$00FB(write only)" in " ".join(batch.status_text(st))


def test_a_namers_answer_left_by_a_limit_is_found(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The answer file names the group's cells, all of them and no other."""
    ws = _copy(_ran(), tmp_path)
    capsys.readouterr()

    def packet() -> dict[str, Any]:
        assert main(["ai", "variables", "packet", "cell:$00FB", str(ws.root), "--json"]) == 0
        out: dict[str, Any] = json.loads(capsys.readouterr().out)
        return out

    info = packet()
    assert info["pending_answer"] is None
    f = Path(info["answer_file"])
    f.write_text(json.dumps(scratch_answer()))
    assert packet()["pending_answer"] == str(f)
    other = scratch_answer()
    other["cells"][0]["cell"] = "$00FC"
    f.write_text(json.dumps(other))
    assert packet()["pending_answer"] is None

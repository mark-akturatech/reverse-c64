"""`semantics_migration`: each case is made by writing a record through
the setter against one analysis, then analysing again with a proposal or a directive that moves
the facts. The pass writes a `semantic_status`, never semantics.json; `labels` follow it."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest

from conftest import DATA, needs_kickass
from programs import Ran, rerun, run
from rc64.analyze.util import hx
from rc64.cli import main
from rc64.semantics import setter
from rc64.store.workspace import Workspace

pytestmark = needs_kickass


def _moved(
    name: str,
    tmp_path: Path,
    names: dict[str, str],
    proposals: list[dict[str, Any]] | None = None,
    directives: dict[str, Any] | None = None,
) -> tuple[Ran, Ran, dict[str, Any]]:
    """Label objects (`{label}` -> name) in a copy of the workspace, then analyse it again."""
    from programs import _fill  # noqa: PLC0415

    base = run(name)
    shutil.copytree(base.ws.root, tmp_path / "ws")
    ws = Workspace(tmp_path / "ws")
    for key, label in names.items():
        setter.apply(ws, "label", _fill(key, base.symbols), label)
    before = ws.semantics_path.read_bytes()
    r = rerun(base, proposals, directives, root=tmp_path)
    assert r.gate == "PASS" and r.res.converged
    if proposals is None:
        assert ws.semantics_path.read_bytes() == before  # the analysis leaves the file alone
    status = {s.data["key"]: s for s in r.of("semantic_status")}
    assert set(status) == {_fill(k, base.symbols) for k in names}
    assert all(s.authority == "derived" for s in status.values())
    return base, r, {k: s.data for k, s in status.items()}


def _label(r: Ran, addr: int) -> tuple[str, str]:
    lab = r.get(f"label:{hx(addr)}")
    assert lab is not None
    return lab.data["name"], lab.data["tier"]


CODE = [{"command": "code", "addr": "{orphan}", "evidence": ["ins:{br}"]}]


def test_refinement_only_is_current(tmp_path: Path) -> None:
    base, r, st = _moved("proposal_guards", tmp_path, {"d:{text}": "txt__greeting"}, CODE)
    key = f"d:{hx(base.sym('text'))}"
    assert st[key] == {"key": key, "status": "current", "follows": key}
    assert _label(r, base.sym("text")) == ("txt__greeting", "human")


def test_kind_changed_is_stale_and_keeps_its_name(tmp_path: Path) -> None:
    props = [
        {"command": "kind", "addr": "{text}", "args": {"kind": "text"}, "evidence": ["xref:{lt}"]}
    ]
    base, r, st = _moved("proposal_guards", tmp_path, {"d:{text}": "txt__greeting"}, props)
    s = st[f"d:{hx(base.sym('text'))}"]
    assert (s["status"], s["reason"], s["detail"]) == (
        "stale",
        "kind_changed",
        "screen_text -> text",
    )
    assert s["follows"] == s["key"] and s["last"]["kind"] == "screen_text"
    assert _label(r, base.sym("text")) == ("txt__greeting", "human")


def test_end_changed_is_stale(tmp_path: Path) -> None:
    props = [
        {"command": "extent", "addr": "$0842", "args": {"end": "$0880"},
         "evidence": ["cand:padding:$0855"]}
    ]  # fmt: skip
    _, r, st = _moved("detectors", tmp_path, {"d:$0842": "txt__press_fire"}, props)
    s = st["d:$0842"]
    assert (s["status"], s["reason"], s["detail"]) == ("stale", "end_changed", "$0856 -> $0880")
    assert _label(r, 0x0842) == ("txt__press_fire", "human")


def test_split_is_stale_and_lists_the_new_piece(tmp_path: Path) -> None:
    props = [
        {"command": "split", "addr": "$2000", "args": {"at": "$2100"},
         "evidence": ["cand:sprites:$2000"]}
    ]  # fmt: skip
    _, r, st = _moved("detectors", tmp_path, {"d:$2000": "data__font"}, props)
    s = st["d:$2000"]
    assert (s["status"], s["reason"]) == ("stale", "split")
    assert s["new_pieces"] == ["d:$2100"] and s["follows"] == "d:$2000"
    assert _label(r, 0x2000) == ("data__font", "human")
    assert _label(r, 0x2100)[1] != "human"


MERGE = [
    {"command": "merge", "addr": "{tbl}", "other": "{tbl+4}",
     "evidence": ["acc:{tbl}:counter:{tbl+8}"]}
]  # fmt: skip


def test_merged_away_is_absorbed_and_does_not_rename_the_survivor(tmp_path: Path) -> None:
    names = {"d:{tbl}": "data__speeds", "d:{tbl+4}": "data__speeds_high"}
    base, r, st = _moved("proposal_merge", tmp_path, names, MERGE)
    t = base.sym("tbl")
    gone = st[f"d:{hx(t + 4)}"]
    assert (gone["status"], gone["reason"], gone["follows"]) == ("absorbed", "merged", f"d:{hx(t)}")
    assert st[f"d:{hx(t)}"]["reason"] == "end_changed"  # its own record, still attached
    assert _label(r, t) == ("data__speeds", "human")
    assert r.get(f"label:{hx(t + 4)}") is None or _label(r, t + 4)[1] != "human"


def test_start_moved_is_stale_and_the_name_stays_with_its_bytes(tmp_path: Path) -> None:
    base, r, st = _moved("proposal_merge", tmp_path, {"d:{tbl+4}": "data__notes"}, MERGE)
    t = base.sym("tbl")
    s = st[f"d:{hx(t + 4)}"]
    assert (s["status"], s["reason"], s["follows"]) == ("stale", "start_moved", f"d:{hx(t)}")
    assert _label(r, t + 4) == ("data__notes", "human")
    assert _label(r, t)[1] != "human"


def test_now_code_is_orphaned_and_its_name_is_dropped(tmp_path: Path) -> None:
    base, r, st = _moved("proposal_guards", tmp_path, {"u:{orphan}": "data__mystery_bytes"}, CODE)
    o = base.sym("orphan")
    s = st[f"u:{hx(o)}"]
    assert (s["status"], s["reason"]) == ("orphaned", "now_code")
    assert s["was"] == f"{hx(o)}-{hx(base.sym('skip'))}" and "follows" not in s
    assert _label(r, o)[1] == "auto"
    assert "data__mystery_bytes" not in {x.data["name"] for x in r.of("label")}


def test_routine_whose_blocks_changed_is_stale(tmp_path: Path) -> None:
    props = [{"command": "no-return", "routine": "{bail}", "evidence": ["ins:{drop}"]}]
    names = {"r:{start}": "main_entry", "r:{bail}": "bail_out"}
    base, r, st = _moved("proposal_noreturn", tmp_path, names, props)
    s = st[f"r:{hx(base.sym('start'))}"]
    assert (s["status"], s["reason"]) == ("stale", "blocks_changed")
    assert st[f"r:{hx(base.sym('bail'))}"]["status"] == "current"
    assert _label(r, base.sym("start")) == ("main_entry", "human")


def test_a_record_without_a_stamp_is_unstamped_and_still_names(tmp_path: Path) -> None:
    base = run("proposal_guards")
    text = base.sym("text")
    sem = {f"d:{hx(text)}": {"label": "txt__greeting"}, "d:$7777": {"label": "nowhere"}}
    r = rerun(base, semantics=sem)
    st = {s.data["key"]: s.data for s in r.of("semantic_status")}
    assert st[f"d:{hx(text)}"] == {
        "key": f"d:{hx(text)}", "status": "unstamped", "follows": f"d:{hx(text)}"
    }  # fmt: skip
    assert st["d:$7777"] == {"key": "d:$7777", "status": "unstamped"}
    assert _label(r, text) == ("txt__greeting", "human")


def test_no_semantics_writes_no_status() -> None:
    assert not run("proposal_guards").of("semantic_status")
    r = rerun(run("proposal_guards"), CODE)
    assert not r.of("semantic_status")  # proposals are not records


# ---- rc64 status and rc64 review ----------------------------------------------------------------


def _golden(name: str, text: str, tmp_path: Path, r: Ran) -> None:
    text = text.replace(str(tmp_path), "<tmp>")
    path = DATA / "golden" / name
    if not path.is_file():  # pragma: no cover (first run writes the golden)
        path.write_text(text)
    assert text == path.read_text()


def test_status_and_review_after_the_facts_moved(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    props: list[dict[str, Any]] = [
        {"command": "kind", "addr": "{text}", "args": {"kind": "text"},
         "evidence": ["xref:{lt}"], "author": "t"},
        {"command": "code", "addr": "{orphan}", "evidence": ["ins:{br}"], "author": "t"},
        {"command": "code", "addr": "{start+1}", "evidence": ["ins:{start}"], "author": "t"},
        {"command": "cell", "cell": "{vec}", "author": "t", "args": {"role": "state"},
         "evidence": ["xref:{cm}"]},
    ]  # fmt: skip
    names = {
        "d:{text}": "txt__greeting",
        "u:{orphan}": "data__mystery_bytes",
        "r:{sub}": "read_first",
    }
    base, r, _ = _moved("proposal_guards", tmp_path, names, props)
    w = str(tmp_path / "ws")
    assert main(["status", w]) == 0
    out = capsys.readouterr().out
    assert "semantics: current 1, stale 1, orphaned 1" in out
    assert "proposals: accepted 2 (beaten 0), refused 1, deferred 1" in out
    assert main(["review", w]) == 0
    text = capsys.readouterr().out
    assert f"d:{hx(base.sym('text'))} stale kind_changed (screen_text -> text)" in text
    _golden("proposal_guards.review", text, tmp_path, r)
    assert main(["review", w, "--json"]) == 0
    import json  # noqa: PLC0415

    found = json.loads(capsys.readouterr().out)
    assert [x["status"] for x in found["records"]] == ["orphaned", "stale"]
    assert [x["reason"] for x in found["refused"]] == ["not_instruction_start"]
    assert [x["reason"] for x in found["deferred"]] == ["no_consumer"]


def test_nothing_to_review(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _moved("proposal_guards", tmp_path, {"d:{text}": "txt__greeting"}, CODE)
    assert main(["review", str(tmp_path / "ws")]) == 0
    assert capsys.readouterr().out.strip() == "nothing to review"
    assert main(["status", str(tmp_path / "ws")]) == 0
    out = capsys.readouterr().out
    assert "semantics: current 1\n" in out and "proposals: accepted 1 (beaten 0)\n" in out

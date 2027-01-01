"""`l:` code labels through `rc64 set`, `smc__` argument labels and
annotation addresses as labels in the source, on tests/data/programs/
style_smc.asm."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from conftest import needs_kickass  # noqa: E402
from programs import run  # noqa: E402
from rc64 import pipeline  # noqa: E402
from rc64.ai import code_labels  # noqa: E402
from rc64.analyze.util import hx  # noqa: E402
from rc64.cli import main  # noqa: E402
from rc64.facts import Facts  # noqa: E402
from rc64.semantics import setter  # noqa: E402
from rc64.semantics.naming import Refused  # noqa: E402
from rc64.store.workspace import Workspace  # noqa: E402

pytestmark = needs_kickass


def _ws(tmp_path: Path) -> tuple[Workspace, dict[str, int]]:
    r = run("style_smc")
    shutil.copytree(r.ws.root, tmp_path / "ws")
    return Workspace(tmp_path / "ws"), r.symbols


def _refused(ws: Workspace, *args: Any) -> str:
    with pytest.raises(Refused) as exc:
        setter.apply(ws, *args)
    return exc.value.code


def _source(ws: Workspace) -> str:
    return (ws.root / "src" / "program.asm").read_text()


def test_annotation_names_the_writer_by_label(tmp_path: Path) -> None:
    ws, sym = _ws(tmp_path)
    # the writer `inc loop+1` has no label: it is named from the label before it
    assert "operand patched by lbl_" in _source(ws)
    assert f"patched by {hx(sym['loop'] + 5)}" not in _source(ws)


def test_code_label_and_argument_label(tmp_path: Path) -> None:
    ws, sym = _ws(tmp_path)
    loop, start = sym["loop"], sym["start"]
    assert _refused(ws, "label", f"l:{hx(start)}", "x") == "not_code_label"  # a routine entry
    assert _refused(ws, "label", f"l:{hx(loop + 2)}", "smc__x") == "prefix_unsupported"
    assert _refused(ws, "label", f"l:{hx(loop + 1)}", "fill_value") == "smc_prefix"
    assert _refused(ws, "label", f"l:{hx(loop)}", "temp__loop") == "code_prefix"
    assert _refused(ws, "purpose", f"l:{hx(loop)}", "x") == "label_only"
    before = ws.semantics_path.read_text() if ws.semantics_path.is_file() else ""
    setter.apply(ws, "label", f"l:{hx(loop)}", "fill_loop", check=True)
    after = ws.semantics_path.read_text() if ws.semantics_path.is_file() else ""
    assert before == after  # --check writes nothing
    setter.apply(ws, "label", f"l:{hx(loop)}", "fill_loop")
    setter.apply(ws, "label", f"l:{hx(loop + 1)}", "smc__fill_value")
    sem = json.loads(ws.semantics_path.read_text())
    assert sem[f"l:{hx(loop)}"]["written_for"]["code_label"] == hx(loop)
    pipeline.analyze(ws)
    pipeline.build(ws)
    assert pipeline.verify_workspace(ws).result.status.name == "PASS"
    src = _source(ws)
    assert "fill_loop:" in src and "lda smc__fill_value: #$00" in src
    assert "inc smc__fill_value" in src
    assert "operand patched by fill_loop" in src, [ln for ln in src.splitlines() if "patched" in ln]
    status = {
        r.data["key"]: r.data["status"] for r in pipeline.analyze(ws).view.of("semantic_status")
    }
    assert status[f"l:{hx(loop)}"] == "current" and status[f"l:{hx(loop + 1)}"] == "current"


def test_set_check_from_the_command_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ws, sym = _ws(tmp_path)
    key = f"l:{hx(sym['loop'])}"
    assert main(["set", "--check", "label", key, "fill_loop", "-w", str(ws.root)]) == 0
    assert "ok (checked, not written)" in capsys.readouterr().out
    assert main(["set", "--check", "label", "d:$0801", "basic_stub", "-w", str(ws.root)]) == 1
    assert "missing_prefix" in capsys.readouterr().err
    assert not ws.semantics_path.is_file() or key not in ws.semantics_path.read_text()


def test_a_branch_target_that_begins_a_code_object_is_the_routines_own(tmp_path: Path) -> None:
    # the code at $0813 starts an object (a patched branch cut it off), but the routine runs
    # through it: the routine's answer names it, and the name stays through the next analysis
    shutil.copytree(run("lda0_beq").ws.root, tmp_path / "ws")
    ws = Workspace(tmp_path / "ws")
    facts = Facts.load(ws)
    (rid,) = [r.id for r in facts.of("routine") if "$0813" in code_labels.targets(facts, r.id)]
    assert any(o.data["start"] == "$0813" and o.data["class"] == "code" for o in facts.of("object"))
    assert rid != "r:$0813"
    setter.apply(ws, "label", "l:$0813", "wait_for_key")
    pipeline.analyze(ws)
    pipeline.build(ws)
    assert "\nwait_for_key:" in _source(ws)
    assert code_labels.unnamed(Facts.load(ws), rid) == [
        a for a in code_labels.targets(facts, rid) if a != "$0813"]  # fmt: skip


def test_an_object_that_begins_inside_a_block_is_still_the_routines_own(tmp_path: Path) -> None:
    """Data taken over the first bytes of a routine leaves an object that begins in the middle of
    a block: what the routine asks a name for can be named."""
    ws, _sym = _ws(tmp_path)
    facts = Facts.load(ws)
    at, o = next(
        (b.data["ins"][1], o)
        for b in facts.of("block") if len(b.data["ins"]) > 1
        for o in facts.of("object")
        if o.data["class"] == "code" and o.data["start"] == b.data["start"]
    )  # fmt: skip
    o.data["start"] = at
    assert setter.code_label_at(facts, int(at[1:], 16)) is None

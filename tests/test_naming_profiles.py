"""Prefix checks from cell profiles on `ctx_cells.asm`: each prefix
stands on the cell with its shape and is refused elsewhere with the missing shape named; a cell
with no profile keeps the xref rules; `rc64 review` lists a label the rules refuse."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64 import review
from rc64.analyze.util import hx
from rc64.semantics import setter
from rc64.semantics.naming import Refused
from rc64.store.workspace import Workspace

pytestmark = needs_kickass

# prefix -> (the cell that has its shape, a cell that has not, the shape named in the refusal)
CASES = {
    "cnt__": ("count", "flag", "counter"),
    "flag__": ("flag", "mode", "flag"),
    "ptr__": ("ptr", "count", "pointer"),
    "idx__": ("idx", "count", "index"),
    "state__": ("mode", "flag", "enum"),
    "param__": ("arg", "count", "param"),
}


def _ws(r: Ran, tmp_path: Path) -> Workspace:
    shutil.copytree(r.ws.root, tmp_path / "ws")
    return Workspace(tmp_path / "ws")


@pytest.mark.parametrize("prefix", sorted(CASES))
def test_prefix_needs_its_shape(tmp_path: Path, prefix: str) -> None:
    r = run("ctx_cells")
    ws = _ws(r, tmp_path)
    good, bad, shape = CASES[prefix]
    setter.apply(ws, "label", f"v:{hx(r.sym(good))}", f"{prefix}one")
    with pytest.raises(Refused) as exc:
        setter.apply(ws, "label", f"v:{hx(r.sym(bad))}", f"{prefix}two")
    assert exc.value.code == "prefix_unsupported"
    assert (
        f"{prefix}: the profile of" in exc.value.detail and f"no {shape} shape" in exc.value.detail
    )


def test_a_cell_with_no_profile_keeps_the_xref_rules(tmp_path: Path) -> None:
    r = run("ctx_cells")
    assert r.get("cell_profile:$D020") is None
    ws = _ws(r, tmp_path)
    with pytest.raises(Refused) as exc:
        setter.apply(ws, "label", "v:$D020", "cnt__border")  # no counting write
    assert "do not back it" in exc.value.detail
    setter.apply(ws, "label", "v:$D020", "idx__border")  # not checked without a profile


def test_review_lists_a_refused_label(tmp_path: Path) -> None:
    r = run("ctx_cells")
    ws = _ws(r, tmp_path)
    key = f"v:{hx(r.sym('count'))}"
    sem = json.loads(ws.semantics_path.read_text()) if ws.semantics_path.is_file() else {}
    sem[key] = {"label": "state__phase"}  # planted: written before the rule, never checked
    ws.semantics_path.write_text(json.dumps(sem))
    found = review.collect(ws)
    (row,) = [x for x in found["records"] if x["key"] == key]
    assert row["status"] == "stale" and row["reason"] == "prefix_unsupported"
    assert "state__" in row["detail"] and "enum" in row["detail"]
    assert any(ln.startswith(f"  {key} stale prefix_unsupported") for ln in review.lines(found))

"""Golden KB context packets: what every profile sends for each test program.

One file per program and profile under `tests/data/golden/kb_context/`: the routines' blocks
and selections (the program scope for the concept profiles). A change to the builder or to the
context test KB shows up here as a diff of the entries it moved. Regenerate on purpose with

    RC64_UPDATE_GOLDEN=1 uv run pytest tests/ai/test_kb_context_golden.py
"""

from __future__ import annotations

import difflib
import os
from pathlib import Path

import pytest

import kbctx
from conftest import needs_kickass
from kbctx import ctx
from programs import run
from rc64.ai.kbctx import profiles

pytestmark = needs_kickass
GOLDEN = Path(__file__).resolve().parents[1] / "data" / "golden" / "kb_context"
CASES = [(n, p) for n in kbctx.PROGRAMS for p in profiles.PROFILES]


def packet(name: str, profile: str) -> str:
    """Every scope of the program under the profile, as the golden file holds it."""
    concept = profiles.get(profile).addresses == "none"
    targets = ["program"] if concept else sorted(r.id for r in run(name).of("routine"))
    out = [f"# {name} / {profile}", ""]
    for t in targets:
        c = ctx(name, t, profile)
        out.append(f"==== {t}")
        out.append("selection: " + (", ".join(f"{i} {d}" for i, d in c.selection) or "-"))
        out.append("")
        if c.block:
            out.append(c.block)
    return "\n".join(out).rstrip("\n") + "\n"


@pytest.mark.parametrize(("name", "profile"), CASES, ids=[f"{n}.{p}" for n, p in CASES])
def test_golden_packet(name: str, profile: str) -> None:
    path = GOLDEN / f"{name}.{profile}.txt"
    got = packet(name, profile)
    if os.environ.get("RC64_UPDATE_GOLDEN"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(got)
    assert path.is_file(), f"no golden packet {path.name}: run with RC64_UPDATE_GOLDEN=1"
    want = path.read_text()
    if got != want:
        diff = difflib.unified_diff(
            want.splitlines(), got.splitlines(), path.name, "built now", lineterm="", n=2
        )
        pytest.fail("\n".join(diff), pytrace=False)


def test_no_stray_golden_packets() -> None:
    want = {f"{n}.{p}.txt" for n, p in CASES}
    assert {p.name for p in GOLDEN.glob("*.txt")} == want


def test_a_kb_edit_fails_with_the_entry_diff() -> None:
    from rc64.ai import kb_context  # noqa: PLC0415
    from rc64.kb.store import KB  # noqa: PLC0415

    root = kbctx.copy_kb()
    p = root / "addresses" / "c64" / "records.json"
    p.write_text(
        p.read_text().replace("Writing 0 to a bit does nothing", "Writing 0 to a bit is ignored")
    )
    view = run("kbctx_raster_irq").res.view
    scope = kb_context.Scope.routine("r:$0838")
    old = kb_context.build(view, scope, "routine_comments", kbctx.kb())
    new = kb_context.build(view, scope, "routine_comments", KB(root))
    diff = [
        line
        for line in difflib.unified_diff(
            old.block.splitlines(), new.block.splitlines(), lineterm=""
        )
        if line[:1] in "+-" and line[:3] not in ("+++", "---")
    ]
    assert diff == [
        "-gotcha: Writing 0 to a bit does nothing; you cannot set flags by writing.",
        "+gotcha: Writing 0 to a bit is ignored; you cannot set flags by writing.",
    ]

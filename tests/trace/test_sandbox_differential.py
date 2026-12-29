"""The sandbox against the analysis, over every routine and entry context of every test program
(sandbox-run spec, "Differential agreement"). A run must not contradict a derived fact: every
disagreement left is one the analysis itself lists as an open question."""

from __future__ import annotations

import pytest

from conftest import needs_kickass
from programs import PROGRAMS, run, run_snapshot
from rc64.analyze.util import parse_hex
from rc64.load import roms
from rc64.trace import check, sandbox

pytestmark = needs_kickass

# programs `programs.run` cannot build as a plain PRG or snapshot from `start`
SKIP = {"snap_stack_return", "cart_ultimax"}


def test_every_routine_agrees_with_the_analysis(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(roms, "search_dirs", list)
    routines = contexts = opened = 0
    bad: list[str] = []
    for path in sorted(PROGRAMS.glob("*.asm")):
        name = path.stem
        if name in SKIP:
            continue
        r = run_snapshot(name) if name.startswith("snap_") else run(name)
        view = r.res.view
        img = view.artifact("image")
        for rt in r.of("routine"):
            entry = parse_hex(rt.data["entry"])
            routines += 1
            ids: list[str | None] = [c.id for c in sandbox.contexts(view, entry)] or [None]
            for cid in ids:
                contexts += 1
                rep = sandbox.run(
                    view, img, [sandbox.Step(entry)], context=cid, max_steps=20_000, check=True
                )
                for d in rep["check"]:
                    if d.get("open"):
                        opened += 1
                    else:
                        bad.append(f"{name} {rt.id} {rep['context']}: {check.describe(d)}")
    with capsys.disabled():
        print(
            f"\nsandbox differential: {routines} routines, {contexts} contexts, "
            f"{opened} open questions met, {len(bad)} disagreements"
        )
    assert not bad, "\n".join(bad)
    assert routines > 250

"""The per-site walks over a program do work in step with its size: counted, not
timed, at N and 4N routines of a generated program."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import synth_program
from rc64 import pipeline
from rc64.analyze.finish import cell_webs
from rc64.analyze.state import reg_reach
from rc64.load import roms
from rc64.store.workspace import Workspace


class Counted(dict[Any, Any]):
    """A dict that counts the entries read through it."""

    n = 0

    def __getitem__(self, k: Any) -> Any:
        Counted.n += 1
        return super().__getitem__(k)

    def items(self) -> Iterator[Any]:  # type: ignore[override]
        for kv in super().items():
            Counted.n += 1
            yield kv


def _analyse(tmp: Path, n: int, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(roms, "search_dirs", list)
    prg = tmp / f"p{n}.prg"
    prg.write_bytes(synth_program.program(n))
    ws = Workspace(tmp / f"ws{n}")
    ws.init(prg, "prg", synth_program.LOAD, [synth_program.LOAD])
    Counted.n = 0
    return pipeline.analyze(ws).view


def _growth(tmp: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[int, int, Any]:
    _analyse(tmp, 20, monkeypatch)
    small = Counted.n
    view = _analyse(tmp, 80, monkeypatch)
    return small, Counted.n, view


def test_cell_webs_work_grows_with_the_program(tmp_path: Path, monkeypatch: Any) -> None:
    init = cell_webs.Flow.__init__

    def counted(self: Any, *a: Any) -> None:
        init(self, *a)
        self.seq, self.preds, self.succ = Counted(self.seq), Counted(self.preds), Counted(self.succ)

    monkeypatch.setattr(cell_webs.Flow, "__init__", counted)
    small, large, view = _growth(tmp_path, monkeypatch)
    assert len(view.of("routine")) >= 80 and small > 100
    assert large <= 5 * small, (small, large)


def test_handler_start_work_grows_with_the_program(tmp_path: Path, monkeypatch: Any) -> None:
    after = reg_reach.RegReach._after

    def walk(self: Any, sites: list[int]) -> Any:
        was = Counted.n
        plain = self.routines
        self.routines = Counted(plain)
        try:
            return after(self, sites)
        finally:
            calls.append(Counted.n - was)
            self.routines = plain

    calls: list[int] = []
    monkeypatch.setattr(reg_reach.RegReach, "_after", walk)
    _analyse(tmp_path, 20, monkeypatch)
    small, n = sum(calls), len(calls)
    calls.clear()
    _analyse(tmp_path, 80, monkeypatch)
    print("after", n, small, len(calls), sum(calls))
    assert n and len(calls) > n  # (more handlers)
    assert sum(calls) <= 5 * small, (small, sum(calls))


def test_uses_behind_one_start_nothing_reaches_stay_apart() -> None:
    """Two blocks that flow one into the other without a definition between them: their uses see no
    value, so they share no web (and neither does a definition further on)."""
    ins = {a: {"mn": "lda", "mode": "zp"} for a in (0x1000, 0x1010, 0x1011)}
    loop = {"ins": ["$1000"], "succ": [["$1000", "branch"], ["$1010", "jump"]]}
    tail = {"ins": ["$1010", "$1011"], "succ": [["$1010", "branch"]]}
    flow = cell_webs.Flow({0x1000: loop, 0x1010: tail}, ins, set())
    w = cell_webs.WebInputs({}, set(), set(), False)
    owners = {a: {"r"} for a in ins}
    got = cell_webs.webs(flow, 2, {0x1011}, set(), {0x1000, 0x1010}, owners, w)
    assert got is not None
    assert [x["sites"] for x in got] == [["$1000"], ["$1010", "$1011"]]

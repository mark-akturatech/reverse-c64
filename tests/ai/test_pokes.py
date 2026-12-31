"""The pokes pass: candidates from the code, the cheat-finder answer's checks,
the BASIC text, the verdict rules, the record and cheat sheet, and replay without VICE, on the
test program `lives_game` (`LDA #3 / STA lives` at start, `DEC lives / BEQ over` every 64 jiffies).
Answers and step results are synthetic: no model is called and VICE never starts here."""

from __future__ import annotations

import copy
import json
import os
import shutil
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64.ai import answers, poke_candidates, poke_tests, pokes, pokes_write, var_write
from rc64.cli import main
from rc64.facts import Facts
from rc64.semantics.lock import write as write_semantics
from rc64.store.workspace import Workspace

pytestmark = needs_kickass
SCRIPTS = {"idle": {"events": [], "frames": 500, "source": "idle"}}


def _ran() -> Ran:
    r = run("lives_game")
    assert r.gate == "PASS"
    return r


def _a(r: Ran, sym: str, off: int = 0) -> str:
    return f"${r.sym(sym) + off:04X}"


def _game(r: Ran, tmp: Path, monkeypatch: pytest.MonkeyPatch) -> Workspace:
    dest = tmp / "numbatprog"
    shutil.copytree(r.ws.root, dest)
    ws = Workspace(dest)
    lives = _a(r, "lives")
    ans = {"cells": [{"cell": lives, "label": "cnt__lives", "purpose": "Lives left.",
                      "game_variable": {"role": "lives", "text": "0 ends the game."},
                      "cites": [f"cell_profile:{lives}"]}],
           "open_questions": [], "findings": []}  # fmt: skip
    var_write.write(ws, ans, "sha256:" + "7" * 64, Facts.load(ws), f"cell:{lives}")
    monkeypatch.setattr(pokes, "scripts", lambda _ws: SCRIPTS)
    return ws


def answer(r: Ran) -> dict[str, Any]:
    lives = _a(r, "lives")
    test = {"script": "idle", "frames": 300, "watch": [lives],
            "expect": {"kind": "steady", "cell": lives, "direction": "down"}}  # fmt: skip
    dec = r.sym("main") + 13  # `DEC lives` (lda $a2 2, cmp 2, beq 2, inc 3, inc 3, lda 3: +15)
    for a in range(r.sym("main"), r.sym("show")):
        if r.prg[a - 0x0801 + 2] == 0xCE:
            dec = a
    return {
        "pokes": [
            {"id": "lives_nine", "kind": "set", "variable": lives,
             "bytes": [{"addr": _a(r, "start", 1), "value": "$09"}], "effect": "Start with 9.",
             "test": {**test, "expect": {"kind": "value", "cell": lives, "value": "$09"}},
             "cites": [f"cell_profile:{lives}"]},
            {"id": "lives_infinite", "kind": "patch", "variable": lives,
             "bytes": [{"addr": f"${dec + i:04X}", "value": "$EA"} for i in range(3)],
             "effect": "No life is lost.", "test": test, "cites": [f"ins:${dec:04X}"]},
        ],
        "not_poked": [], "open_questions": [], "findings": [],
    }  # fmt: skip


def test_candidates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = _ran()
    ws = _game(r, tmp_path, monkeypatch)
    c = next(x for x in poke_candidates.candidates(Facts.load(ws)) if x["cell"] == _a(r, "lives"))
    assert c["init"][0]["value"] == "$03" and c["init"][0]["operand"] == _a(r, "start", 1)
    assert c["steps"][0]["mn"] == "dec" and c["steps"][0]["bytes"].startswith("CE")
    assert c["tests"][0]["mn"] == "beq" and c["tests"][0]["target"] == _a(r, "over")
    assert c["game_variable"]["role"] == "lives"


def test_checks_and_basic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = _ran()
    ws = _game(r, tmp_path, monkeypatch)
    f = Facts.load(ws)
    good = answer(r)
    assert pokes.check(good, f, ws) == []

    def codes(a: dict[str, Any]) -> list[str]:
        return [x.code for x in pokes.check(a, f, ws)]

    split = copy.deepcopy(good)
    split["pokes"][1]["bytes"] = split["pokes"][1]["bytes"][1:]
    assert "patch_splits" in codes(split)
    notnop = copy.deepcopy(good)
    notnop["pokes"][1]["bytes"][0]["value"] = "$60"
    assert "patch_not_nop" in codes(notnop)
    notinit = copy.deepcopy(good)
    notinit["pokes"][0]["bytes"][0]["addr"] = _a(r, "start")
    assert codes(notinit) == ["set_not_init"]
    unpoked = copy.deepcopy(good)
    unpoked["pokes"].pop()
    assert codes(unpoked) == ["variable_unpoked"]
    excused = copy.deepcopy(unpoked)
    excused["not_poked"] = [{"variable": _a(r, "lives"), "why": "no patch"}]
    assert codes(excused) == []
    badtest = copy.deepcopy(good)
    badtest["pokes"][0]["test"]["script"] = "joystick"
    assert codes(badtest) == ["bad_test"]
    assert pokes.basic([{"addr": "$0810", "value": "$EA"}, {"addr": "$0811", "value": "$09"}]) == (
        "POKE 2064,234: POKE 2065,9"
    )


def _run(values: list[int] | None, ran: list[tuple[str, str]], pic: bytes = b"p") -> Any:
    tl = []
    if values:
        frames = [{"frame": i + 1, "old": f"${a:02X}", "new": f"${b:02X}"}
                  for i, (a, b) in enumerate(zip(values, values[1:], strict=False))]  # fmt: skip
        tl = [{"watch": "c0870", "frames": frames, "value": f"${values[-1]:02X}"}]
    step = {"variants": [{"timeline": tl, "executed": [{"start": s, "end": e} for s, e in ran]}]}
    return poke_tests.Run("s", step, pic, "live")


def test_verdicts() -> None:
    v = poke_tests.verdict
    steady = {"kind": "steady", "cell": "$0870", "direction": "down"}
    assert v(steady, _run([3, 2, 1], []), _run([3, 3], []))[0] == "confirmed"
    assert v(steady, _run([3, 2], []), _run([3, 2], []))[0] == "refuted"
    got = v(steady, _run([3], []), _run([3], []))
    assert got[0] == "unconfirmed" and poke_tests.NOT_EXERCISED in got[1]
    value = {"kind": "value", "cell": "$0870", "value": "$09"}
    assert v(value, _run([3, 2], []), _run([9, 8], []))[0] == "confirmed"
    assert v(value, _run([3, 2], []), _run([3, 2], []))[0] == "refuted"
    avoid = {"kind": "avoid", "addr": "$0865"}
    assert v(avoid, _run(None, [("$0860", "$0870")]), _run(None, []))[0] == "confirmed"
    assert v(avoid, _run(None, []), _run(None, []))[0] == "unconfirmed"
    reach = {"kind": "reach", "addr": "$0865"}
    assert v(reach, _run(None, []), _run(None, [("$0860", "$0870")]))[0] == "confirmed"
    screen = {"kind": "screen"}
    assert v(screen, _run(None, [], b"a"), _run(None, [], b"b"))[0] == "confirmed"
    assert v(screen, _run(None, [], b"a"), _run(None, [], b"a"))[0] == "refuted"

    # a change both runs make before the poke does anything (same instruction, values and
    # instruction count: a start-up clear) is not exercise; the same hit later still refutes
    def at(run: Any, pcs: list[tuple[str, int]]) -> Any:
        for f, (pc, n) in zip(run.variant["timeline"][0]["frames"], pcs, strict=True):
            f.update(pc=pc, steps=n)
        return run

    clear = [("$9342", 10)]
    got = v(steady, at(_run([0xBF, 0], []), clear), at(_run([0xBF, 0], []), clear))
    assert got[0] == "unconfirmed" and "both runs make alike" in got[1]
    hit = [("$9342", 10), ("$9A57", 900)]
    assert (
        v(
            steady,
            at(_run([9, 5, 4], []), hit),
            at(_run([9, 5, 4], []), [("$9342", 10), ("$9A57", 700)]),
        )[0]
        == "refuted"
    )
    # the same clear in the same frame, some instructions later in the poked run: still shared
    late = at(_run([0xBF, 0, 0x10], []), [("$9342", 14), ("$8C92", 300)])
    base = at(_run([0xBF, 0, 0x10, 7], []), [("$9342", 10), ("$8C92", 300), ("$9A57", 900)])
    assert v(steady, base, late)[0] == "confirmed"
    broken = poke_tests.Run("s", {}, None, "live", "no display")
    assert v(steady, broken, broken)[0] == "unconfirmed"


def test_write_test_and_replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A live run stores each step; a replay rebuilds the sessions with no backend call."""
    r = _ran()
    ws = _game(r, tmp_path, monkeypatch)
    lives = r.sym("lives")
    pokes_write.write(ws, Facts.load(ws), answer(r), "sha256:" + "8" * 64)
    store = answers.Store(tmp_path / "store.jsonl")
    from rc64.probe import session

    def fake_step(s: Any, req: Any) -> dict[str, Any]:
        poked = s.name.startswith("poke-lives_")
        vals = [3, 3] if "infinite" in s.name else ([9, 8] if poked else [3, 2, 1])
        res: dict[str, Any] = _run(vals, []).step | {"step": 1, "session": s.name}
        res["variants"][0]["timeline"][0]["watch"] = f"c{lives:04X}"
        (s.dir / "steps").mkdir(parents=True, exist_ok=True)
        (s.dir / "steps" / "0001-0.png").write_bytes(s.name.encode())
        (s.dir / "steps" / "0001.json").write_text(json.dumps(res))
        return res

    monkeypatch.setattr(session, "step", fake_step)
    from rc64 import cli_pokes

    rec = pokes_write.current(ws)
    assert rec is not None
    tests = cli_pokes.test_all(ws, store, rec, say=lambda _s: None)
    assert tests["lives_nine"]["verdict"] == "confirmed"
    assert tests["lives_infinite"]["verdict"] == "confirmed"
    sem = ws.semantics()  # (the answers to the open questions keep the record as it was)
    sem["_program"]["answers"] = {"before": {"pokes": copy.deepcopy(sem["_program"]["pokes"])}}
    write_semantics(ws, sem)
    pokes_write.set_tests(ws, tests)
    kept = ws.semantics()["_program"]["answers"]["before"]["pokes"]
    assert {p["test"]["verdict"] for p in kept["pokes"]} == {"confirmed"}
    md = (ws.root / "docs" / "POKES.md").read_text()
    assert "## Confirmed" in md and "POKE 2063,9" in md.replace(str(r.sym("start") + 1), "2063")

    def boom(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("a replay must not start a session")

    monkeypatch.setattr(session, "start", boom)
    monkeypatch.setenv("RC64_AI_MODE", "replay")
    for d in (ws.dir / "probes").iterdir():
        shutil.rmtree(d)
    again = cli_pokes.test_all(ws, store, rec, say=lambda _s: None)
    assert {k: t["verdict"] for k, t in again.items() if k != "_baselines"} == {
        "lives_nine": "confirmed",
        "lives_infinite": "confirmed",
    }


def test_runs_made_ahead_are_found_in_the_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Runs side by side, each in a process of its own: all stored once, a failed one left out."""
    r = _ran()
    ws = _game(r, tmp_path, monkeypatch)
    lives, here = f"${r.sym('lives'):04X}", os.getpid()
    store = answers.Store(tmp_path / "store.jsonl")
    from rc64.probe import session

    def fake_step(s: Any, req: Any) -> dict[str, Any]:
        if os.getpid() == here:
            raise AssertionError("made in this process")
        if "bad" in s.name:
            raise session.ProbeError("no")
        res: dict[str, Any] = _run([3, 2], []).step | {"step": 1, "session": s.name}
        return res

    monkeypatch.setattr(session, "step", fake_step)
    jobs = [
        poke_tests.Job(f"poke:{n}", poke_tests.request(ws, [], "idle", f, [lives]))
        for n, f in (("one", 100), ("two", 200), ("again", 200), ("bad", 300))
    ]
    assert poke_tests.ahead(ws, store, jobs) == 2
    assert len(store.records()) == 2
    got = poke_tests.run(ws, store, "poke:one", jobs[0].req)
    assert got.source == "cache" and got.error is None


def test_script_file_reaches_what_the_test_script_never_exercises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A test whose baseline never exercises its cell under its own script is run again under
    the workspace's script files (`.rc64/input/scripts/`); a bad file is reported, not used."""
    r = _ran()
    ws = _game(r, tmp_path, monkeypatch)
    lives = r.sym("lives")
    d = poke_tests.script_dir(ws)
    d.mkdir(parents=True)
    play = {
        "format": 1,
        "frames": 900,
        "note": "reaches play",
        "events": [{"frame": 5, "joy2": ["fire"]}],
    }
    (d / "play.json").write_text(json.dumps(play))
    (d / "broken.json").write_text(json.dumps({"events": [{"frame": 1, "joy9": []}], "frames": 9}))
    own, bad = poke_tests.script_files(ws)
    assert list(own) == ["play"] and own["play"]["frames"] == 900 and len(bad) == 1
    assert poke_tests.script(ws, "play", 900)["events"] == [{"frame": 5, "joy2": ["fire"]}]
    pokes_write.write(ws, Facts.load(ws), answer(r), "sha256:" + "8" * 64)
    store = answers.Store(tmp_path / "store.jsonl")
    from rc64.probe import session

    def fake_step(s: Any, req: Any) -> dict[str, Any]:
        playing = req.input["source"] == "file:play"
        poked = s.name.startswith("poke-lives_")
        if not playing:
            vals = [3]  # the idle run never reaches play
        else:
            vals = [3, 3] if "infinite" in s.name else ([9, 8] if poked else [3, 2, 1])
        res: dict[str, Any] = _run(vals, []).step | {"step": 1, "session": s.name}
        res["variants"][0]["timeline"][0]["watch"] = f"c{lives:04X}"
        (s.dir / "steps").mkdir(parents=True, exist_ok=True)
        (s.dir / "steps" / "0001.json").write_text(json.dumps(res))
        return res

    monkeypatch.setattr(session, "step", fake_step)
    from rc64 import cli_pokes

    rec = pokes_write.current(ws)
    assert rec is not None
    said: list[str] = []
    tests = cli_pokes.test_all(ws, store, rec, say=said.append)
    assert any("script file not used: broken.json" in x for x in said)
    inf = tests["lives_infinite"]
    assert inf["verdict"] == "confirmed" and inf["ran"] == {"script": "play", "frames": 900}
    assert inf["reason"].startswith("under the script file play (900 frames; the test's idle")
    assert "ran" not in tests["lives_nine"]  # (a value test: exercised under its own script)


def test_a_run_the_time_limit_cut_short_gives_no_verdict() -> None:
    """A test run that stopped before its frames for lack of time could not run: unconfirmed,
    never `not exercised`; the time limit grows with the frames."""
    req = {"frames": 8000}
    cut = _run([3], [])
    cut.variant.update(frames=2362, stop={"reason": "time_limit", "frame": 2362})
    assert poke_tests.short(cut, req) == "the run stopped at frame 2362 of 8000 (time limit)"
    poke_tests._checked(cut, req)
    steady = {"kind": "steady", "cell": "$0870", "direction": "down"}
    got = poke_tests.verdict(steady, cut, _run([3], []))
    assert got == ("unconfirmed", "the test could not run: " + str(cut.error))
    whole = _run([3], [])
    whole.variant.update(frames=8000, stop={"reason": "frames"})
    assert poke_tests.short(whole, req) is None
    assert poke_tests.time_limit(8000) > poke_tests.time_limit(500) >= 60


def test_no_game_skips(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    r = _ran()
    dest = tmp_path / "plainprog"
    shutil.copytree(r.ws.root, dest)
    assert main(["ai", "pokes", "packet", str(dest)]) == pokes.SKIP
    assert main(["ai", "pokes", "write", str(dest)]) == 0
    assert (pokes_write.current(Workspace(dest)) or {})["status"] == "none"
    assert "No pokes" in (dest / "docs" / "POKES.md").read_text()

"""The run looks after itself: a second try before the last stage, a run that
died started again and one that was stopped not, and what is missing said at the end."""

from __future__ import annotations

import os
import signal
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from rc64 import cli
from rc64.ai import batch
from rc64.fullrun import report, runner, stages, state, supervise
from test_fullrun import CORE, SKILLS, Fake, Units, _go, _repo, _st, _ws


def test_a_failed_stage_is_tried_once_more_before_the_last(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    repo, cp = _repo(tmp_path, CORE[:3], SKILLS)
    fake = Fake(sessions=["error"] * runner.ERRORS)
    assert _go(ws, repo, cp, fake, second_try=True) == 0
    kinds = [(e["stage"], e["event"]) for e in state.events(ws.root)]
    assert kinds.index(("-", "again")) < kinds.index(("finish", "start"))
    assert [k for k in kinds if k[0] == "overview" and k[1] in ("failed", "done")] == [
        ("overview", "failed"), ("overview", "done")]  # fmt: skip
    assert dict(kinds)["research"] == "done"  # (it was skipped for want of the first)
    assert kinds[-1] == ("-", "ended")
    cat = stages.find(repo, cp)
    assert report.missing_lines(state.events(ws.root), cat) == [
        "nothing is missing: every stage is done"]  # fmt: skip


def test_it_is_not_tried_for_ever(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    repo, cp = _repo(tmp_path, CORE[:3], SKILLS)
    fake = Fake(sessions=["error"] * 50)
    said: list[str] = []
    o = runner.Options(ws=ws.root, repo=repo, core=cp, claude="fake-claude")
    assert runner.run(o, say=said.append, runner=fake, sleep=lambda s: None) == runner.EXIT_FAILED
    # (overview, and arch which waits only for what it needs: each twice)
    assert len(fake.prompts) == 4 * runner.ERRORS
    text = "\n".join(said)
    assert "still missing (each was tried twice):" in text
    assert "- overview failed: " in text and "- research was not run: " in text


def test_a_unit_left_out_gets_its_second_try(tmp_path: Path,
                                             monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    ws = _ws(tmp_path)
    skills = {"re-v": _st("variables", "A4", needs=["facts"], makes=["variables"],
                          run={"batch": "variables"})}  # fmt: skip
    repo, cp = _repo(tmp_path, CORE[:3], skills)
    u = Units("cell:$20")
    monkeypatch.setattr(batch, "_left_status", u.status)
    monkeypatch.setattr(batch, "progress", lambda _ws: (tuple(sorted(u.done)),))
    fake = Fake()
    alone = [0]

    def session(text: str) -> None:
        alone[0] += "cell:$20" in text and "cell:$10" not in text
        if alone[0] > 1:
            u.bad = "none"
        u.session(text)

    fake.on_session = session
    assert _go(ws, repo, cp, fake, per_batch=4, second_try=True) == 0
    assert "cell:$20" in u.done and not state.failed_units(state.events(ws.root), "variables")


class Process:
    def __init__(self, code: int, before: Callable[[], None]) -> None:
        self.code, self.before = code, before

    def wait(self) -> int:
        self.before()
        return self.code

    def send_signal(self, _sig: int) -> None: ...


def _supervised(root: Path, ends: list[tuple[int, str | None]]) -> tuple[int, list[str], int]:
    """Runs that end with these exits and events: the code, what was said, how many started."""
    seen: list[str] = []
    said: list[str] = []

    def start(_argv: list[str], env: dict[str, str]) -> Any:
        code, event = ends[len(seen)]
        seen.append(env[state.RESTART])

        def work() -> None:
            state.append(root, "r", "-", "run", restart=int(seen[-1]))
            if event:
                state.append(root, "r", "-", event)

        return Process(code, work)

    code = supervise.run(root, ["pipeline", "run"], start, lambda s: None, said.append)
    assert seen == [str(i) for i in range(len(seen))]
    return code, said, len(seen)


def test_a_run_that_died_is_started_again(tmp_path: Path) -> None:
    code, said, n = _supervised(tmp_path, [(-9, None), (1, "ended")])
    assert (code, n) == (1, 2) and "starting it again" in said[0]


def test_only_so_often(tmp_path: Path) -> None:
    code, said, n = _supervised(tmp_path, [(-9, None)] * 9)
    assert (code, n) == (-9, supervise.MOST + 1) and "not started again" in said[-1]


@pytest.mark.parametrize("end", [(143, "stop"), (0, None), (5, "ended")])
def test_a_run_that_ended_or_was_stopped_is_left_alone(
    tmp_path: Path, end: tuple[int, str | None]
) -> None:
    assert _supervised(tmp_path, [end, end])[2] == 1


def test_stop_is_said_in_the_events(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ws = _ws(tmp_path)
    state.append(ws.root, "r", "-", "run", restart=0)
    assert cli.main(["pipeline", "stop", str(ws.root)]) == 0
    assert state.over(state.events(ws.root)) == "stop"
    assert cli.main(["pipeline", "stop", str(ws.root)]) == 0
    assert "no run in progress" in capsys.readouterr().out
    old = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    try:
        state.append(ws.root, "r", "-", "run", restart=0)
        supervise.asked_to_stop(ws.root)
        with pytest.raises(SystemExit):
            os.kill(os.getpid(), signal.SIGTERM)
    finally:
        for s, h in old.items():
            signal.signal(s, h)
    assert state.over(state.events(ws.root)) == "stop"


def test_one_second_try_for_one_start(tmp_path: Path) -> None:
    state.append(tmp_path, "r", "-", "run", restart=0)
    state.append(tmp_path, "r", "-", "again")
    state.append(tmp_path, "r", "-", "run", restart=1)
    assert state.tried_again(state.events(tmp_path))
    state.append(tmp_path, "r", "-", "run", restart=0)
    assert not state.tried_again(state.events(tmp_path))


def test_a_run_for_a_release_stops_at_what_fails_twice(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    repo, cp = _repo(tmp_path, CORE[:3], SKILLS)
    fake = Fake(sessions=["error"] * 2 * runner.ERRORS)
    assert _go(ws, repo, cp, fake, second_try=True, deep=True) == runner.EXIT_FAILED
    assert len(fake.prompts) == 2 * runner.ERRORS  # (nothing after it was asked)
    begun = [e["stage"] for e in state.events(ws.root) if e["event"] == "start"]
    assert "arch" not in begun and "finish" not in begun
    # mended: the same command goes on there, to the end
    assert _go(ws, repo, cp, Fake(), second_try=True, deep=True) == 0
    done = [e["stage"] for e in state.events(ws.root) if e["event"] == "done"]
    assert done.count("static") == 1 and done[-1] == "finish"


def test_a_run_for_a_release_gets_over_one_bad_moment(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    repo, cp = _repo(tmp_path, CORE[:3], SKILLS)
    fake = Fake(sessions=["error"] * runner.ERRORS)
    assert _go(ws, repo, cp, fake, second_try=True, deep=True) == 0

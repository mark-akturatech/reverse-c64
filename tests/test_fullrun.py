"""The whole run (rc64-run): stage declarations, their order, the run state, resume, limits,
failed units and the estimate, with a fake `claude` and fake rc64 steps. No model call."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from rc64.ai import batch
from rc64.fullrun import estimate, runner, stages, state
from rc64.store.workspace import Workspace

REAL_REPO = Path(__file__).resolve().parents[1]


def _st(name: str, row: str, needs: list[str] | None = None,
        makes: list[str] | None = None, after: list[str] | None = None,
        run: dict[str, Any] | None = None) -> dict[str, Any]:  # fmt: skip
    return {"schema": 1, "name": name, "row": row, "title": name, "needs": needs or [],
            "after": after or [], "makes": makes or [],
            "run": run or {"rc64": [{"argv": ["status", "{ws}"]}]}}  # fmt: skip


def _repo(tmp: Path, core: list[dict[str, Any]], skills: dict[str, Any]) -> tuple[Path, Path]:
    repo = tmp / "repo"
    for name, d in skills.items():
        (repo / ".claude" / "skills" / name).mkdir(parents=True)
        (repo / ".claude" / "skills" / name / "stage.json").write_text(json.dumps(d))
    repo.mkdir(exist_ok=True)
    core_p = repo / "core.json"
    core_p.write_text(json.dumps({"stages": core}))
    return repo, core_p


# ---- declarations and order ----------------------------------------------------------------


def test_the_real_declarations_load_and_order() -> None:
    cat = stages.find(REAL_REPO)
    assert cat.problems == []
    names = [s.name for s in cat.order]
    for a, b in (("load", "static"), ("static", "overview"), ("overview", "research"),
                 ("research", "routines"), ("routines", "labels"), ("labels", "variables"),
                 ("variables", "pokes"), ("pokes", "data"), ("data", "cut"),
                 ("load", "program-start"), ("program-start", "static"),
                 ("cut", "integrate"), ("integrate", "final-rewrite"),
                 ("final-rewrite", "answer-questions"),
                 ("answer-questions", "deep-rewrite"), ("deep-rewrite", "bug-hunt"),
                 ("bug-hunt", "doc-writer"),
                 ("doc-writer", "sound-export"), ("sound-export", "publish")):  # fmt: skip
        assert names.index(a) < names.index(b), (a, b)
    assert names[-1] == "finish"
    assert [s.name for s in cat.order if s.flag] == ["answer-questions", "deep-rewrite"]
    planned = {s.name for s in cat.order if s.planned}
    assert planned == set()
    # (review items are derived without a model; a run with no routine session needs them too)
    argvs = [x["argv"][:3] for x in cat.by_name()["finish"].run["rc64"]]
    assert argvs.index(["ai", "routines", "review"]) == 0
    assert argvs[-1] == ["publish", "{ws}"]


def test_order_by_products_ties_by_row(tmp_path: Path) -> None:
    core = [_st("z-last", "Z", needs=["a"], after=["*"]), _st("b", "A10", needs=["a"]),
            _st("c", "A2a", needs=["a"]), _st("a", "A1", makes=["a"])]  # fmt: skip
    repo, cp = _repo(tmp_path, core, {})
    cat = stages.find(repo, cp)
    assert [s.name for s in cat.order] == ["a", "c", "b", "z-last"]


def test_a_found_stage_replaces_the_planned_one(tmp_path: Path) -> None:
    core = [_st("a", "A1", makes=["arch"]),
            _st("module-render", "A7", needs=["arch"], makes=["modules"],
                run={"planned": True}),
            _st("docs", "A9", needs=["modules"], run={"planned": True})]  # fmt: skip
    repo, cp = _repo(tmp_path, core, {})
    cat = stages.find(repo, cp)
    assert [s.name for s in cat.order if s.planned] == ["module-render", "docs"]
    repo2, cp2 = _repo(tmp_path / "two", core, {
        "re-modules": _st("module-render", "A7", needs=["arch"], makes=["modules"],
                          run={"session": "/re-modules {ws}"})})  # fmt: skip
    cat2 = stages.find(repo2, cp2)
    m = cat2.by_name()["module-render"]
    assert not m.planned and m.kind == "session" and "re-modules" in m.source
    assert [s.name for s in cat2.order] == ["a", "module-render", "docs"]


def test_bad_declarations_are_refused_with_the_file(tmp_path: Path) -> None:
    core = [_st("a", "A1", makes=["x"])]
    repo, cp = _repo(tmp_path, core, {
        "one": _st("dup", "A2", needs=["x"]),
        "two": [_st("dup", "A3", needs=["x"]), _st("orphan", "A4", needs=["nothing"])],
        "three": {"schema": 1, "name": "Bad Name"},
        "four": [_st("p", "A5", needs=["q"], makes=["p"]), _st("q", "A6", needs=["p"],
                                                                 makes=["q"])],
    })  # fmt: skip
    cat = stages.find(repo, cp)
    text = "\n".join(cat.problems)
    assert "two/stage.json: stage 'dup' is already declared" in text
    assert "orphan" in text and "nothing" in text
    assert "three/stage.json" in text and "lower-case word" in text
    assert "cycle" in text
    assert [s.name for s in cat.order] == ["a", "dup"]


# ---- the run -------------------------------------------------------------------------------


class Fake:
    """Fake rc64 steps (exit codes by command) and a fake `claude` (per session: a result, a
    usage limit or an error), recording everything run."""

    def __init__(self, codes: dict[str, int] | None = None,
                 sessions: list[str] | None = None) -> None:  # fmt: skip
        self.codes = codes or {}
        self.plan = list(sessions or [])
        self.ran: list[list[str]] = []
        self.prompts: list[str] = []
        self.on_session: Any = None

    def __call__(self, cmd: list[str], **kw: Any) -> Any:
        if "-p" in cmd:  # a claude session
            text = cmd[cmd.index("-p") + 1]
            self.prompts.append(text)
            what = self.plan.pop(0) if self.plan else "ok"
            if self.on_session:
                self.on_session(text)
            res = {"type": "result", "is_error": what != "ok", "session_id": "s",
                   "result": {"ok": "done", "limit": "Claude AI usage limit reached|1765000000",
                              "error": "something broke"}[what],
                   "usage": {"input_tokens": 3, "output_tokens": 5}}  # fmt: skip
            return SimpleNamespace(returncode=0 if what == "ok" else 1, stdout=json.dumps(res),
                                   stderr="")  # fmt: skip
        argv = cmd[cmd.index("rc64.cli") + 1 :]
        self.ran.append(argv)
        return SimpleNamespace(returncode=self.codes.get(argv[0], 0))


def _ws(tmp: Path) -> Workspace:
    root = tmp / "ws"
    (root / ".rc64").mkdir(parents=True)
    (root / ".rc64" / "project.json").write_text(json.dumps({"sha256": "x"}))
    return Workspace(root)


def _go(ws: Workspace, repo: Path, core: Path, fake: Fake, **kw: Any) -> int:
    kw.setdefault("second_try", False)
    o = runner.Options(ws=ws.root, repo=repo, core=core, claude="fake-claude", **kw)
    return runner.run(o, say=lambda s: None, runner=fake, sleep=lambda s: None)


CORE = [
    _st("load", "S0", makes=["workspace"], run={"load": True}),
    _st("static", "S1", needs=["workspace"], makes=["facts"],
        run={"rc64": [{"argv": ["analyze", "{ws}"], "ok": [0, 1]},
                      {"argv": ["verify", "{ws}"], "gate": True}]}),
    _st("finish", "Z", needs=["facts"], after=["*"],
        run={"rc64": [{"argv": ["verify", "{ws}"], "gate": True},
                      {"argv": ["docs", "{ws}"], "optional": True}]}),
    _st("docs", "A9", needs=["arch"], run={"planned": True}),
]  # fmt: skip
SKILLS = {
    "re-a": _st("overview", "A2", needs=["facts"], makes=["overview"],
                run={"session": "/re-a {ws} run {run}"}),
    "re-b": _st("research", "A2a", needs=["overview"], makes=["research"],
                run={"session": "/re-b {ws}", "tools": ["WebSearch"]}),
    "re-c": _st("arch", "A6", needs=["facts"], after=["research"], makes=["arch"],
                run={"session": "/re-c {ws}"}),
}  # fmt: skip


def _kinds(ws: Workspace) -> list[tuple[str, str]]:
    return [
        (e["stage"], e["event"])
        for e in state.events(ws.root)
        if e["event"] in ("done", "failed", "skipped", "missing", "limit", "stopped")
    ]


def test_a_release_that_was_not_written_is_said_at_the_end(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    step = {"argv": ["publish", "{ws}"], "ok": [0, 1], "else": "no release was written"}
    core = [*CORE[:2], _st("finish", "Z", needs=["facts"], after=["*"], run={"rc64": [step]})]
    repo, cp = _repo(tmp_path, core, {})
    said: list[str] = []
    o = runner.Options(ws=ws.root, repo=repo, core=cp, claude="fake-claude", second_try=False)
    runner.run(o, say=said.append, runner=Fake(codes={"publish": 1}), sleep=lambda s: None)
    assert "- no release was written" in said
    assert not any("nothing is missing" in line for line in said)


def test_a_whole_run_then_nothing_twice(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    repo, cp = _repo(tmp_path, CORE, SKILLS)
    fake = Fake(codes={"docs": 2})
    assert _go(ws, repo, cp, fake) == 0
    assert _kinds(ws) == [("load", "done"), ("static", "done"), ("overview", "done"),
                          ("research", "done"), ("arch", "done"), ("docs", "missing"),
                          ("finish", "done")]  # fmt: skip
    assert [a[0] for a in fake.ran] == ["analyze", "verify", "verify", "docs"]
    assert len(fake.prompts) == 3 and fake.prompts[0].startswith(f"/re-a {ws.root} run rc64-")
    calls = [json.loads(x) for x in (ws.dir / "ai" / "calls.jsonl").read_text().splitlines()]
    assert {c["task"] for c in calls} == {"stage-session"}
    assert len({c["run"] for c in calls}) == 1
    # started again: every stage stands, nothing is run or asked
    fake2 = Fake()
    assert _go(ws, repo, cp, fake2) == 0
    assert fake2.ran == [] and fake2.prompts == []
    # --from reruns that stage and what follows it
    fake3 = Fake()
    assert _go(ws, repo, cp, fake3, from_stage="research") == 0
    assert [p.split()[0] for p in fake3.prompts] == ["/re-b", "/re-c"]
    assert [a[0] for a in fake3.ran] == ["verify", "docs"]
    assert len({e["run"] for e in state.events(ws.root)}) == 1  # one run id across resumes


def test_limit_stops_then_resumes_at_that_stage(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    repo, cp = _repo(tmp_path, CORE, SKILLS)
    fake = Fake(sessions=["ok", "limit"])
    assert _go(ws, repo, cp, fake, wait=False) == runner.EXIT_LIMIT
    assert _kinds(ws)[-1] == ("research", "limit")
    lim = [e for e in state.events(ws.root) if e["event"] == "limit"][0]
    assert lim["resets_at"]
    fake2 = Fake()
    assert _go(ws, repo, cp, fake2) == 0
    assert [p.split()[0] for p in fake2.prompts] == ["/re-b", "/re-c"]
    assert fake2.ran[0][0] == "verify"  # static not run again
    # with wait (the default), a limit waits and goes on in the same run
    ws2 = _ws(tmp_path / "w")
    slept: list[float] = []
    o = runner.Options(ws=ws2.root, repo=repo, core=cp, claude="c")
    f3 = Fake(sessions=["limit", "ok"])
    assert runner.run(o, say=lambda s: None, runner=f3, sleep=slept.append) == 0
    assert slept and _kinds(ws2)[2] == ("overview", "done")


def test_session_budget_stops_cleanly(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    repo, cp = _repo(tmp_path, CORE, SKILLS)
    assert _go(ws, repo, cp, Fake(), sessions=1) == 0
    assert _kinds(ws)[-1] == ("research", "stopped")
    fake = Fake()
    assert _go(ws, repo, cp, fake) == 0
    assert [p.split()[0] for p in fake.prompts] == ["/re-b", "/re-c"]


def test_a_failed_stage_skips_what_needs_it_not_what_follows(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    repo, cp = _repo(tmp_path, CORE, SKILLS)
    fake = Fake(sessions=["error"] * 3)
    assert _go(ws, repo, cp, fake) == runner.EXIT_FAILED
    k = dict(_kinds(ws))
    assert k["overview"] == "failed" and k["research"] == "skipped"
    assert k["arch"] == "done" and k["finish"] == "done"  # (needs facts only)
    why = [e for e in state.events(ws.root) if e["event"] == "skipped"][0]["why"]
    assert "overview failed" in why


def test_a_stage_that_breaks_before_it_starts_does_not_stop_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _ws(tmp_path)
    repo, cp = _repo(tmp_path, CORE, SKILLS)
    real = runner.Run.carry

    def carry(self: runner.Run, s: stages.Stage) -> None:
        if s.name == "overview":
            raise IndexError("list index out of range")
        real(self, s)

    monkeypatch.setattr(runner.Run, "carry", carry)
    assert _go(ws, repo, cp, Fake()) == runner.EXIT_FAILED
    k = dict(_kinds(ws))
    assert k["overview"] == "failed" and k["finish"] == "done"


def test_the_gate_is_blocking(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    repo, cp = _repo(tmp_path, CORE, SKILLS)
    assert _go(ws, repo, cp, Fake(codes={"verify": 1})) == runner.EXIT_FAILED
    ev = [e for e in state.events(ws.root) if e["event"] == "failed"][0]
    assert ev["stage"] == "static" and ev["gate"] == "FAIL"
    assert dict(_kinds(ws))["finish"] == "skipped"


def test_another_input_is_refused(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    prg = tmp_path / "a.prg"
    prg.write_bytes(b"\x01\x08\x00")
    repo, cp = _repo(tmp_path, CORE, SKILLS)
    with pytest.raises(runner.RunError, match="another input"):
        _go(ws, repo, cp, Fake(), input=prg)


# ---- failed units --------------------------------------------------------------------------


class Units:
    """A variable pass of four groups; `bad` never makes progress."""

    def __init__(self, bad: str) -> None:
        self.done: set[str] = set()
        self.bad = bad

    def status(self, _ws: Any, _cfg: Any, o: Any) -> dict[str, Any]:
        left = [
            {"subject": g}
            for g in ("cell:$10", "cell:$20", "cell:$30", "cell:$40")
            if g not in self.done and (o.only is None or g in o.only)
        ]
        return {"left": left, "order": [r["subject"] for r in left], "blocked": [],
                "waiting": [], "given_up": [], "done": len(self.done), "variables": True,
                "fixpoint": not left}  # fmt: skip

    def session(self, text: str) -> None:
        ids = [w for w in text.split() if w.startswith("cell:")]
        if self.bad in ids and len(ids) > 1:
            return  # (the whole batch stalls on the bad one)
        self.done |= {i for i in ids if i != self.bad}


def test_one_failed_unit_never_stops_the_run(tmp_path: Path,
                                             monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    ws = _ws(tmp_path)
    core = [*CORE[:2], CORE[2]]
    skills = {"re-v": _st("variables", "A4", needs=["facts"], makes=["variables"],
                          run={"batch": "variables"})}  # fmt: skip
    repo, cp = _repo(tmp_path, core, skills)
    u = Units("cell:$20")
    monkeypatch.setattr(batch, "_left_status", u.status)
    monkeypatch.setattr(batch, "progress", lambda _ws: (tuple(sorted(u.done)),))
    fake = Fake()
    fake.on_session = u.session
    assert _go(ws, repo, cp, fake, per_batch=4) == runner.EXIT_UNITS
    assert u.done == {"cell:$10", "cell:$30", "cell:$40"}
    failed = [e for e in state.events(ws.root) if e["event"] == "unit_failed"]
    assert [e["unit"] for e in failed] == ["cell:$20"]
    assert dict(_kinds(ws))["variables"] == "done" and dict(_kinds(ws))["finish"] == "done"
    # resumed: the failed unit stays out; --retry-failed puts it back
    assert state.failed_units(state.events(ws.root), "variables") == {"cell:$20"}
    fake2 = Fake()
    fake2.on_session = u.session
    _go(ws, repo, cp, fake2, retry_failed=True)
    assert any("cell:$20" in p for p in fake2.prompts)


def test_exclude_leaves_a_unit_out_of_the_pass(monkeypatch: pytest.MonkeyPatch,
                                               tmp_path: Path) -> None:  # fmt: skip
    u = Units("none")
    monkeypatch.setattr(batch, "_left_status", u.status)
    o = batch.Options(pass_="variables", exclude={"cell:$20"})
    st = batch.left_status(_ws(tmp_path), None, o)  # type: ignore[arg-type]
    assert [r["subject"] for r in st["left"]] == ["cell:$10", "cell:$30", "cell:$40"]
    assert "cell:$20" not in st["order"]
    # the routine pass leaves it out of the queue itself (so its callers are not blocked)
    seen: dict[str, Any] = {}

    def routine_status(_ws: Any, _cfg: Any, o2: Any) -> dict[str, Any]:
        seen["only"] = o2.only
        return {"left": [], "order": [], "blocked": [], "waiting": [], "given_up": [],
                "done": 0, "fixpoint": True}  # fmt: skip

    from rc64.ai import routine_queue  # noqa: PLC0415
    from rc64.semantics import rewritten  # noqa: PLC0415

    monkeypatch.setattr(batch, "_left_status", routine_status)
    monkeypatch.setattr(rewritten, "load", lambda _ws: None)
    monkeypatch.setattr(
        routine_queue, "state", lambda *_a: [{"subject": "r:$1000"}, {"subject": "r:$2000"}]
    )
    batch.left_status(_ws(tmp_path / "r"), None,  # type: ignore[arg-type]
                      batch.Options(pass_="routines", exclude={"r:$1000"}))  # fmt: skip
    assert seen["only"] == {"r:$2000"}


def test_estimate_for_a_stage_without_facts(tmp_path: Path) -> None:
    from rc64.fullrun import estimate  # noqa: PLC0415

    ws = _ws(tmp_path)
    s = stages.parse(SKILLS["re-a"], "x")
    e = estimate.stage(ws, s, [], 8, REAL_REPO)
    assert e["calls"] is None and "not known" in e["lines"][0]
    s2 = stages.parse(CORE[1], "x")
    assert "no model calls" in estimate.stage(ws, s2, [], 8, REAL_REPO)["lines"][0]


def test_a_program_level_write_is_progress(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    ws.semantics_path.write_text(json.dumps({}))
    before = batch.progress(ws)
    ws.semantics_path.write_text(json.dumps({"_program": {"architecture": {"version": 1}}}))
    assert batch.progress(ws) != before


def test_a_unit_done_after_all_is_not_failed(tmp_path: Path,
                                             monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    ws = _ws(tmp_path)
    skills = {"re-i": _st("integrate", "A6", needs=["facts"], makes=["arch"],
                          run={"batch": "integrate"})}  # fmt: skip
    repo, cp = _repo(tmp_path, CORE[:3], skills)
    done: set[str] = set()

    def status(_ws: Any, _cfg: Any, o: Any) -> dict[str, Any]:
        left = [] if "program" in done else [{"subject": "program"}]
        return {"left": left, "order": [r["subject"] for r in left], "blocked": [],
                "waiting": [], "given_up": [], "done": len(done), "variables": True,
                "fixpoint": not left}  # fmt: skip

    monkeypatch.setattr(batch, "_left_status", status)
    monkeypatch.setattr(batch, "progress", lambda _ws: ())  # (the write is not seen)
    fake = Fake()
    fake.on_session = lambda _t: done.add("program")
    assert _go(ws, repo, cp, fake) == 0
    assert not [e for e in state.events(ws.root) if e["event"] == "unit_failed"]


def test_two_runs_on_one_workspace(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    repo, cp = _repo(tmp_path, CORE, SKILLS)
    lock = state.run_dir(ws.root) / "lock"
    lock.parent.mkdir(parents=True)
    import os  # noqa: PLC0415

    lock.write_text(json.dumps({"pid": os.getpid(), "at": "now"}))
    with pytest.raises(runner.RunError, match=f"a run \\(pid {os.getpid()}"):
        _go(ws, repo, cp, Fake())
    lock.write_text(json.dumps({"pid": 999999999, "at": "then"}))  # a dead holder's: taken over
    assert _go(ws, repo, cp, Fake()) == 0
    assert not lock.exists()


def test_heavy_analyses_take_turns(tmp_path: Path) -> None:
    """Two processes under one queue never hold it together; without the queue nothing waits."""
    import os  # noqa: PLC0415
    import subprocess  # noqa: PLC0415
    import sys  # noqa: PLC0415

    code = ("import sys, time; from pathlib import Path; from rc64.fullrun import turn; "
            "turn.take(sys.argv[2]); log = open(sys.argv[1], 'a', buffering=1); "
            "log.write('in\\n'); time.sleep(0.3); log.write('out\\n')")  # fmt: skip

    def two(log: Path, command: str, env: dict[str, str]) -> list[str]:
        ps = [subprocess.Popen([sys.executable, "-c", code, str(log), command],
                               env=env, stderr=subprocess.DEVNULL) for _ in range(2)]  # fmt: skip
        assert [p.wait(timeout=30) for p in ps] == [0, 0]
        return log.read_text().split()

    env = {k: v for k, v in os.environ.items() if not k.startswith("RC64_RUN_QUEUE")}
    queued = {**env, "RC64_RUN_QUEUE": str(tmp_path / "q" / "analysis.lock")}
    assert two(tmp_path / "a", "analyze", queued) == ["in", "out", "in", "out"]
    held = {**queued, "RC64_RUN_QUEUE_HELD": "1"}
    assert len(two(tmp_path / "b", "analyze", held)) == 4  # (a holder's own child: no deadlock)


def test_a_session_that_writes_nothing_is_not_done(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    ws.semantics_path.write_text("{}")
    d = _st("overview", "A2", needs=["facts"], makes=["overview"],
            run={"session": "/re-a {ws}", "writes": "overview"})  # fmt: skip
    repo, cp = _repo(tmp_path, CORE, {"re-a": d, "re-b": SKILLS["re-b"]})
    fake = Fake()
    assert _go(ws, repo, cp, fake) == runner.EXIT_FAILED
    assert dict(_kinds(ws))["overview"] == "failed" and len(fake.prompts) == 3
    fake2 = Fake()
    fake2.on_session = lambda _t: ws.semantics_path.write_text(
        json.dumps({"_program": {"overview": {"version": 1}}})
    )
    assert _go(ws, repo, cp, fake2) == 0
    assert dict(_kinds(ws))["overview"] == "done"


def test_a_question_with_no_attempt_left_starts_no_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _ws(tmp_path)
    ws.semantics_path.write_text("{}")
    d = _st("overview", "A2", needs=["facts"], makes=["overview"],
            run={"session": "/re-a {ws}", "writes": "overview", "probe": ["x"],
                 "skip": ["skip"]})  # fmt: skip
    repo, cp = _repo(tmp_path, CORE, {"re-a": d, "re-b": SKILLS["re-b"]})
    said = ["ask", "ask", "given_up"]
    monkeypatch.setattr(estimate, "probed", lambda *_a: {
        "answer": said.pop(0) if len(said) > 1 else said[0]})  # fmt: skip
    fake = Fake()
    assert _go(ws, repo, cp, fake) == runner.EXIT_FAILED
    assert dict(_kinds(ws))["overview"] == "failed" and len(fake.prompts) < 3


def test_an_outage_blames_no_unit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = _ws(tmp_path)
    skills = {"re-v": _st("variables", "A4", needs=["facts"], makes=["variables"],
                          run={"batch": "variables"})}  # fmt: skip
    repo, cp = _repo(tmp_path, CORE[:3], skills)
    u = Units("none")
    monkeypatch.setattr(batch, "_left_status", u.status)
    monkeypatch.setattr(batch, "progress", lambda _ws: (tuple(sorted(u.done)),))
    assert _go(ws, repo, cp, Fake(sessions=["error"] * 20)) == runner.EXIT_FAILED
    evs = state.events(ws.root)
    assert not [e for e in evs if e["event"] == "unit_failed"]
    assert dict(_kinds(ws))["variables"] == "failed"
    # two failed sessions, then the service is back: the pass goes on by itself
    fake = Fake(sessions=["error", "error"])
    fake.on_session = lambda t: None if len(fake.prompts) < 3 else u.session(t)
    assert _go(ws, repo, cp, fake) == 0
    assert len(u.done) == 4


# ---- what needs no model is written without a session ---------------------------------


def test_carries_are_written_before_and_after_sessions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`ai batch carry` runs before the first session and after each one, so an architect write
    that moves every packet starts no second session."""
    ws = _ws(tmp_path)
    skills = {"re-i": _st("integrate", "A6", needs=["facts"], makes=["arch"],
                          run={"batch": "integrate"})}  # fmt: skip
    repo, cp = _repo(tmp_path, CORE[:3], skills)
    now = {"asked": False, "moved": False, "carries": 0}

    def status(_ws: Any, _cfg: Any, _o: Any) -> dict[str, Any]:
        left = [{"subject": "program"}] if not now["asked"] or now["moved"] else []
        return {"left": left, "order": [r["subject"] for r in left], "blocked": [],
                "waiting": [], "given_up": [], "done": int(not left), "variables": True,
                "fixpoint": not left}  # fmt: skip

    class Carrying(Fake):
        def __call__(self, cmd: list[str], **kw: Any) -> Any:
            if "carry" in cmd:
                assert cmd[cmd.index("--pass") + 1] == "all"
                now["carries"] += 1
                now["moved"] = False
            return super().__call__(cmd, **kw)

    monkeypatch.setattr(batch, "_left_status", status)
    monkeypatch.setattr(batch, "progress", lambda _ws: (now["asked"],))
    fake = Carrying()
    fake.on_session = lambda _t: now.update(asked=True, moved=True)
    assert _go(ws, repo, cp, fake) == 0
    assert len(fake.prompts) == 1 and now["carries"] == 2


def test_status_shows_what_a_finished_stage_settled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from rc64 import cli_pipeline  # noqa: PLC0415
    from rc64.cli import main  # noqa: PLC0415

    ws = _ws(tmp_path)
    state.append(ws.root, "r", "-", "run")
    old = {"done": 58, "left": 16, "waiting": 0, "given_up": 0}
    monkeypatch.setattr(Workspace, "facts_stale", lambda _s: False)
    monkeypatch.setattr(cli_pipeline, "_units", lambda *_a: dict(old))

    def line() -> str:
        capsys.readouterr()
        assert main(["pipeline", "status", str(ws.root)]) == 0
        out = capsys.readouterr().out
        return next(x for x in out.splitlines() if x.split()[0] == "variables")

    state.append(ws.root, "r", "variables", "start")
    assert "units done 58, left 16" in line()
    state.append(ws.root, "r", "variables", "done")  # (an event from before the counts)
    assert "units done 74, left 0" in line() and "16 moved since" in line()
    state.append(ws.root, "r", "variables", "done",
                 units={"done": 73, "left": 0, "waiting": 0, "given_up": 1})  # fmt: skip
    assert "units done 73, left 0, waiting 0, given up 1" in line()


# ---- what a stage owes and what it finds stored ----------------------------------------------


def test_stored_units_and_tests_need_no_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stored answer is written by the stage's `hit` steps, the settled pass runs its `then`
    steps, and a unit those open again (a refuted test's fix round) goes to one session."""
    ws = _ws(tmp_path)
    skills = {"re-d": _st("doc-writer", "A9", needs=["facts"], makes=["arch"], run={
        "batch": "docs", "hit": [{"argv": ["write", "{name}"]}],
        "then": [{"argv": ["test", "{ws}"]}]})}  # fmt: skip
    repo, cp = _repo(tmp_path, CORE[:3], skills)
    left = {"doc:a": True, "doc:b": True}  # (subject: stored)
    tests: list[int] = []

    def status(_ws: Any, _cfg: Any, _o: Any) -> dict[str, Any]:
        rows = [{"subject": u, **({"write_only": True} if w else {})} for u, w in left.items()]
        return {"left": rows, "order": list(left), "blocked": [], "waiting": [], "given_up": [],
                "done": 2 - len(rows), "variables": True, "fixpoint": not rows}  # fmt: skip

    class Steps(Fake):
        def __call__(self, cmd: list[str], **kw: Any) -> Any:
            if "write" in cmd:
                left.pop("doc:" + cmd[-1])
            if "test" in cmd:
                tests.append(1)
                if len(tests) == 1:
                    left["doc:b"] = False  # refuted: asked again
            return super().__call__(cmd, **kw)

    monkeypatch.setattr(batch, "_left_status", status)
    monkeypatch.setattr(batch, "progress", lambda _ws: tuple(left))
    fake = Steps()
    fake.on_session = lambda _t: left.clear()
    assert _go(ws, repo, cp, fake) == 0
    assert [a for a in fake.ran if a[0] == "write"] == [["write", "a"], ["write", "b"]]
    assert len(fake.prompts) == 1 and len(tests) == 2
    assert dict(_kinds(ws))["doc-writer"] == "done"


def test_a_probe_that_finds_nothing_to_do(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from rc64.fullrun import estimate  # noqa: PLC0415

    ws = _ws(tmp_path)
    skills = {"re-s": _st("sound", "A11a", needs=["facts"], makes=["arch"], run={
        "session": "/re-s {ws}", "probe": ["p"], "skip": ["silent"],
        "writes": "sound"})}  # fmt: skip
    repo, cp = _repo(tmp_path, CORE[:3], skills)
    monkeypatch.setattr(estimate, "probed", lambda *_a: {"answer": "silent"})
    fake = Fake()
    assert _go(ws, repo, cp, fake) == 0
    assert not fake.prompts and dict(_kinds(ws))["sound"] == "done"


DEEP = {**_st("deep-rewrite", "A8a", needs=["facts"], makes=["deep"], run={
    "session": "/re-deep {ws}", "probe": ["p"], "skip": ["moved"], "refuse": ["too_large"],
    "settled": ["written"], "tries": 2,
    "then": [{"argv": ["build", "{ws}"]}]}), "flag": "deep"}  # fmt: skip


def _probe(monkeypatch: pytest.MonkeyPatch, *says: dict[str, str]) -> None:
    from rc64.fullrun import estimate  # noqa: PLC0415

    left = list(says)
    monkeypatch.setattr(estimate, "probed", lambda *_a: left.pop(0) if left[1:] else left[0])


def test_a_stage_that_is_asked_for(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = _ws(tmp_path)
    repo, cp = _repo(tmp_path, CORE[:3], {"re-deep": DEEP})
    cat = stages.find(repo, cp)

    def now() -> str:
        return str(state.stage_states(state.events(ws.root), cat)["deep-rewrite"]["state"])

    fake = Fake()
    assert _go(ws, repo, cp, fake) == 0
    assert not fake.prompts and now() == "off" and dict(_kinds(ws))["finish"] == "done"
    # asked for, cut off by a limit, resumed without being asked again
    _probe(monkeypatch, {"answer": "ask"}, {"answer": "ask"}, {"answer": "written"})
    fake = Fake(sessions=["limit"])
    assert _go(ws, repo, cp, fake, deep=True, wait=False) == 5
    fake = Fake()
    _probe(monkeypatch, {"answer": "ask"}, {"answer": "ask"}, {"answer": "written"})
    assert _go(ws, repo, cp, fake) == 0
    assert len(fake.prompts) == 2  # (a session that leaves files is followed by another)
    assert now() == "done" and [a[0] for a in fake.ran] == ["build", "verify", "docs"]
    # and taken back
    assert _go(ws, repo, cp, Fake(), deep=False, from_stage="deep-rewrite") == 0
    assert now() == "off"


def test_a_probe_that_refuses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = _ws(tmp_path)
    repo, cp = _repo(tmp_path, CORE[:3], {"re-deep": DEEP})
    _probe(monkeypatch, {"answer": "too_large", "why": "2,000,000 of 1,000,000"})
    fake = Fake()
    # no release without the stage that makes it one
    assert _go(ws, repo, cp, fake, deep=True) == 1
    assert not fake.prompts and "finish" not in dict(_kinds(ws))
    ev = [e for e in state.events(ws.root) if e["event"] == "skipped"]
    assert {e["why"] for e in ev} == {"2,000,000 of 1,000,000"}


def test_a_stage_with_more_than_one_session_of_work_goes_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from rc64.fullrun import estimate  # noqa: PLC0415

    ws = _ws(tmp_path)
    repo, cp = _repo(tmp_path, CORE[:3], {"re-deep": DEEP})
    fake = Fake()

    def says(*_a: Any) -> dict[str, Any]:  # (each session answers 300)
        left = 900 - 300 * len(fake.prompts)
        return {"answer": "ask" if left else "written", "left": left}

    monkeypatch.setattr(estimate, "probed", says)
    assert _go(ws, repo, cp, fake, deep=True) == 0
    assert len(fake.prompts) == 3 and dict(_kinds(ws))["deep-rewrite"] == "done"


def test_a_flag_nobody_knows_is_refused(tmp_path: Path) -> None:
    repo, cp = _repo(tmp_path, CORE[:3], {"re-deep": {**DEEP, "flag": "wide"}})
    cat = stages.find(repo, cp)
    assert "deep-rewrite" not in cat.by_name() and "`flag`" in cat.problems[0]


def test_a_page_written_from_the_store_is_progress(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    ws.semantics_path.write_text(json.dumps({"_program": {"docs": {"bugs": {"version": 1}}}}))
    before = batch.progress(ws)
    ws.semantics_path.write_text(json.dumps({"_program": {"docs": {"bugs": {"version": 2}}}}))
    assert batch.progress(ws) != before


def test_every_declared_step_is_a_command_given_the_workspace() -> None:
    """The real parser takes each step of the real stages, with the workspace where it belongs."""
    from rc64.cli import build_parser  # noqa: PLC0415

    vals = {"ws": "/w", "run": "r1", "repo": "/repo"}
    names = {"bug-hunt": "r:$1000", "doc-writer": "workings"}
    for s in stages.find(REAL_REPO).order:
        steps = [x["argv"] for k in ("rc64", "hit", "then") for x in s.run.get(k, [])]
        steps += [s.run["probe"]] if s.run.get("probe") else []
        for argv in steps:
            name = names.get(s.name, "")
            got = build_parser().parse_args(stages.fill(argv, {**vals, "name": name}))
            assert "/w" in [getattr(got, k, None) for k in ("workspace", "source")], argv


def test_the_whole_program_pass_is_estimated_from_what_it_must_settle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from rc64 import cli_triage  # noqa: PLC0415
    from rc64.ai import reconcile  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415
    from rc64.fullrun import estimate  # noqa: PLC0415

    def triaged(_ws: Any, what: str, subjects: list[str]) -> dict[str, Any]:
        rows = [{"do": "question", "full": (3, 6000), "triage": (1, 700)} for _ in subjects]
        return {"rows": rows, "triage": [len(rows), 700 * len(rows)]}

    units = {"routines": [{"subject": f"r:${n}"} for n in range(10)], "variables": [], "data": []}
    monkeypatch.setattr(reconcile, "gather", lambda *_a: units)
    monkeypatch.setattr(Facts, "load", lambda *_a: None)
    monkeypatch.setattr(cli_triage, "estimate", triaged)
    s = stages.find(REAL_REPO).by_name()["integrate"]
    grows = s.estimate["grows"]
    got = estimate.settling(_ws(tmp_path), s)
    assert got["split"] == {"question": 10}
    assert got["calls"] == round((10 + 0.2 * 30) * grows)
    assert got["output"] == round((7000 + 0.2 * 60000) * grows)


def test_a_stage_missing_in_an_earlier_run_and_built_since_is_pending(tmp_path: Path) -> None:
    from rc64.fullrun import state  # noqa: PLC0415

    skills = {"re-x": _st("extra", "A9", needs=["facts"], makes=["x"], run={"batch": "data"})}
    repo, cp = _repo(tmp_path, CORE[:2], skills)
    cat = stages.find(repo, cp)
    evs = [{"event": "run"}, {"event": "missing", "stage": "extra"}]
    assert state.stage_states(evs, cat)["extra"]["state"] == "pending"

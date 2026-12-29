"""Tiers per task, the plan and the escalation ladder, on the shipped tier file,
tier files written here and test programs from tests/data/programs/."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import run
from rc64.ai import calls, plan, tiers
from rc64.cli import main

SHIPPED = json.loads(tiers.DEFAULT.read_text())


def _file(tmp: Path, edit: Any = None) -> Path:
    raw = json.loads(json.dumps(SHIPPED))
    if edit is not None:
        edit(raw)
    p = tmp / "tiers.json"
    p.write_text(json.dumps(raw))
    return p


def test_owner_mapping() -> None:
    cfg = plan.load_tiers()
    t = cfg.by_name
    assert [x.name for x in cfg.tiers] == list(tiers.TIER_NAMES)
    for n in ("trivial", "low", "medium", "hard"):
        assert (t[n].model_id, t[n].agent_model) == ("claude-opus-5-6", "opus")
    assert [t[n].effort for n in ("trivial", "low", "medium", "hard")] == [
        "low",
        "low",
        "medium",
        "high",
    ]
    assert t["extreme"].effort == "high"
    assert t["hard"].effort == "high" and t["hard"].attempts == 2
    x = t["extreme"]
    assert (x.model_id, x.agent_model, x.start, x.attempts) == (
        "claude-fable-5-2",
        "fable",
        None,
        1,
    )
    # scores never reach an escalation-only tier
    assert cfg.for_score(10_000).name == "hard" and cfg.for_score(0).name == "trivial"


@pytest.mark.parametrize(
    ("edit", "says"),
    [
        (lambda r: r["tiers"].reverse(), "in that order"),
        (lambda r: r["tiers"][1].update(model="gpt"), "not in `models`"),
        (lambda r: r["tiers"][1].update(effort="huge"), "effort"),
        (lambda r: r["tiers"][2].update({"from": 1}), "`from`"),
        (lambda r: r["tiers"][0].update(attempts=0), "attempts"),
        (lambda r: r["kinds"]["routine"]["weights"].update(mood={"each": 1}), "no measure"),
        (lambda r: r["kinds"]["data"]["weights"].update(bytes={"each": 1, "bands": []}), "bands"),
        (lambda r: r["kinds"].pop("island"), "island"),
    ],
)
def test_bad_files_refused(tmp_path: Path, edit: Any, says: str) -> None:
    with pytest.raises(tiers.TierError, match=says):
        plan.load_tiers(_file(tmp_path, edit))


def test_points() -> None:
    assert tiers.points({"each": 2, "cap": 3}, 5) == 3
    assert tiers.points({"each": 2}, 5) == 10
    bands = {"bands": [[1, 0], [12, 1], [30, 2]]}
    assert [tiers.points(bands, v) for v in (0, 11, 12, 29, 300)] == [0, 0, 1, 1, 2]


def _ladder(start: str, outcomes: list[str]) -> tiers.Ladder:
    cfg = plan.load_tiers()
    lad = tiers.Ladder(start)
    for o in outcomes:
        tiers.step(cfg, lad, o)
    return lad


def test_up_one_tier_on_each_failure_below_hard() -> None:
    assert _ladder("low", ["refused"]).tier == "medium"
    assert _ladder("trivial", ["disagree"]).tier == "low"
    assert _ladder("medium", ["unknown"]).tier == "hard"
    lad = _ladder("low", ["error", "error"])  # a call that did not finish never escalates
    assert (lad.tier, lad.failures, lad.state) == ("low", 0, "open")


def test_fable_only_after_two_failures_at_hard_and_once() -> None:
    assert _ladder("hard", ["refused"]).tier == "hard"
    assert _ladder("hard", ["refused", "disagree"]).tier == "extreme"
    lad = _ladder("hard", ["refused", "refused", "unknown"])
    assert lad.state == "given_up"
    with pytest.raises(tiers.TierError, match="given up"):
        tiers.step(plan.load_tiers(), lad, "accepted")
    with pytest.raises(tiers.TierError, match="done"):
        _ladder("low", ["accepted", "refused"])
    with pytest.raises(tiers.TierError, match="outcome"):
        _ladder("low", ["maybe"])


# ---- on workspaces ----------------------------------------------------------------------------


@needs_kickass
def test_leaf_and_dispatcher() -> None:
    r = run("table_dispatch_six")
    assert r.gate == "PASS"
    rows = {x["subject"]: x for x in plan.build(r.ws, plan.load_tiers(), ["routine"])}
    disp = max(rows.values(), key=lambda x: x["score"])  # the routine with the indirect jump
    rows.pop(disp["subject"])
    assert any(x["measure"] == "indirect_guessed" for x in disp["reasons"])
    assert all(x["tier"] == "trivial" and not x["reasons"] for x in rows.values())
    assert disp["score"] > max(x["score"] for x in rows.values())


@needs_kickass
def test_patched_code() -> None:
    r = run("patched_jsr")
    rows = plan.build(r.ws, plan.load_tiers(), ["routine"])
    got = [x for row in rows for x in row["reasons"] if x["measure"] == "patched"]
    assert got and got[0]["value"] >= 1


@needs_kickass
def test_interrupt_handler_and_determinism(capsys: pytest.CaptureFixture[str]) -> None:
    r = run("irq_framed_dispatch")
    rows = plan.build(r.ws, plan.load_tiers(), ["routine"])
    measures = {x["measure"] for row in rows for x in row["reasons"]}
    assert {"handler", "irq_side"} <= measures
    outs = []
    for _ in range(2):
        assert main(["ai", "plan", str(r.ws.root), "--json"]) == 0
        outs.append(capsys.readouterr().out)
    assert outs[0] == outs[1]
    got = json.loads(outs[0])
    assert sum(got["distribution"]["routine"].values()) == len(rows)


@needs_kickass
def test_another_model_for_a_tier(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def edit(raw: dict[str, Any]) -> None:
        raw["models"]["other"] = {"id": "claude-other-1", "agent": "other"}
        for t in raw["tiers"]:
            if t["name"] == "trivial":
                t["model"] = "other"

    r = run("irq_framed_dispatch")
    tf = _file(tmp_path, edit)
    assert main(["ai", "plan", str(r.ws.root), "--tiers", str(tf), "--kind", "routine"]) == 0
    out = capsys.readouterr().out
    assert "trivial  claude-other-1 low" in out


@needs_kickass
def test_outcomes_escalate_log_and_resume(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    r = run("table_dispatch_six")
    ws = tmp_path / "ws"
    shutil.copytree(r.ws.root, ws)
    rows = plan.build(r.ws, plan.load_tiers(), ["routine"])
    leaf = next(x["subject"] for x in rows if x["tier"] == "trivial")
    base = ["ai", "outcome", str(ws), "--subject", leaf, "--run", "t"]
    tok = '{"output": 100}'
    assert main([*base, "--outcome", "refused", "--tokens", tok, "--evidence", "bad name"]) == 0
    assert "next low" in capsys.readouterr().out
    # resumed: a fresh plan reads the log
    assert main(["ai", "plan", str(ws), "--subject", leaf, "--json"]) == 0
    row = json.loads(capsys.readouterr().out)
    assert (row["tier"], row["base_tier"], row["attempts_made"]) == ("low", "trivial", 1)
    for o in ("refused", "error", "unknown", "disagree", "refused"):
        assert main([*base, "--outcome", o, "--tokens", tok]) == 0
    assert "next extreme" in capsys.readouterr().out.splitlines()[-1]
    assert main([*base, "--outcome", "unknown", "--evidence", "no idea"]) == 0
    assert "given up" in capsys.readouterr().out
    assert main([*base, "--outcome", "accepted"]) == 1  # refused: the task is given up
    (gone,) = tiers.read_jsonl(tiers.unknowns_path(ws))
    assert gone["subject"] == leaf and gone["evidence"] == ["bad name", "no idea"]
    fails = [a for a in gone["attempts"] if a["outcome"] != "error"]
    assert [a["tier"] for a in fails] == ["trivial", "low", "medium", "hard", "hard", "extreme"]
    rep = calls.report(calls.read(calls.log_path(ws)))["t"]
    assert rep["tiers"]["trivial"]["calls"] == 1
    assert rep["tiers"]["trivial"]["tokens"]["output"] == 100
    assert rep["tiers"]["extreme"]["calls"] == 1
    assert rep["by_outcome"]["disagree"] == 1
    assert "extreme / claude-fable-5-2 / high" in rep["live"]
    assert main(["ai", "cost", str(ws)]) == 0
    assert "tier hard: 2 calls" in capsys.readouterr().out


def _ev(kind: str, subject: str, outcome: str, key: str | None) -> dict[str, Any]:
    e = {"kind": kind, "subject": subject, "tier": "medium", "outcome": outcome}
    if key is not None:
        e["key"] = key
    return e


def test_series_per_kind_and_key() -> None:
    cfg = tiers.load()
    log = [
        _ev("overview", "program", "accepted", "k1"),
        _ev("research", "program", "refused", "r1"),
        _ev("overview", "program", "refused", "k2"),
    ]
    # the overview's k1 series is done; k2 is open with one failure; research is its own task
    assert tiers.fold(cfg, "medium", tiers.series(log, "overview", "program", "k1")).state == "done"
    k2 = tiers.fold(cfg, "medium", tiers.series(log, "overview", "program", "k2"))
    assert k2.state == "open" and k2.tier == "hard"
    assert tiers.series(log, "overview", "program", "k3") == []
    assert [e["key"] for e in tiers.series(log, "research", "program")] == ["r1"]
    # with no key: the attempts of the last attempt's key
    assert [e["key"] for e in tiers.series(log, "overview", "program")] == ["k2"]
    # events without a key (routine tasks, older logs) stay one series
    old = [_ev("routine", "r:$1000", "refused", None), _ev("routine", "r:$1000", "refused", None)]
    assert len(tiers.series(old, "routine", "r:$1000")) == 2


def test_a_reopened_task_starts_a_new_series(tmp_path: Path) -> None:
    """A done answer that today's checks refuse is asked again under the same key."""
    cfg = tiers.load()
    task = {"kind": "routine", "subject": "r:$1000", "base_tier": "low", "agent": "x",
            "score": 1, "reasons": []}  # fmt: skip
    ev, lad = tiers.attempt(cfg, tmp_path, task, [], "accepted", key="k1")
    assert lad.state == "done"
    with pytest.raises(tiers.TierError, match="done"):
        tiers.attempt(cfg, tmp_path, task, [ev], "accepted", key="k1")
    again, lad = tiers.attempt(cfg, tmp_path, task, [ev], "accepted", key="k1", reopen=True)
    assert lad.state == "done" and again["reopen"]
    log = tiers.read_jsonl(tiers.state_path(tmp_path))
    assert tiers.series(log, "routine", "r:$1000", "k1") == [again]
    # with no key (the queue, the settle) the series starts at the reopen too, and folds
    assert tiers.series(log, "routine", "r:$1000") == [again]


def test_a_naming_reopen_folds_without_a_key() -> None:
    """accepted, a name-twice `disagree` reopen, accepted again: done, with or without a key."""
    cfg = tiers.load()
    log = [_ev("routine", "r:$1000", "accepted", "k1"),
           {**_ev("routine", "r:$1000", "disagree", "k1"), "reopen": True},
           _ev("routine", "r:$1000", "accepted", "k1")]  # fmt: skip
    for key in ("k1", None):
        mine = tiers.series(log, "routine", "r:$1000", key)
        assert len(mine) == 2
        assert tiers.fold(cfg, "medium", mine).state == "done"


def test_series_without_a_key_starts_at_a_reopen() -> None:
    from rc64.ai import tiers as t

    ev: list[dict[str, Any]] = [
          {"subject": "r:$1", "kind": "routine", "key": "k", "outcome": "accepted"},
          {"subject": "r:$1", "kind": "routine", "key": "k", "outcome": "disagree", "reopen": True},
          {"subject": "r:$1", "kind": "routine", "key": "k", "outcome": "accepted"}]  # fmt: skip
    assert t.series(ev, "routine", "r:$1") == ev[1:] == t.series(ev, "routine", "r:$1", "k")

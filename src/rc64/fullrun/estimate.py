"""The estimate stated before each stage.

`rc64` stages make no model call: the last measured time is given. A batch stage gives the units
left (and how many only need writing), the sessions, and for routines, variables and data the
triage's split per unit (`hit`, `carry`, `question`, `reask`, `first`); a session stage gives its
probe's `hit`, `ask` or `skip`. Calls and output tokens per asking unit come from the answer
store's own history for the stage's tasks (live answers per unit, mean output per answer), else
from the stage's declared `per_unit` measure. Session tokens come from the call log. An estimate
never stops a run: what cannot be known yet is said so.
"""

from __future__ import annotations

import json
import math
import subprocess
import sys
from collections import Counter
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

from rc64.fullrun import state
from rc64.fullrun.stages import Stage, fill
from rc64.store.workspace import Workspace

SESSION_TASKS = ("routine-batch", "stage-session")
TRIAGED = ("routines", "variables", "data")
YES = 0.2  # triage questions that say yes and add their re-ask (paperplanes: 4 of 20)


def per_unit(ws: Workspace | None, s: Stage) -> tuple[float, int, str]:
    """Calls and output tokens per asking unit, and where they come from."""
    tasks = s.estimate.get("tasks") or []
    dflt = s.estimate.get("per_unit") or {}
    if ws is not None and tasks:
        from rc64.ai import answers  # noqa: PLC0415

        try:
            recs = answers.Store(answers.store_path(ws.root)).records()
        except (OSError, answers.AnswerError):
            recs = []
        live = [r for r in recs if r.get("source") == "live"
                and any(fnmatchcase(str(r.get("task")), t) for t in tasks)]  # fmt: skip
        units = {(r.get("task"), r.get("subject")) for r in live
                 if fnmatchcase(str(r.get("task")), tasks[0])}  # fmt: skip
        if len(units) >= 3:
            out = sum((r.get("tokens") or {}).get("output", 0) for r in live)
            n = len(live) / len(units)
            return n, round(out / len(units)), f"the store's {len(live)} live answers"
    return float(dflt.get("calls", 1)), int(dflt.get("output", 0)), "the stage's measure"


def session_tokens(ws: Workspace | None) -> int | None:
    """The mean input-side tokens (cache read included) of an orchestrating session."""
    if ws is None:
        return None
    from rc64.ai import calls  # noqa: PLC0415

    got = [c for c in calls.read(calls.log_path(ws.root)) if c.get("task") in SESSION_TASKS]
    if not got:
        return None
    tot = sum(sum((c.get("tokens") or {}).values()) for c in got)
    return round(tot / len(got))


def probe(ws: Workspace, s: Stage, repo: Path) -> str | None:
    """The answer of the stage's probe, or None."""
    return probed(ws, s, repo).get("answer")


def probed(ws: Workspace, s: Stage, repo: Path) -> dict[str, Any]:
    """All the stage's probe says (`{}`: no probe, or it failed); `answer` is a string."""
    argv = s.run.get("probe")
    if not argv:
        return {}
    vals = {"ws": str(ws.root), "run": "estimate", "repo": str(repo)}
    try:
        p = subprocess.run([sys.executable, "-m", "rc64.cli", *fill(argv, vals)],
                           cwd=repo, capture_output=True, text=True, check=False,
                           timeout=600)  # fmt: skip
        got = json.loads(p.stdout)
        return {**got, "answer": str(got.get("answer") or "")}
    except (ValueError, OSError, subprocess.SubprocessError, TypeError):
        return {}


def _batch_units(ws: Workspace, s: Stage, exclude: set[str]) -> dict[str, Any]:
    from rc64.ai import batch, plan  # noqa: PLC0415

    o = batch.Options(pass_=s.run["batch"], exclude=exclude)
    st = batch.left_status(ws, plan.load_tiers(None), o)
    out = {"left": [r["subject"] for r in st["left"] + st.get("blocked", [])],
           "write_only": sum(1 for r in st["left"] if r.get("write_only")),
           "waiting": len(st.get("waiting", [])), "given_up": len(st.get("given_up", [])),
           "done": st.get("done", 0)}  # fmt: skip
    if s.run["batch"] in TRIAGED and out["left"]:
        from rc64.cli_triage import estimate as triage_estimate  # noqa: PLC0415

        try:
            e = triage_estimate(ws, s.run["batch"], out["left"])
            out["split"] = dict(Counter(r["do"] for r in e["rows"]))
            out["triage"] = list(e["triage"])  # (calls, output) of the moved answers
        except Exception as exc:  # noqa: BLE001 (an estimate never stops a run)
            out["split_error"] = str(exc)[:200]
    return out


def settling(ws: Workspace, s: Stage) -> dict[str, Any]:
    """What the whole-program pass has to settle first: the reconciliation set
    through the triage, a share of its questions saying yes, times the stage's measured growth
    (what settling and the architect's own answer move in turn)."""
    from rc64.ai import reconcile  # noqa: PLC0415
    from rc64.cli_triage import estimate as triage_estimate  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415

    got = reconcile.gather(ws, Facts.load(ws))
    split: Counter[str] = Counter()
    calls = out = 0.0
    for what in TRIAGED:
        subjects = [r["subject"] for r in got[what]]
        if not subjects:
            continue
        e = triage_estimate(ws, what, subjects)
        split.update(r["do"] for r in e["rows"])
        ask = [r["full"] for r in e["rows"] if r["do"] == "question"]
        calls += e["triage"][0] + YES * sum(f[0] for f in ask)
        out += e["triage"][1] + YES * sum(f[1] for f in ask)
    grows = float(s.estimate.get("grows", 1))
    return {"split": dict(split), "calls": round(calls * grows), "output": round(out * grows),
            "grows": grows}  # fmt: skip


def stage(ws: Workspace | None, s: Stage, evs: list[dict[str, Any]], per_batch: int,
          repo: Path, exclude: set[str] | None = None) -> dict[str, Any]:  # fmt: skip
    """The estimate of one stage: `calls`, `output`, `sessions`, `seconds` and `lines`."""
    secs = state.seconds(evs, s.name)
    took = f"; last took {secs:.0f} s" if secs else ""
    e: dict[str, Any] = {"calls": 0, "output": 0, "sessions": 0, "seconds": secs}
    if s.kind in ("load", "rc64"):
        e["lines"] = [f"{s.name}: no model calls{took}"]
        return e
    if ws is None or not ws.exists() or ws.facts_stale():
        e["lines"] = [f"{s.name}: not known before the static analysis has run"]
        e["calls"] = None
        return e
    calls_per, out_per, basis = per_unit(ws, s)
    sess = session_tokens(ws)
    sess_txt = f", about {sess:,} tokens each (mean of the call log)" if sess else ""
    try:
        if s.kind == "session":
            got = probed(ws, s, repo)
            ans = got.get("answer")
            if ans and ans in [*s.run.get("skip", []), *s.run.get("refuse", [])]:
                why = f" ({got['why']})" if got.get("why") else ""
                e["lines"] = [f"{s.name}: the probe says {ans}{why}: no session and no model "
                              "calls"]  # fmt: skip
                return e
            if got.get("tokens_out"):  # (the probe measured this program)
                out_per, basis = int(got["tokens_out"]), (
                    f"measured on this program, with {got.get('tokens_in', 0):,} to read, "
                    f"{got.get('model')} at {got.get('effort')}")  # fmt: skip
            asks = 0 if ans in ("hit", "skip") else 1
            e.update(calls=round(asks * calls_per), output=asks * out_per, sessions=1)
            said = f"the store says {ans}" if ans else "no probe"
            e["lines"] = [f"{s.name}: {said}; about {e['calls']} "
                          f"model call(s), {e['output']:,} output tokens ({basis}); one "
                          f"session{sess_txt}{took}"]  # fmt: skip
            return e
        u = _batch_units(ws, s, exclude or set())
        split = u.get("split") or {}
        left = len(u["left"])
        tc, to = u.get("triage") or (0, 0)
        if split:  # (moved answers at the triage's own cost; first asks at the measure)
            asks = split.get("first", 0)
        else:
            asks, tc, to = left - u["write_only"], 0, 0
        e.update(calls=round(asks * calls_per) + tc, output=asks * out_per + to,
                 sessions=math.ceil(left / max(1, per_batch)) if left else 0)  # fmt: skip
        if s.run["batch"] == "integrate" and left:
            r = settling(ws, s)
            e.update(calls=e["calls"] + r["calls"], output=e["output"] + r["output"])
            n = ", ".join(f"{k} {v}" for k, v in sorted(r["split"].items())) or "none"
            e["lines"] = [
                f"{s.name}: units to settle first: {n} (as they stand now; the passes before it "
                f"may add some); done {u['done']}",
                f"{s.name}: about {e['calls']} model calls and {e['output']:,} output tokens "
                f"({r['calls']} calls to settle them, with {YES:.0%} of the questions saying yes "
                f"and a measured growth of {r['grows']:g}; the rest the program's own answers, "
                f"from {basis}); {e['sessions']} session(s){sess_txt}{took}",
            ]  # fmt: skip
            return e
        how = ", ".join(f"{k} {v}" for k, v in sorted(split.items())) or "no triage split"
        e["lines"] = [
            f"{s.name}: {left} left ({u['write_only']} only to write; {how}); done "
            f"{u['done']}, waiting {u['waiting']}, given up {u['given_up']}",
            f"{s.name}: about {e['calls']} model calls and {e['output']:,} output tokens "
            f"(moved answers at the triage's estimate; a first ask {calls_per:.1f} calls and "
            f"{out_per:,} output tokens, from {basis}); {e['sessions']} session(s)"
            f"{sess_txt}{took}",
        ]  # fmt: skip
    except Exception as exc:  # noqa: BLE001 (an estimate never stops a run)
        e["lines"] = [f"{s.name}: estimate not made ({str(exc)[:200]})"]
        e["calls"] = None
    return e

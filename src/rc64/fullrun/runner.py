"""The whole run: every stage not done, in order, unattended.

Per stage: skip it when done (its `done` stands), missing (planned) or blocked (a needed product
whose maker did not finish this run); else state the estimate, run it by kind (`load`, `rc64`
steps, a `batch` pass, a `session`), and record the outcome. A usage limit waits for the reset
(or, with `wait` off, stops the run with exit 5); a session budget stops it with exit 0; a
stuck batch has its units run alone and a unit that makes no progress alone is left out
(`unit_failed`). Everything the run decides is in `.rc64/run/events.jsonl`; what a pass has done
is in the workspace, so a run started again resumes where the last one stopped.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rc64 import restore
from rc64.ai import batch, calls
from rc64.fullrun import estimate, report, session, stages, state
from rc64.fullrun.stages import Catalog, Stage
from rc64.load import zipped
from rc64.store.workspace import Workspace
from rc64.trace.vice.bound import bound

REPO = Path(__file__).resolve().parents[3]
EXIT_OK, EXIT_FAILED, EXIT_INPUT, EXIT_UNITS, EXIT_LIMIT = 0, 1, 2, 3, 5


FIX_ROUNDS = 3  # times a settled pass runs what it owes (`then`): its answers, one fix round
DEEP_TIER = "RC64_DEEP_TIER"  # (read by `rc64 ai deep`)
ERRORS = 3  # sessions in a row that fail before the run stops trying them
GIVEN_UP = "given_up"  # a probe: the last attempt was refused, so another session can do nothing
REFUSED = "every answer was refused and no attempt is left"


class RunError(RuntimeError):
    pass


def launch(argv: list[str], **kw: Any) -> Any:
    """A command that ends when the run does: the run started again must not meet the last one's
    sessions still at work."""
    return subprocess.run(bound(argv), **kw)  # noqa: S603, PLW1510


@dataclass
class Options:
    ws: Path
    input: Path | None = None
    init_args: list[str] = field(default_factory=list)
    member: str | None = None  # a zip's member (also in `init_args`)
    wait: bool = True
    sessions: int | None = None  # an operator's stop after N sessions in this process
    from_stage: str | None = None
    retry_failed: bool = False
    second_try: bool = True  # a failed stage or unit once more, before the stage that comes last
    restore: Path | None = None  # texts to put back before anything is read (`rc64.restore`)
    deep: bool | None = None  # the stages with that flag; None: as the run was started
    deep_tier: str | None = None  # a tier or MODEL:EFFORT for them; None: tiers.json's
    tier: str = "medium"
    per_batch: int = 8
    claude: str = "claude"
    settings: str | None = None
    poll: int = 900
    repo: Path = REPO
    core: Path = stages.CORE


def check_input(o: Options) -> None:
    """A workspace made from another input is refused; no input needs a workspace."""
    ws = Workspace(o.ws)
    if o.restore:
        try:
            restore.read(o.restore)
        except restore.RestoreError as exc:
            raise RunError(str(exc)) from None
    if o.input is None:
        if not ws.exists():
            raise RunError(f"{o.ws} is not a workspace and no input was given")
        return
    if not o.input.is_file():
        raise RunError(f"{o.input}: no such file")
    is_zip = zipped.is_zip(o.input)
    if o.member and not is_zip:
        raise RunError("--member applies to a zip")
    try:
        proj = json.loads(ws.project_path.read_text(encoding="utf-8")) if ws.exists() else None
        if proj is None and is_zip:
            zipped.pick(o.input, o.member)  # (a zip that cannot be used leaves no workspace)
        same = proj is None or zipped.same_input(proj, o.input, o.member)
    except zipped.ZipError as exc:
        raise RunError(str(exc)) from None
    if proj is not None and not same:
        raise RunError(f"{o.ws} was made from another input ({proj.get('input')}); give "
                       "another --workspace")  # fmt: skip


class Run:
    def __init__(self, o: Options, say: Callable[[str], None] = print,
                 runner: Callable[..., Any] = launch,
                 sleep: Callable[[float], None] = time.sleep) -> None:  # fmt: skip
        self.o, self.say, self.runner, self.sleep = o, say, runner, sleep
        self.ws = Workspace(o.ws)
        self.root = self.ws.root
        self.cat: Catalog = stages.find(o.repo, o.core)
        self.used = 0
        self.rid = ""
        self.outcome: dict[str, str] = {}
        self.carried: tuple[str, int] | None = None

    # ---- helpers ---------------------------------------------------------------------------

    def ev(self, stage: str, event: str, **kw: Any) -> dict[str, Any]:
        return state.append(self.root, self.rid, stage, event, **kw)

    def vals(self) -> dict[str, str]:
        return {"ws": str(self.root), "run": self.rid, "repo": str(self.o.repo)}

    def rc64(self, argv: list[str]) -> int:
        self.say(f"$ rc64 {' '.join(argv)}")
        env = {**os.environ, "RC64_AI_RUN": self.rid}
        p = self.runner([sys.executable, "-m", "rc64.cli", *argv], cwd=self.o.repo, env=env,
                        check=False)  # fmt: skip
        return int(p.returncode)

    def budget(self) -> int | None:
        return None if self.o.sessions is None else self.o.sessions - self.used

    def _calls(self) -> list[dict[str, Any]]:
        return calls.read(calls.log_path(self.root))

    # ---- the run ---------------------------------------------------------------------------

    def go(self) -> int:
        for p in self.cat.problems:
            self.say(f"stage declaration refused: {p}")
        check_input(self.o)
        state.run_dir(self.root).mkdir(parents=True, exist_ok=True)
        lock = batch.Lock(self.root)
        lock.path = state.run_dir(self.root) / "lock"
        try:
            with lock:
                return self._go()
        except batch.BatchError as exc:
            raise RunError(str(exc).replace("a batch run", "a run")) from None

    def _go(self) -> int:
        evs = state.events(self.root)
        self.rid = state.run_id(evs) or state.new_run_id()
        deep, tier = self.o.deep, self.o.deep_tier  # (kept for every later resume)
        self.ev("-", "run", deep=deep, deep_tier=tier,
                input=str(self.o.input) if self.o.input else None,
                init_args=self.o.init_args, resumed=bool(evs), pid=os.getpid(),
                restart=int(os.environ.get(state.RESTART) or 0))  # fmt: skip
        if tier := state.option(state.events(self.root), "deep_tier"):
            os.environ[DEEP_TIER] = tier  # (every command and session under the run)
        if self.o.restore:
            shutil.copyfile(self.o.restore, self.ws.dir / restore.NAME)
        names = self.cat.by_name()
        if self.o.from_stage:
            if self.o.from_stage not in names:
                raise RunError(f"no stage {self.o.from_stage!r}")
            self.ev(self.o.from_stage, "reset", why="--from")
        if self.o.retry_failed:
            for s in self.cat.order:
                if state.failed_units(evs, s.name):
                    self.ev(s.name, "reset", units=[], why="--retry-failed")
        self.say(f"run {self.rid} on {self.root}: "
                 + " -> ".join(s.name + ("(missing)" if s.planned else "")
                               for s in self.cat.order))  # fmt: skip
        last = [s for s in self.cat.order if stages.ALL in s.after]
        first = [s for s in self.cat.order if s not in last]
        whole = bool(state.option(state.events(self.root), "deep"))
        code = self.whole(first) if whole else self.through(first)
        if code is None and not whole and self.o.second_try and self.again(first):
            code = self.through(first)
        if code is None:
            code = self.through(last)
        end = self.summary()
        code = end if code is None else code
        self.ev("-", "ended", code=code)
        return code

    def through(self, todo: list[Stage]) -> int | None:
        for s in todo:
            code = self.stage(s)
            if code is not None:
                return code
        return None

    def whole(self, todo: list[Stage]) -> int | None:
        """`through` for a run that ends in a release: one stage that fails, or leaves work out,
        means there is none. It is tried once more at once; when that does not help the run stops
        there, before the stages after it spend anything."""
        for s in todo:
            for turn in range(1 + self.o.second_try):
                code = self.stage(s)
                if code is not None:
                    return code
                left = sorted(state.failed_units(state.events(self.root), s.name))
                if self.outcome.get(s.name) not in ("failed", "skipped") and not left:
                    break
                if turn < self.o.second_try:
                    self.say(f"== second try: {s.name}")
                    self.ev("-", "again", stages=[s.name], units={s.name: left} if left else {})
                    if left:
                        self.ev(s.name, "reset", units=[], why="second try")
                    self.carried = None
            else:
                self.say(f"== stopped at {s.name}: without it there is no release. The same "
                         "command goes on from here once the cause is mended")  # fmt: skip
                return EXIT_FAILED
        return None

    def again(self, todo: list[Stage]) -> bool:
        """Put back what failed, once per start of the run: whether anything did."""
        evs = state.events(self.root)
        if state.tried_again(evs):
            return False
        units = {s.name: sorted(state.failed_units(evs, s.name)) for s in todo}
        bad = [s.name for s in todo if units[s.name] or self.outcome.get(s.name) == "failed"]
        if not bad:
            return False
        self.say(f"== second try: {', '.join(bad)}")
        self.ev("-", "again", stages=bad, units={n: u for n, u in units.items() if u})
        for n in bad:
            if units[n]:
                self.ev(n, "reset", units=[], why="second try")
        self.carried = None
        return True

    def stage(self, s: Stage) -> int | None:
        """Run one stage; an exit code when the run must stop here."""
        evs = state.events(self.root)
        if s.planned:
            self.say(f"== {s.name} ({s.row}): missing, not built yet; skipped")
            self.ev(s.name, "missing", row=s.row)
            self.outcome[s.name] = "missing"
            return None
        if state.done_at(evs, self.cat, s) is not None:
            self.say(f"== {s.name} ({s.row}): done")
            self.outcome[s.name] = "done"
            return None
        if state.off(evs, s):
            self.say(f"== {s.name} ({s.row}): off (it runs with --{s.flag})")
            self.outcome[s.name] = "off"
            return None
        unmade = [
            p
            for p in s.needs
            if not any(self.outcome.get(m.name) == "done" for m in self.cat.makers(p))
        ]
        if unmade:
            by = {p: "/".join(f"{m.name} {self.outcome.get(m.name, '?')}"
                              for m in self.cat.makers(p)) for p in unmade}  # fmt: skip
            why = "needs " + ", ".join(f"{p} ({w})" for p, w in by.items())
            self.say(f"== {s.name} ({s.row}): skipped: {why}")
            self.ev(s.name, "skipped", why=why)
            self.outcome[s.name] = "skipped"
            return None
        self.say(f"== {s.name} ({s.row}): {s.title}")
        t0, n0 = time.time(), len(self._calls())
        try:
            self.carry(s)  # (first, so the estimate counts only what a session must ask)
            e = estimate.stage(self.ws, s, evs, self.o.per_batch, self.o.repo,
                               state.failed_units(evs, s.name))  # fmt: skip
            for line in e.pop("lines"):
                self.say(f"estimate: {line}")
            self.ev(s.name, "estimate", **e)
            self.ev(s.name, "start", kind=s.kind)
            res = getattr(self, f"run_{s.kind}")(s)
        except Exception as exc:  # noqa: BLE001 (one stage's fault never stops the run)
            res = {"event": "failed", "why": f"{type(exc).__name__}: {exc}"[:600]}
        new = self._calls()[n0:]
        sess = [c for c in new if c.get("task") in estimate.SESSION_TASKS]
        live = [c for c in new if c.get("source") == "live" and c not in sess]
        res.update(seconds=round(time.time() - t0, 1), calls=len(live),
                   output=sum((c.get("tokens") or {}).get("output", 0) for c in live),
                   replayed=sum(1 for c in new if c.get("source") != "live"),
                   sessions=len(sess), session_tokens=_tokens(sess))  # fmt: skip
        event = res.pop("event")
        self.ev(s.name, event, **res)
        self.outcome[s.name] = event
        self.say(f"{s.name}: {event}" + (f" ({res['why']})" if res.get("why") else "")
                 + f"; {res['calls']} model calls, {res['output']:,} output tokens, "
                 f"{res['replayed']} from the store; {res['sessions']} session(s), "
                 f"{res['session_tokens']:,} session tokens; {res['seconds']:.0f} s")  # fmt: skip
        if event == "limit":
            return EXIT_LIMIT
        if event == "stopped":
            return EXIT_OK
        return None

    # ---- the kinds -------------------------------------------------------------------------

    def run_load(self, s: Stage) -> dict[str, Any]:
        if self.ws.exists():
            return {"event": "done", "why": "the workspace exists for this input"}
        if self.o.input is None:
            return {"event": "failed", "why": "no input"}
        code = self.rc64(["init", str(self.root), str(self.o.input), *self.o.init_args])
        return {"event": "done"} if code == 0 else {"event": "failed", "why": f"init exit {code}"}

    def run_rc64(self, s: Stage) -> dict[str, Any]:
        return self.steps(s.run["rc64"])

    def steps(self, todo: list[dict[str, Any]], **vals: str) -> dict[str, Any]:
        notes, unmade = [], []
        for step in todo:
            argv = stages.fill(step["argv"], {**self.vals(), **vals})
            code = self.rc64(argv)
            if code in step.get("ok", [0]):
                if code and step.get("else"):
                    unmade.append(step["else"])
                continue
            if step.get("optional"):
                notes.append(f"{argv[0]} exit {code} (optional)")
                continue
            gate = " (the byte gate failed)" if step.get("gate") else ""
            return {"event": "failed", "why": f"{argv[0]} exit {code}{gate}", "notes": notes,
                    "gate": "FAIL" if step.get("gate") else None}  # fmt: skip
        return {"event": "done", "notes": notes, **({"unmade": unmade} if unmade else {})}

    def carry(self, s: Stage) -> None:
        """Before a batch stage and after each of its sessions: write every unit whose answer is
        stored or carried, with no model and no session (`ai batch carry`). A fault
        here only leaves the units to a session."""
        if s.kind == "batch" and s.run.get("hit"):
            self.write_hits(s)
        what = {"integrate": "all"}.get(s.run.get("batch", ""), s.run.get("batch"))
        if what not in ("routines", "variables", "data", "all"):
            return
        at = (s.name, len(batch.rows(self.root)))
        if at == self.carried:  # (no session since)
            return
        self.carried = at
        out = state.failed_units(state.events(self.root), s.name)
        argv = ["ai", "batch", "carry", str(self.root), "--pass", what, "--run", self.rid]
        code = self.rc64([*argv, *(["--exclude", " ".join(sorted(out))] if out else [])])
        if code != 0:
            self.say(f"{s.name}: ai batch carry exit {code}: the sessions write what is left")

    def write_hits(self, s: Stage) -> None:
        """Write the units whose answer is stored through the stage's own `hit` steps, one at a
        time (a doc's packet reads the ones before it). Twice per unit at most: its answer and
        its fix round; what still stands is a session's."""
        tried: Counter[str] = Counter()
        while True:
            out = state.failed_units(state.events(self.root), s.name)
            left = [r["subject"] for r in self._status(s, out)["left"] if r.get("write_only")]
            unit = next((u for u in left if tried[u] < 2), None)
            if unit is None:
                return
            tried[unit] += 1
            got = self.steps(s.run["hit"], unit=unit,
                             name=unit.removeprefix("doc:").removeprefix("rewrite:"))  # fmt: skip
            if got["event"] != "done":
                tried[unit] = 2
                self.say(f"{s.name}: {unit} not written from the store ({got['why']})")

    def _batch(self, s: Stage, exclude: set[str], only: set[str] | None = None,
               one: bool = False) -> tuple[str, int]:  # fmt: skip
        left = self.budget()
        if left is not None and left <= 0:
            return batch.DONE_BATCHES, 0
        o = self.o
        bo = batch.Options(pass_=s.run["batch"], exclude=set(exclude), only=only,
                           per_batch=1 if one else o.per_batch, tier=o.tier, claude=o.claude,
                           settings=o.settings, wait=o.wait, poll=o.poll,
                           batches=1 if one else left, run=self.rid, repo=o.repo,
                           before=lambda: self.carry(s))  # fmt: skip
        n0 = len(batch.rows(self.root))
        _code, stop = batch.run(self.ws, bo, runner=self.runner, sleep=self.sleep, say=self.say)
        made = len(batch.rows(self.root)) - n0
        self.used += made
        return stop, made

    def run_batch(self, s: Stage) -> dict[str, Any]:
        exclude = state.failed_units(state.events(self.root), s.name)
        errors = 0
        rounds = 0
        while True:
            stop, _ = self._batch(s, exclude)
            if stop in (batch.SETTLED, batch.BLOCKED):
                if s.run.get("then") and rounds < FIX_ROUNDS:
                    rounds += 1
                    got = self.steps(s.run["then"])
                    if got["event"] != "done":
                        return got
                    if self._left(s, exclude):  # (a refuted test opened a fix round)
                        self.carried = None
                        continue
                st = self._status(s, exclude)
                why = "" if stop == batch.SETTLED else "nothing askable left"
                return {"event": "done", "why": why, "failed_units": sorted(exclude),
                        "given_up": [r["subject"] for r in st.get("given_up", [])],
                        "units": batch.counts(st)}  # fmt: skip
            if stop == batch.DONE_BATCHES:
                return {"event": "stopped", "why": f"the session budget ({self.o.sessions}) "
                        "is spent"}  # fmt: skip
            if stop == batch.LIMIT:
                return {"event": "limit", **self._limit(batch.last(self.root) or {})}
            if stop != batch.STUCK:
                return {"event": "failed", "why": f"batch stop {stop}"}
            if _errored(row := batch.last(self.root) or {}):
                # the session itself failed (network, overload): no unit's fault
                errors += 1
                if errors < ERRORS:
                    self.back_off(s, errors)
                    continue
                if len(row.get("routines", [])) < 2:
                    return self._broken(row)
            errors = 0
            end = self.isolate(s, exclude)
            if end is not None:
                return end

    def back_off(self, s: Stage, n: int) -> None:
        secs = min(self.o.poll, 60 * 4 ** (n - 1))
        self.say(f"{s.name}: the session failed; trying again in {secs} s")
        self.sleep(secs)

    @staticmethod
    def _broken(row: dict[str, Any]) -> dict[str, Any]:
        return {"event": "failed", "why": "sessions fail, not one unit: "
                + str(row.get("result") or "no output")[-300:]}  # fmt: skip

    def isolate(self, s: Stage, exclude: set[str]) -> dict[str, Any] | None:
        """A stuck batch's units, each alone: one that makes no progress alone is left out. When
        every session alone ends in an error, the sessions are at fault: the stage fails and no
        unit is blamed."""
        ids = [u for u in (batch.last(self.root) or {}).get("routines", []) if u not in exclude]
        self.say(f"{s.name}: a session made no progress over {' '.join(ids)}; each alone")
        bad: dict[str, dict[str, Any]] = {}
        for u in ids:
            if len(ids) > 1:
                stop, _ = self._batch(s, exclude, only={u}, one=True)
                if stop == batch.LIMIT:
                    return {"event": "limit", **self._limit(batch.last(self.root) or {})}
                if stop == batch.DONE_BATCHES and self.budget() == 0:
                    return {"event": "stopped", "why": "the session budget is spent"}
                if stop != batch.STUCK:
                    continue
            if u in self._left(s, exclude):  # (else done after all: the work did not show)
                bad[u] = batch.last(self.root) or {}
        if len(bad) > 1 and len(bad) == len(ids) and all(map(_errored, bad.values())):
            return self._broken(bad[ids[-1]])
        for u, row in bad.items():
            exclude.add(u)
            self.ev(s.name, "unit_failed", unit=u, why=str(row.get("result") or "")[-300:])
            self.say(f"{s.name}: {u} made no progress alone; left out of this run")
        return None

    def _status(self, s: Stage, exclude: set[str]) -> dict[str, Any]:
        from rc64.ai import plan  # noqa: PLC0415

        o = batch.Options(pass_=s.run["batch"], exclude=set(exclude))
        return batch.left_status(self.ws, plan.load_tiers(None), o)

    def _left(self, s: Stage, exclude: set[str]) -> set[str]:
        st = self._status(s, exclude)
        return {r["subject"] for r in st["left"] + st.get("blocked", [])}

    def _limit(self, row: dict[str, Any]) -> dict[str, Any]:
        return {"why": str(row.get("message") or "usage limit"), "resets": row.get("resets"),
                "resets_at": row.get("resets_at")}  # fmt: skip

    def run_session(self, s: Stage) -> dict[str, Any]:
        from rc64.ai import plan  # noqa: PLC0415

        tier = plan.load_tiers(None).by_name[self.o.tier]
        text = s.run["session"].format(**self.vals())
        said = estimate.probed(self.ws, s, self.o.repo) if {"skip", "hit"} & set(s.run) else {}
        ans = said.get("answer")
        if ans and ans in s.run.get("skip", []):
            return {"event": "done", "why": f"nothing to do: {ans}"}
        if ans and ans in s.run.get("refuse", []):
            return {"event": "skipped", "why": said.get("why") or ans}
        if ans == GIVEN_UP:
            return {"event": "failed", "why": REFUSED}
        if ans == "hit" and s.run.get("hit"):
            got = self.steps(s.run["hit"])
            if got["event"] == "done" and self._program(s.run.get("writes", "")):
                return self.owed(s, got)
        errors = 0
        while True:
            left = self.budget()
            if left is not None and left <= 0:
                return {"event": "stopped", "why": f"the session budget ({self.o.sessions}) "
                        "is spent"}  # fmt: skip
            had = said.get("left")
            self.say(f"{s.name}: session ({tier.model_id} {tier.effort})")
            row = session.run(self.ws, s.name, text, list(s.run.get("tools") or []), tier,
                              self.rid, self.o.claude, self.o.settings, self.o.repo,
                              self.runner)  # fmt: skip
            self.used += 1
            self.ev(s.name, "session", **{k: v for k, v in row.items() if k != "stage"})
            if row["stop"] == batch.LIMIT:
                if not self.o.wait:
                    return {"event": "limit", **self._limit(row)}
                secs = batch.wait_seconds(row, self.o.poll)
                self.say(f"{s.name}: usage limit; waiting {secs} s for the reset")
                self.sleep(secs)
                continue
            rec = s.run.get("writes")
            if row["stop"] is None and (not rec or self._program(rec)) and self._settled(s):
                return self.owed(s, {"event": "done"})
            if row["stop"] is None and isinstance(had, int):
                said = estimate.probed(self.ws, s, self.o.repo)
                if said.get("answer") == "ask" and int(said.get("left") or 0) < had:
                    self.say(f"{s.name}: {had - int(said['left'])} done, {said['left']} left")
                    continue  # (a program with more to answer than one session holds)
            errors += 1
            if errors >= s.run.get("tries", ERRORS):
                why = (f"_program.{rec} was not finished" if row["stop"] is None
                       else "the session failed")  # fmt: skip
                return {"event": "failed", "why": f"{why} ({errors} sessions): {row['result']}"}
            if {"skip", "hit"} & set(s.run) and (
                    estimate.probe(self.ws, s, self.o.repo) == GIVEN_UP):  # fmt: skip
                return {"event": "failed", "why": REFUSED}
            if row["stop"] == "error":
                self.back_off(s, errors)

    def owed(self, s: Stage, got: dict[str, Any]) -> dict[str, Any]:
        """The steps a finished session stage still owes (`then`)."""
        return self.steps(s.run["then"]) if s.run.get("then") else got

    def _settled(self, s: Stage) -> bool:
        """Whether the probe says the stage is finished, where it names the answer that does."""
        want = s.run.get("settled")
        return not want or estimate.probe(self.ws, s, self.o.repo) in want

    def _program(self, name: str) -> bool:
        """Whether `semantics.json` holds the program-level record a session stage writes."""
        try:
            sem = json.loads(self.ws.semantics_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return bool((sem.get("_program") or {}).get(name))

    # ---- the end ---------------------------------------------------------------------------

    def summary(self) -> int:
        evs = state.events(self.root)
        st = state.stage_states(evs, self.cat)
        mine = [c for c in self._calls() if c.get("run") == self.rid]
        sess = [c for c in mine if c.get("task") in estimate.SESSION_TASKS]
        live = [c for c in mine if c.get("source") == "live" and c not in sess]
        out = sum((c.get("tokens") or {}).get("output", 0) for c in live)
        self.say(f"run {self.rid}: " + ", ".join(f"{n} {v['state']}" for n, v in st.items()))
        units = {s.name: sorted(state.failed_units(evs, s.name)) for s in self.cat.order}
        for n, u in units.items():
            if u:
                self.say(f"failed units of {n}: {' '.join(u)}")
        self.say(f"calls of the run so far: {len(live)} model calls ({out:,} output tokens), "
                 f"{sum(1 for c in mine if c.get('source') != 'live')} from the store, "
                 f"{len(sess)} sessions ({_tokens(sess):,} session tokens)")  # fmt: skip
        for line in report.missing_lines(evs, self.cat):
            self.say(line)
        states = [v["state"] for v in st.values()]
        if "failed" in states:
            return EXIT_FAILED
        if "limit" in states:
            return EXIT_LIMIT
        if any(v["state"] in ("pending", "running", "stopped") for v in st.values()):
            return EXIT_OK
        return EXIT_UNITS if any(units.values()) else EXIT_OK


def _errored(row: dict[str, Any]) -> bool:
    return bool(row.get("is_error") or row.get("exit"))


def _tokens(cs: list[dict[str, Any]]) -> int:
    return sum(sum((c.get("tokens") or {}).values()) for c in cs)


def run(o: Options, **kw: Any) -> int:
    return Run(o, **kw).go()

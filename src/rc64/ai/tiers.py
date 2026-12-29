"""The tier file and the escalation ladder.

`tiers.json` beside this module is the one tuned file: models, the five tiers in order with
model, effort, attempt cap and starting score, and per task kind the weight of each measure
`rc64.ai.plan` computes. Escalation state is an append-only log, `.rc64/ai/tasks.jsonl`, one
line per attempt; folding it gives each task's current tier, so a resumed run continues. A task
given up at the top tier goes to the AI unknowns registry, `.rc64/ai/unknowns.jsonl`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rc64.ai.answers import now

DEFAULT = Path(__file__).with_name("tiers.json")
TIER_NAMES = ("trivial", "low", "medium", "hard", "extreme")
FAILURES = ("refused", "disagree", "unknown")
RESULTS = ("accepted", *FAILURES, "error")


class TierError(ValueError):
    """The tier file is malformed, or an outcome is not allowed."""


@dataclass(frozen=True)
class Tier:
    name: str
    model: str  # the model key in the file
    model_id: str
    agent_model: str
    effort: str
    attempts: int
    start: int | None  # None: escalation only

    def brief(self) -> dict[str, Any]:
        return {
            "tier": self.name,
            "model": self.model_id,
            "agent_model": self.agent_model,
            "effort": self.effort,
            "attempts": self.attempts,
        }


@dataclass
class Tiers:
    tiers: list[Tier]
    kinds: dict[str, dict[str, Any]]
    path: Path
    checks: dict[str, str] = field(default_factory=dict)  # check -> tier name, or "task"
    by_name: dict[str, Tier] = field(default_factory=dict)
    passes: dict[str, Tier] = field(default_factory=dict)  # a pass with a setting of its own
    models: dict[str, dict[str, Any]] = field(default_factory=dict)
    efforts: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.by_name = {t.name: t for t in self.tiers}

    def for_score(self, score: int) -> Tier:
        """The highest tier whose start the score reaches (never an escalation-only tier)."""
        got = self.tiers[0]
        for t in self.tiers:
            if t.start is not None and score >= t.start:
                got = t
        return got

    def above(self, name: str) -> Tier | None:
        i = TIER_NAMES.index(name)
        return self.tiers[i + 1] if i + 1 < len(self.tiers) else None

    def pick(self, name: str, given: str | None = None) -> Tier:
        """The setting of the pass `name` (`passes` in the file), or `given` in its place: a
        tier's name, or `MODEL:EFFORT` with a model of `models`."""
        if not given:
            if name not in self.passes:
                raise TierError(f"{self.path}: no setting for {name!r} under `passes`")
            return self.passes[name]
        if given in self.by_name:
            return self.by_name[given]
        model, _, effort = given.partition(":")
        if model not in self.models or not effort:
            raise TierError(f"{given!r}: a tier ({', '.join(self.by_name)}) or MODEL:EFFORT with "
                            f"one of {', '.join(self.models)}")  # fmt: skip
        return _tier(str(self.path), {"name": name, "model": model, "effort": effort,
                                      "attempts": 1}, self.models, self.efforts, None)  # fmt: skip

    def window(self, tier: Tier) -> int | None:
        """The tokens the tier's model holds at once (`window` in `models`)."""
        got = self.models.get(tier.model, {}).get("window")
        return int(got) if got else None

    def agent(self, kind: str) -> str:
        return str(self.kinds[kind]["agent"])

    def check_tier(self, check: str, task_tier: str) -> Tier:
        """The tier a routine check runs at (`checks` in the file): a tier name, or `task` for
        the tier the routine's task is at (name twice runs as the analyst ran)."""
        name = self.checks.get(check, "trivial")
        return self.by_name[task_tier if name == "task" else name]


def _tier(where: str, t: dict[str, Any], models: dict[str, Any], efforts: list[str],
          start: int | None) -> Tier:  # fmt: skip
    m = models.get(str(t.get("model")))
    if not isinstance(m, dict) or not m.get("id") or not m.get("agent"):
        raise TierError(f"{where}: model {t.get('model')!r} is not in `models` with id/agent")
    if t.get("effort") not in efforts:
        raise TierError(f"{where}: effort {t.get('effort')!r} is not one of {efforts}")
    if not isinstance(t.get("attempts"), int) or t["attempts"] < 1:
        raise TierError(f"{where}: attempts must be 1 or more")
    return Tier(t["name"], t["model"], m["id"], m["agent"], t["effort"], t["attempts"], start)


def _weight_ok(where: str, w: Any) -> None:
    if not isinstance(w, dict) or not (("each" in w) ^ ("bands" in w)):
        raise TierError(f"{where}: give `each` (with an optional `cap`) or `bands`")
    if "bands" in w:
        b = w["bands"]
        if not b or any(not isinstance(x, list) or len(x) != 2 for x in b):
            raise TierError(f"{where}: bands are [lowest value, points] pairs")
        if [x[0] for x in b] != sorted(x[0] for x in b):
            raise TierError(f"{where}: bands must rise")


def load(path: Path | None = None, measures: dict[str, set[str]] | None = None) -> Tiers:
    """Read and check a tier file. `measures` (kind -> names) refuses weights on measures that
    rc64 does not compute; `rc64.ai.plan.MEASURES` is passed by the plan."""
    p = path or DEFAULT
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise TierError(f"{p}: {exc}") from exc
    models = raw.get("models") or {}
    efforts = raw.get("efforts") or []
    rows = raw.get("tiers") or []
    names = [t.get("name") for t in rows]
    if tuple(names) != TIER_NAMES:
        raise TierError(f"{p}: tiers must be {', '.join(TIER_NAMES)} in that order, not {names}")
    tiers: list[Tier] = []
    last = -1
    for t in rows:
        where = f"{p}: tier {t['name']}"
        only = bool(t.get("escalation_only"))
        start = None if only else t.get("from")
        if not only:
            if not isinstance(start, int) or start <= last:
                raise TierError(f"{where}: `from` must be a number above the tier below's")
            last = start
        tiers.append(_tier(where, t, models, efforts, start))
    if tiers[0].start != 0:
        raise TierError(f"{p}: the first tier must start at score 0")
    kinds = raw.get("kinds") or {}
    for kind, k in kinds.items():
        if not k.get("agent"):
            raise TierError(f"{p}: kind {kind} has no agent")
        for name, w in (k.get("weights") or {}).items():
            if measures is not None and name not in measures.get(kind, set()):
                raise TierError(f"{p}: kind {kind}: rc64 computes no measure {name!r}")
            _weight_ok(f"{p}: {kind}.{name}", w)
    if measures is not None:
        missing = sorted(set(measures) - set(kinds))
        if missing:
            raise TierError(f"{p}: no weights for task kinds {', '.join(missing)}")
    checks = raw.get("checks") or {}
    for name, t in checks.items():
        if t != "task" and t not in TIER_NAMES:
            raise TierError(f"{p}: check {name}: {t!r} is not a tier name or `task`")
    own = {n: _tier(f"{p}: pass {n}", {**t, "name": n}, models, efforts, None)
           for n, t in (raw.get("passes") or {}).items()}  # fmt: skip
    return Tiers(tiers, kinds, p, dict(checks), passes=own, models=models, efforts=efforts)


def points(w: dict[str, Any], value: int) -> int:
    if "bands" in w:
        got = 0
        for lo, pts in w["bands"]:
            if value >= lo:
                got = int(pts)
        return got
    p = int(w["each"]) * value
    return min(p, int(w["cap"])) if "cap" in w else p


# ---- the escalation ladder --------------------------------------------------------------------


def state_path(ws_root: Path) -> Path:
    return ws_root / ".rc64" / "ai" / "tasks.jsonl"


def unknowns_path(ws_root: Path) -> Path:
    return ws_root / ".rc64" / "ai" / "unknowns.jsonl"


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def append_jsonl(path: Path, rec: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, sort_keys=True) + "\n")


@dataclass
class Ladder:
    """One task's place on the ladder: its current tier, failures there, state, attempts."""

    tier: str
    failures: int = 0  # failed attempts at `tier`
    state: str = "open"  # open | done | given_up
    attempts: list[dict[str, Any]] = field(default_factory=list)


def series(
    events: list[dict[str, Any]], kind: str, subject: str, key: str | None = None
) -> list[dict[str, Any]]:
    """The attempts of one task's current series: its kind and subject,
    then those recorded for `key` (with no key, the last attempt's key). A new packet key so
    opens a new series at the scored tier, and so does an attempt marked `reopen` (a done answer
    the current checks refuse or a second naming disputes, asked again), with or without a key."""
    mine = [e for e in events if e.get("subject") == subject and e.get("kind", kind) == kind]
    if key is None:
        if not mine:
            return []
        key = mine[-1].get("key")
    keyed = [e for e in mine if e.get("key") == key]
    starts = [i for i, e in enumerate(keyed) if e.get("reopen")]
    return keyed[starts[-1] :] if starts else keyed


def fold(cfg: Tiers, base: str, events: list[dict[str, Any]]) -> Ladder:
    """Replay a task's attempts (one series, see `series`). The ladder starts at the tier of its
    first logged attempt (the log is the authority: a re-analysis that scores the task
    differently does not move a task already under way), else at the scored tier."""
    lad = Ladder(events[0]["tier"] if events else base)
    for ev in events:
        lad.attempts.append(ev)
        step(cfg, lad, ev["outcome"])
    return lad


def step(cfg: Tiers, lad: Ladder, outcome: str) -> None:
    """Move a ladder on by one attempt's outcome (no I/O)."""
    if outcome not in RESULTS:
        raise TierError(f"outcome {outcome!r} is not one of {', '.join(RESULTS)}")
    if lad.state != "open":
        raise TierError(f"the task is {lad.state.replace('_', ' ')}; no further attempts")
    if outcome == "accepted":
        lad.state = "done"
        return
    if outcome == "error":
        return
    lad.failures += 1
    if lad.failures < cfg.by_name[lad.tier].attempts:
        return
    up = cfg.above(lad.tier)
    if up is None:
        lad.state = "given_up"
        return
    lad.tier, lad.failures = up.name, 0


def attempt(
    cfg: Tiers,
    ws_root: Path,
    task: dict[str, Any],
    events: list[dict[str, Any]],
    outcome: str,
    *,
    evidence: str | None = None,
    run: str | None = None,
    key: str | None = None,
    reopen: bool = False,
) -> tuple[dict[str, Any], Ladder]:
    """Record one attempt of `task` (a plan row) at its current tier; returns the event and the
    ladder after it. `events` is the task's series (`series`); `key` the packet's answer key,
    kept on the event. A task given up is appended to the unknowns registry with its
    evidence. `reopen`: the attempt starts a new series (see `series`)."""
    lad = fold(cfg, task["base_tier"], [] if reopen else events)
    tier = cfg.by_name[lad.tier]
    ev = {
        "kind": task["kind"],
        "subject": task["subject"],
        "tier": tier.name,
        "model": tier.model_id,
        "effort": tier.effort,
        "outcome": outcome,
        "evidence": evidence,
        "run": run,
        "at": now(),
    }
    if key is not None:
        ev["key"] = key
    if reopen:
        ev["reopen"] = True
    step(cfg, lad, outcome)  # raises before anything is written
    lad.attempts.append(ev)
    append_jsonl(state_path(ws_root), ev)
    if lad.state == "given_up":
        append_jsonl(
            unknowns_path(ws_root),
            {
                "kind": task["kind"],
                "subject": task["subject"],
                "agent": task["agent"],
                "score": task["score"],
                "reasons": task["reasons"],
                "attempts": lad.attempts,
                "evidence": [a["evidence"] for a in lad.attempts if a.get("evidence")],
                "why": "failed up to the top tier and used its attempts there",
                "at": ev["at"],
            },
        )
    return ev, lad


def by_subject(events: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for ev in events:
        out.setdefault(ev["subject"], []).append(ev)
    return out


def task_events(
    ws_root: Path, kind: str, subject: str, key: str | None = None
) -> list[dict[str, Any]]:
    """The current series of one task from the workspace's attempt log."""
    return series(read_jsonl(state_path(ws_root)), kind, subject, key)

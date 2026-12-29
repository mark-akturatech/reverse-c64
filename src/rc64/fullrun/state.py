"""The run state: `.rc64/run/events.jsonl`, append-only.

Each line is `{"at", "run", "stage", "event", ...}`. The run id is the first `run` event's, so
every session and call of a resumed run carries the same id. A stage is done when its last
terminal event is `done` and no stage it follows has a later `done`; only `done` lasts across
runs (a failed, skipped or missing stage is tried again on the next run). A unit the run left
out (`unit_failed`) stays out until a `reset` with `units` names it again. Unit progress itself
is read from the workspace's own queues, never copied here.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from rc64.ai.answers import now
from rc64.fullrun.stages import Catalog, Stage

RESTART = "RC64_RUN_RESTART"  # (the supervisor's count, for the run it starts again)
TERMINAL = ("done", "failed", "skipped", "missing", "reset")


def run_dir(ws_root: Path) -> Path:
    return ws_root / ".rc64" / "run"


def path(ws_root: Path) -> Path:
    return run_dir(ws_root) / "events.jsonl"


def events(ws_root: Path) -> list[dict[str, Any]]:
    p = path(ws_root)
    if not p.is_file():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue  # (a line cut by a kill; the next append starts a new one)
    return out


def append(ws_root: Path, run: str, stage: str, event: str, **kw: Any) -> dict[str, Any]:
    rec = {"at": now(), "run": run, "stage": stage, "event": event, **kw}
    p = path(ws_root)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")
    return rec


def run_id(evs: list[dict[str, Any]]) -> str | None:
    return next((e["run"] for e in evs if e.get("event") == "run"), None)


def option(evs: list[dict[str, Any]], name: str) -> Any:
    """An option of the run (`deep`, `deep_tier`): the last value a start gave it, or None."""
    return next((e[name] for e in reversed(evs) if e.get("event") == "run"
                 and e.get(name) is not None), None)  # fmt: skip


def off(evs: list[dict[str, Any]], s: Stage) -> bool:
    """The stage waits for an option the run was not given."""
    return s.flag is not None and not option(evs, s.flag)


def since_start(evs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The events since somebody last started the run (a supervisor's restart is no start)."""
    i = max((i for i, e in enumerate(evs) if e.get("event") == "run" and not e.get("restart")),
            default=0)  # fmt: skip
    return evs[i:]


def tried_again(evs: list[dict[str, Any]]) -> bool:
    """The run has had its second try since it was started."""
    return any(e.get("event") == "again" for e in since_start(evs))


def over(evs: list[dict[str, Any]]) -> str | None:
    """How the last process of the run ended: `ended` (it said so), `stop` (the owner stopped it)
    or None (it died, or still runs)."""
    for e in reversed(evs):
        if e.get("event") in ("ended", "stop"):
            return str(e["event"])
        if e.get("event") == "run":
            return None
    return None


def new_run_id() -> str:
    return f"rc64-{time.strftime('%Y%m%dT%H%M%S')}"


def _last(evs: list[dict[str, Any]], name: str, kinds: tuple[str, ...]) -> int | None:
    for i in range(len(evs) - 1, -1, -1):
        if evs[i].get("stage") == name and evs[i].get("event") in kinds:
            return i
    return None


def done_at(evs: list[dict[str, Any]], cat: Catalog, s: Stage) -> int | None:
    """The index of `s`'s standing `done`, or None when it is not done."""
    i = _last(evs, s.name, TERMINAL)
    if i is None or evs[i]["event"] != "done":
        return None
    for p in cat.preceding(s):
        j = _last(evs, p.name, ("done",))
        if j is not None and j > i:
            return None
    return i


def stage_states(evs: list[dict[str, Any]], cat: Catalog) -> dict[str, dict[str, Any]]:
    """Per stage: `state` (done, pending, off, running, failed, skipped, missing, limit, stopped)
    and its last event."""
    out: dict[str, dict[str, Any]] = {}
    runs = [i for i, e in enumerate(evs) if e.get("event") == "run"]
    begun = runs[-1] if runs else 0  # (what an earlier process skipped is tried again)
    for s in cat.order:
        if s.planned:
            out[s.name] = {"state": "missing", "last": None}
            continue
        i = _last(evs, s.name, (*TERMINAL, "start", "limit", "stopped"))
        last = evs[i] if i is not None else None
        if done_at(evs, cat, s) is not None:
            st = "done"
        elif off(evs, s):
            st = "off"
        elif last is None or last["event"] in ("reset", "done", "missing"):
            # (`missing` then, built since: it is still to run)
            st = "pending"
        elif last["event"] == "start":
            st = "running"
        elif i is not None and i < begun and last["event"] in ("skipped", "failed"):
            st = "pending"
        else:
            st = last["event"]
        out[s.name] = {"state": st, "last": last}
    return out


def failed_units(evs: list[dict[str, Any]], stage: str) -> set[str]:
    """The units of `stage` the run left out and not reset since."""
    out: set[str] = set()
    for e in evs:
        if e.get("stage") != stage:
            continue
        if e.get("event") == "unit_failed":
            out.add(str(e.get("unit")))
        elif e.get("event") == "reset" and e.get("units") is not None:
            out -= set(e["units"]) if e["units"] else out.copy()
    return out


def seconds(evs: list[dict[str, Any]], stage: str) -> float | None:
    """The last measured seconds of a stage's `done`."""
    i = _last(evs, stage, ("done",))
    return evs[i].get("seconds") if i is not None else None

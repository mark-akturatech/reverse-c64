"""What a run leaves undone, said plainly at its end."""

from __future__ import annotations

from typing import Any

from rc64.fullrun import state
from rc64.fullrun.stages import Catalog

SAID = {"failed": "failed", "skipped": "was not run", "limit": "waits for the usage limit",
        "stopped": "was stopped", "running": "was cut off", "pending": "has not run yet",
        "missing": "is not built yet"}  # fmt: skip


def missing(evs: list[dict[str, Any]], cat: Catalog) -> list[str]:
    """One line for each stage that is not done and each piece of work left out."""
    out = []
    for name, v in state.stage_states(evs, cat).items():
        last = v.get("last") or {}
        if v["state"] not in ("done", "off"):
            why = f": {last['why']}" if last.get("why") else ""
            out.append(f"{name} {SAID.get(v['state'], v['state'])}{why}")
        elif v["state"] == "done":
            out += last.get("unmade") or []
        units = sorted(state.failed_units(evs, name))
        if units:
            out.append(f"{name} left out {' '.join(units)} (no answer passed the checks)")
        if v["state"] == "done" and (gone := set(last.get("given_up") or []) - set(units)):
            out.append(f"{name} gave up on {' '.join(sorted(gone))}")
    return out


def missing_lines(evs: list[dict[str, Any]], cat: Catalog) -> list[str]:
    rows = missing(evs, cat)
    if not rows:
        return ["nothing is missing: every stage is done"]
    tried = " (each was tried twice)" if state.tried_again(evs) else ""
    return [f"still missing{tried}:", *(f"- {r}" for r in rows)]

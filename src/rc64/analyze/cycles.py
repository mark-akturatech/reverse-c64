"""Records that cycle between states round after round (determinism).

The runner keeps each record's state hashes (`history`) and its last few states with the round
and pass that wrote them (`trail`). From these: the period of a cycle (A, B, C, A, B, C is 3),
the states of one cycle with what each rested on, and, when a run ends without converging, an
open question per group of records that kept changing together: which records, their cycle,
the passes, the supports, the rounds, and the directive that would pin it. These are unknowns
for the AI layer and the owner, never facts.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from rc64.store.records import Record

MAX_PERIOD = 8  # the longest cycle looked for
TRAIL = 2 * MAX_PERIOD + 2  # states kept per record
GROUPS = 20  # open questions written for a run that did not converge
LISTED = 40  # record ids listed per question

# (round, pass, state after (None: absent), record type)
Trail = list[tuple[int, str, Record | None, str]]

_ADDR = re.compile(r"\$[0-9A-F]{4}")


def period(hist: list[str | None], least: int = 2) -> int | None:
    """The shortest cycle (at least `least` states) the last two turns of `hist` repeat."""
    for k in range(least, MAX_PERIOD + 1):
        if len(hist) >= 2 * k and all(hist[-i] == hist[-i - k] for i in range(1, k + 1)):
            return k
    return None


def states(trail: Trail, k: int) -> list[dict[str, Any]]:
    """The last cycle's `k` states, oldest first, each with its round, pass and supports."""
    out = []
    for rnd, pname, rec, _t in trail[-k:]:
        st: dict[str, Any] = {"round": rnd, "pass": pname, "state": "absent"}
        if rec is not None:
            st.update(
                state=rec.content_hash[:12],
                authority=rec.authority,
                supports=list(rec.supports),
            )
        out.append(st)
    return out


def keep(trail: Trail, k: int) -> Record | None:
    """The state a cycle freezes at: the strongest present state, the latest on a tie."""
    order = {"inferred": 0, "derived": 1, "observed": 2}
    best: Record | None = None
    for _rnd, _p, rec, _t in trail[-k:]:
        if rec is not None and (best is None or order[rec.authority] >= order[best.authority]):
            best = rec
    return best


def settle(rid: str) -> str:
    """The directive (or evidence) that would pin a record, by its kind."""
    a = _ADDR.search(rid)
    at = a.group(0) if a else "the address"
    kind = rid.split(":", 1)[0]
    if kind in ("entry", "cand", "island_promotion", "handler_root", "island"):
        return f'`entries: ["{at}"]` if {at} is code, else `force_data` over it; or a trace'
    if kind in ("vector_value", "vector_candidate", "state_machine"):
        return f"`entries` for the targets the vector at {at} holds, or a trace of its writes"
    if kind in ("r", "rts_target", "call_return", "tail_call"):
        return f"`no_return` or `inline_args` for the routine at {at}, `entries`, or a trace"
    if kind in ("ins", "block", "edge", "c", "infeasible"):
        return f"`force_code` or `force_data` at {at}, a `flag` at the branch, or a trace"
    return f"a directive at {at} (`entries`, `force_code`, `force_data`, `no_return`), or a trace"


def unsettled(
    history: dict[str, list[str | None]],
    trail: dict[str, Trail],
    last: int,
    decisions: frozenset[str],
) -> list[dict[str, Any]]:
    """One `not_converged` question per group of records still changing at round `last`
    (records that changed in the same rounds of the last cycles form a group)."""
    window = range(last - 2 * MAX_PERIOD, last + 1)
    groups: dict[tuple[int, ...], list[str]] = {}
    for rid, tr in trail.items():
        if not tr or tr[-1][0] < last - MAX_PERIOD:
            continue  # settled before the end
        key = tuple(r for r, _p, _x, _t in tr if r in window)
        groups.setdefault(key, []).append(rid)

    def lead_of(ids: list[str]) -> str:
        # a decision record first (what freezing and directives act on), then one at an address
        return min(ids, key=lambda r: (_type(trail[r]) not in decisions, not _ADDR.search(r), r))

    ranked = sorted(
        groups.items(),
        key=lambda g: (not any(_type(trail[r]) in decisions for r in g[1]), -len(g[1]), g[0]),
    )
    out = []
    for rounds, ids in ranked[:GROUPS]:
        lead = lead_of(ids)
        k = period(history[lead])
        tr = trail[lead]
        passes = sorted({p for r in ids for rnd, p, _x, _t in trail[r] if rnd in window})
        types = Counter(_type(trail[r]) for r in ids)
        shown = sorted(ids, key=lambda r: (_type(trail[r]) not in decisions, r))[:LISTED]
        cyc = f"a cycle of {k} rounds" if k else "no repeating cycle seen"
        most = ", ".join(f"{n} {t}" for t, n in types.most_common(4))
        out.append(
            {
                "id": f"not_converged:{lead}",
                "kind": "not_converged",
                "where": lead,
                "by": "runner",
                "authority": "inferred",
                "why": f"{len(ids)} records ({most}) still changed at round {last}, the round "
                f"cap, with {cyc}; {lead} leads them",
                "settle": settle(lead),
                "detail": {
                    "records": shown,
                    "count": len(ids),
                    "period": k,
                    "states": states(tr, k or min(len(tr), 4)),
                    "passes": passes,
                    "rounds": [min(rounds) if rounds else last, last],
                    "types": dict(types.most_common()),
                },
            }
        )
    return out


def _type(tr: Trail) -> str:
    return tr[-1][3]

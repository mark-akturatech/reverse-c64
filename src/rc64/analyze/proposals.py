"""The `proposals` pass: every round, check each proposal in `_proposals` of semantics.json
against the current store.

A proposal that passes every guard becomes a `proposal_claim` (authority `inferred`, supports
its cited ids), which `entries`, `vector_tracking`, `walk` and `resolve` read. Every proposal
gets one tool-written `proposal_outcome`: accepted, refused (with a reason code), lapsed,
superseded or deferred. The model's file is never edited. With no proposals the pass writes
nothing, so a run without them is the same as before.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.util import program_mask
from rc64.proposals import guards
from rc64.proposals.commands import COMMANDS, describe
from rc64.store.records import Record


class Proposals(Pass):
    name = "proposals"
    needs = frozenset({"image", "pinned", "ins", "block", "edge", "entry", "routine"})
    # every other record type of the load and analysis stages: set by the registry (`stages`)
    uses = frozenset({"object", "parked"})
    produces = frozenset({"proposal_claim", "proposal_outcome"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        props = [p for p in ctx.semantics.get("_proposals", []) if p.get("command") in COMMANDS]
        if not props:
            return
        fixed = guards.supersession(props)
        world = guards.World(view, program_mask(view))
        for p in props:
            v = fixed.get(p["id"])
            if v is None:
                # the subject as it was before this proposal's own claim changed the partition
                prior = view.get(f"pclaim:{p['id']}")
                sub = prior.data.get("subject") if prior is not None else None
                v = guards.check(p, world, sub)
            if v is None:
                continue  # about an object, and no partition exists yet: judged next round
            if v.outcome == "accepted" and f"pclaim:{p['id']}" in ctx.frozen:
                v = guards.refuse("unsettled", "see unknowns.json")
            data: dict[str, Any] = {
                "proposal": p["id"],
                "command": p["command"],
                "text": describe(p),
                "outcome": v.outcome,
            }
            if v.reason:
                data["reason"] = v.reason
            if v.detail:
                data["detail"] = v.detail
            if p.get("author"):
                data["author"] = p["author"]
            yield self.rec("proposal_outcome", f"outcome:{p['id']}", "derived", data)
            if v.outcome == "accepted" and v.claim is not None:
                yield self.rec(
                    "proposal_claim", f"pclaim:{p['id']}", "inferred", v.claim, p["evidence"]
                )

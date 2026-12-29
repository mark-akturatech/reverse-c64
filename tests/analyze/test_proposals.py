"""The proposals gateway: every guard and reason code on a real analysis.

Each case in `tests/data/proposals/guards.json` is a hand-written `_proposals` list for one
purpose-built program. A case analyses the program with the proposals, checks each outcome and
reason, and checks the byte-identical gate. One test asserts that every reason code of the
table is produced by some case.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from conftest import DATA, needs_kickass
from programs import Ran, _fill, proposals_from, rerun, run
from rc64.analyze.base import StoreView
from rc64.proposals import guards
from rc64.proposals.commands import REASONS
from rc64.store.records import Record

pytestmark = needs_kickass

CASES: dict[str, dict[str, Any]] = json.loads((DATA / "proposals" / "guards.json").read_text())[
    "cases"
]
# produced only once a later change writes the records the guard reads
NEEDS_LATER_CHANGE = {
    "vic_bank": "vic_layout_fact (static-hardware-passes)",
    # no program was found whose claim removes its own citation: tested on the pass directly
    "unsettled": "test_a_frozen_claim_is_deferred_unsettled",
}


def _case(name: str) -> tuple[Ran, list[dict[str, Any]]]:
    c = CASES[name]
    base = run(c["program"])
    r = rerun(base, c["proposals"], c.get("directives"))
    return r, proposals_from(base, c["proposals"])


@pytest.mark.parametrize("name", sorted(CASES))
def test_guard_case(name: str) -> None:
    r, props = _case(name)
    assert r.gate == "PASS", f"{name}: the rebuilt program is not byte-identical"
    assert r.res.converged
    for index, outcome, reason, *detail in CASES[name]["expect"]:
        pid = props[index]["id"]
        out = r.get(f"outcome:{pid}")
        assert out is not None, f"{name}: no outcome for proposal {index}"
        got = (out.data["outcome"], out.data.get("reason"))
        assert got == (outcome, reason), f"{name}[{index}]: {out.data}"
        if detail:
            assert _fill(detail[0], r.symbols) in out.data.get("detail", ""), out.data
        claim = r.get(f"pclaim:{pid}")
        wants_claim = outcome == "accepted" and props[index]["command"] != "retract"
        assert (claim is not None) == wants_claim
        if claim is not None:
            assert claim.authority == "inferred" and claim.data["basis"] == "proposal"
            assert set(claim.supports) == set(props[index]["evidence"])
    assert len(r.of("proposal_outcome")) == len(props)  # exactly one outcome each


def test_every_reason_code_is_produced_by_a_case() -> None:
    produced = {e[2] for c in CASES.values() for e in c["expect"] if e[2]}
    assert produced <= set(REASONS)
    missing = set(REASONS) - produced - set(NEEDS_LATER_CHANGE)
    assert not missing, f"no case produces {sorted(missing)}"


def test_reason_table_matches_outcomes() -> None:
    for c in CASES.values():
        for _i, outcome, reason, *_ in c["expect"]:
            if reason:
                assert REASONS[reason][0] == outcome


def test_no_proposals_writes_nothing() -> None:
    base = run("proposal_guards")
    r = rerun(base, [])
    assert not r.of("proposal_outcome") and not r.of("proposal_claim")
    assert {(o.id, o.content_hash) for o in r.res.view.all()} == {
        (o.id, o.content_hash) for o in base.res.view.all()
    }


# ---- guards a program cannot reach yet: hand-built views ---------------------------------------


def _view(*recs: Record) -> StoreView:
    v = StoreView()
    by: dict[str, dict[str, Record]] = {}
    for r in recs:
        by.setdefault(r.type, {})[r.id] = r
    for t, m in by.items():
        v.replace(t, m)
    return v


def _world(*recs: Record) -> guards.World:
    mask = bytearray(0x10000)
    mask[0x2000:0x8000] = b"\x01" * 0x6000
    return guards.World(_view(*recs), mask)


XREF = Record(
    "xref:$0810",
    "xref",
    "derived",
    {"site": "$0810", "mn": "lda", "mode": "abs", "base": "$6000", "kind": "read",
     "ranges": [["$6000", "$6001"]]},
)  # fmt: skip
SPRITES = {
    "id": "p:000000000001", "command": "data", "start": "$6000", "end": "$6040",
    "args": {"kind": "sprites"}, "evidence": ["xref:$0810"],
}  # fmt: skip


def test_vic_bank_is_checked_only_when_bank_facts_exist() -> None:
    v = guards.check(SPRITES, _world(XREF))
    assert v is not None and v.outcome == "accepted" and "bank not checked" in v.detail
    fact = Record("vic_bank:$0000", "vic_bank", "derived", {"bank": "$0000", "support": True})
    v = guards.check(SPRITES, _world(XREF, fact))
    assert v is not None and (v.outcome, v.reason) == ("refused", "vic_bank")
    fact = Record("vic_bank:$4000", "vic_bank", "derived", {"bank": "$4000", "support": True})
    v = guards.check(SPRITES, _world(XREF, fact))
    assert v is not None and v.outcome == "accepted" and v.detail == ""


def test_object_commands_wait_for_the_first_partition() -> None:
    p = {"id": "p:000000000002", "command": "kind", "addr": "$6000", "args": {"kind": "table"},
         "evidence": ["xref:$0810"]}  # fmt: skip
    assert guards.check(p, _world(XREF)) is None


def test_retract_of_an_unknown_id_is_bad_args() -> None:
    out = guards.supersession(
        [{"id": "p:00000000000a", "command": "retract", "ref": "p:ffffffffffff", "author": "a"}]
    )
    assert out["p:00000000000a"].reason == "bad_args"


def test_proposal_files_are_under_tests_data() -> None:
    assert (Path(DATA) / "proposals" / "guards.json").is_file()


def test_a_frozen_claim_is_deferred_unsettled() -> None:
    from rc64.analyze.base import RunContext  # noqa: PLC0415
    from rc64.analyze.proposals import Proposals  # noqa: PLC0415

    base = run("proposal_guards")
    (p,) = proposals_from(base, [{"command": "code", "addr": "{orphan}", "evidence": ["ins:{br}"]}])
    ctx = RunContext(b"", "t", {}, {"_proposals": [p]}, {})
    out = list(Proposals().run(base.res.view, ctx))
    assert [r.type for r in out] == ["proposal_outcome", "proposal_claim"]
    ctx.frozen = frozenset({f"pclaim:{p['id']}"})
    (only,) = list(Proposals().run(base.res.view, ctx))
    assert (only.data["outcome"], only.data["reason"]) == ("deferred", "unsettled")

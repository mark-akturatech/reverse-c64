"""The fixpoint runner and `rc64 why` (tasks 2.5, 2.6), with synthetic passes."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

import pytest

from conftest import DATA
from rc64.analyze.base import Changes, Pass, RunContext, StoreView
from rc64.analyze.runner import Runner
from rc64.cli import main
from rc64.store.records import Record


class Seed(Pass):
    name = "seed"
    produces = frozenset({"seed"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        yield self.rec("seed", "seed:1", "derived", {"n": 1})


class Flip(Pass):
    """An `entry` that alternates every round: A, B, A ... must freeze and park."""

    name = "flip"
    needs = frozenset({"seed"})
    uses = frozenset({"echo"})
    produces = frozenset({"entry"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        yield self.rec("entry", "entry:$1000", "derived", {"v": ctx.round % 2})


class Echo(Pass):
    """Copies what it sees, so `flip` is re-queued whenever the entry changed."""

    name = "echo"
    needs = frozenset({"entry"})
    produces = frozenset({"echo"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        for e in view.of("entry"):
            yield self.rec("echo", f"echo:{e.id}", "derived", dict(e.data))


class Tick(Pass):
    """Changes once (round 1 to round 2), so `same` runs a second time."""

    name = "tick"
    needs = frozenset({"seed"})
    uses = frozenset({"same"})
    produces = frozenset({"tick"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        yield self.rec("tick", "tick:1", "derived", {"r": min(ctx.round, 2)})


class Same(Pass):
    """Rewrites the same record every run: never a change."""

    name = "same"
    needs = frozenset({"seed"})
    uses = frozenset({"tick"})
    produces = frozenset({"same"})
    calls = 0

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        Same.calls += 1
        yield self.rec("same", "same:1", "derived", {"k": "v"})


class Watch(Pass):
    name = "watch"
    needs = frozenset({"same"})
    produces = frozenset({"watched"})
    calls = 0

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        Watch.calls += 1
        return []


def _ctx() -> RunContext:
    return RunContext(b"", "t")


def test_oscillation_is_frozen_and_parked() -> None:
    res = Runner({"load": [Seed()], "analysis": [Flip(), Echo()]}, _ctx()).run()
    assert res.converged
    assert [p["where"] for p in res.parked] == ["entry:$1000"]
    flips = [j for j in res.journal if j["id"] == "entry:$1000"]
    assert [j["round"] for j in flips] == sorted(j["round"] for j in flips)


def test_same_value_rewrite_requeues_nothing() -> None:
    Same.calls = Watch.calls = 0
    res = Runner({"load": [Seed()], "analysis": [Tick(), Same(), Watch()]}, _ctx()).run()
    assert res.converged
    assert Same.calls == 2  # re-run because tick changed
    assert Watch.calls == 1  # same's identical rewrite is not a change


def test_why_prints_history_in_round_order(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ws = tmp_path / "ws"
    assert main(["init", str(ws), str(DATA / "verify" / "hello.prg")]) == 0
    assert main(["analyze", str(ws)]) == 0
    capsys.readouterr()
    assert main(["why", "$0801-$0820", "-w", str(ws)]) == 0
    out = capsys.readouterr().out
    rounds = [int(ln.split()[1]) for ln in out.splitlines() if ln.startswith("round ")]
    assert rounds == sorted(rounds) and rounds


class Grow(Pass):
    """Round 1: a, b, c. Round 2: b changes, c goes, d comes. Then the same again."""

    name = "grow"
    needs = frozenset({"seed"})
    uses = frozenset({"told"})
    produces = frozenset({"item"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        late = ctx.round >= 2
        yield self.rec("item", "item:a", "derived", {"v": 0})
        yield self.rec("item", "item:b", "derived", {"v": int(late)})
        yield self.rec("item", "item:d" if late else "item:c", "derived", {"v": 0})


class Told(Pass):
    """Records what the runner says changed in `item` each time it runs."""

    name = "told"
    needs = frozenset({"item"})
    produces = frozenset({"told"})
    seen: list[object] = []

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        Told.seen.append(ctx.changed("item"))
        yield self.rec("told", "told:1", "derived", {"n": len(view.of("item"))})


def test_a_pass_is_told_which_ids_changed() -> None:
    Told.seen = []
    res = Runner({"analysis": [Seed(), Grow(), Told()]}, RunContext(b"", "x")).run()
    assert res.converged
    first, second = Told.seen
    assert first is None  # the first run: everything is new
    assert second == Changes(
        added=frozenset({"item:d"}),
        removed=frozenset({"item:c"}),
        changed=frozenset({"item:b"}),
    )


class Cited(Pass):
    """Evidence that exists only while no claim rests on it."""

    name = "cited"
    needs = frozenset({"seed"})
    uses = frozenset({"proposal_claim"})
    produces = frozenset({"island"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        if not view.of("proposal_claim"):
            yield self.rec("island", "island:$2000", "inferred", {"start": "$2000"})


class Claims(Pass):
    """A claim that is accepted only while its citation exists (the `proposals` pass in small)."""

    name = "claims"
    needs = frozenset({"seed"})
    uses = frozenset({"island"})
    produces = frozenset({"proposal_claim"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        if view.get("island:$2000") is not None:
            yield self.rec(
                "proposal_claim", "pclaim:p:0000000000aa", "inferred", {"k": 1}, ["island:$2000"]
            )


def test_a_claim_whose_effect_removes_its_citation_is_frozen_and_parked() -> None:
    res = Runner({"load": [Seed()], "analysis": [Cited(), Claims()]}, _ctx()).run()
    assert res.converged
    assert [p["where"] for p in res.parked] == ["pclaim:p:0000000000aa"]
    assert "frozen at absent" in res.parked[0]["why"]
    assert not res.view.of("proposal_claim")


class CitedTwice(Pass):
    """Evidence that comes, goes and comes back once while the analysis settles."""

    name = "cited"
    needs = frozenset({"seed"})
    uses = frozenset({"proposal_claim"})
    produces = frozenset({"island"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        if ctx.round != 2:
            yield self.rec("island", "island:$2000", "inferred", {"start": "$2000"})
        yield self.rec("island", "island:tick", "inferred", {"r": min(ctx.round, 4)})


def test_a_claim_that_follows_flickering_evidence_is_not_parked() -> None:
    res = Runner({"load": [Seed()], "analysis": [CitedTwice(), Claims()]}, _ctx()).run()
    assert res.converged and not res.parked
    assert [c.id for c in res.view.of("proposal_claim")] == ["pclaim:p:0000000000aa"]


class Cand(Pass):
    """A table candidate that is there for three rounds and then gone for good."""

    name = "cand"
    needs = frozenset({"seed"})
    uses = frozenset({"echo"})
    produces = frozenset({"table_cand"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        if ctx.round <= 3:
            yield self.rec("table_cand", "table_cand:1", "derived", {}, ["seed:1"])


class FromCand(Pass):
    """An entry that alternates between resting on the candidate (odd rounds, while it is there)
    and a weaker reading of its own: frozen at the first, which the candidate then leaves."""

    name = "from_cand"
    needs = frozenset({"seed", "table_cand"})
    uses = frozenset({"echo"})
    produces = frozenset({"entry"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        if view.get("table_cand:1") is not None and ctx.round % 2:
            yield self.rec("entry", "entry:$1000", "derived", {"v": 1}, ["table_cand:1"])
        else:
            yield self.rec("entry", "entry:$1000", "inferred", {"v": 0}, ["seed:1"])


def test_a_frozen_record_never_outlives_its_support() -> None:
    res = Runner({"load": [Seed()], "analysis": [Cand(), FromCand(), Echo()]}, _ctx()).run()
    assert res.converged
    assert [p["where"] for p in res.parked] == ["entry:$1000"]
    assert res.view.get("table_cand:1") is None
    e = res.view.get("entry:$1000")
    # the pass's own reading stands once the candidate the frozen state rested on is gone
    assert e is not None and e.supports == ("seed:1",) and e.data == {"v": 0}


class Gap(Pass):
    """An `entry` absent in round 2 only (its instruction was dropped for a round and came
    back), then the same as in round 1."""

    name = "gap"
    needs = frozenset({"seed"})
    uses = frozenset({"echo"})
    produces = frozenset({"entry"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        if ctx.round != 2:
            yield self.rec("entry", "entry:$1000", "derived", {"v": 1})


class Blink(Pass):
    """An `entry` present in rounds 1 and 3 and absent from then on: it alternated, and the
    round that freezes it (4) has it absent."""

    name = "blink"
    needs = frozenset({"seed"})
    uses = frozenset({"echo"})
    produces = frozenset({"entry"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        if ctx.round in (1, 3):
            yield self.rec("entry", "entry:$1000", "derived", {"v": 1})


def test_a_record_absent_for_one_round_is_not_an_oscillation() -> None:
    res = Runner({"load": [Seed()], "analysis": [Gap(), Echo()]}, _ctx()).run()
    # (before: X, absent, X was frozen and parked as an alternation in round 3)
    assert res.converged and not res.parked
    assert res.view.get("entry:$1000") is not None


def test_a_record_that_comes_and_goes_twice_is_frozen_present() -> None:
    res = Runner({"load": [Seed()], "analysis": [Blink(), Echo()]}, _ctx()).run()
    assert res.converged
    assert [p["where"] for p in res.parked] == ["entry:$1000"]
    # frozen at the stronger state, present, though the round that froze it had it absent
    # (before: the store kept the absent state of that round, and the frozen record never
    # came back, as it was in neither the store nor the pass's output after it)
    assert res.view.get("entry:$1000") is not None


class Loop(Pass):
    """An entry that rests on a vector the round before saw: present in round 1 by an
    assumption, then only where the vector is (`Vector` reads `Patch`, which runs after it)."""

    name = "loop_entry"
    needs = frozenset({"seed"})
    uses = frozenset({"vector_cell", "patched_ins"})
    produces = frozenset({"entry"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        if ctx.round == 1 or view.get("vector_cell:1") is not None:
            sup = ["vector_cell:1"] if ctx.round > 1 else ["seed:1"]
            yield self.rec("entry", "entry:$1000", "derived", {"v": 1}, sup)


class Vector(Pass):
    name = "loop_vector"
    needs = frozenset({"seed"})
    uses = frozenset({"patched_ins"})
    produces = frozenset({"vector_cell"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        if view.get("patched_ins:1") is not None:
            yield self.rec("vector_cell", "vector_cell:1", "derived", {}, ["patched_ins:1"])


class Patch(Pass):
    name = "loop_patch"
    needs = frozenset({"seed"})
    uses = frozenset({"entry"})
    produces = frozenset({"patched_ins"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        if view.get("entry:$1000") is not None:
            yield self.rec("patched_ins", "patched_ins:1", "derived", {}, ["entry:$1000"])


def test_an_entry_whose_support_alternates_with_it_is_frozen_absent() -> None:
    # entry, patch and vector chase each other around a loop two rounds long: the entry is
    # present in odd rounds, its vector in even ones. Frozen present it cannot stand (its
    # vector is gone in the rounds it is absent), so it is frozen absent and the loop settles
    res = Runner({"load": [Seed()], "analysis": [Loop(), Vector(), Patch()]}, _ctx()).run()
    assert res.converged
    assert res.view.get("entry:$1000") is None
    assert res.view.get("vector_cell:1") is None and res.view.get("patched_ins:1") is None
    (p,) = res.parked
    assert p["where"] == "entry:$1000" and p["why"].endswith("frozen at absent")


class Cycle3(Pass):
    """A record that goes A, B, absent, A, B, absent ... (a cycle of three rounds): what the
    `echo3` pass saw of it last decides its next state."""

    name = "cycle3"
    needs = frozenset({"seed"})
    uses = frozenset({"echo3"})
    produces = frozenset({"entry", "item"})
    kind = "entry"

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        seen = view.of("echo3")
        nxt = (int(seen[0].data["v"]) if seen else 0) + 1
        if nxt % 3:
            rid = "entry:$1000" if self.kind == "entry" else "item:$1000"
            yield self.rec(self.kind, rid, "derived", {"v": nxt % 3}, ["seed:1"])


class Echo3(Pass):
    name = "echo3"
    needs = frozenset({"seed"})
    uses = frozenset({"entry", "item"})
    produces = frozenset({"echo3"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        for e in view.of("entry") + view.of("item"):
            yield self.rec("echo3", "echo3:1", "derived", dict(e.data))


def test_a_cycle_of_three_rounds_is_frozen_and_parked() -> None:
    res = Runner({"load": [Seed()], "analysis": [Cycle3(), Echo3()]}, _ctx()).run()
    assert res.converged and res.rounds < 12
    [p] = res.parked
    assert p["where"] == "entry:$1000" and "cycle of 3 states" in p["why"]
    d = p["detail"]
    assert d["period"] == 3 and d["passes"] == ["cycle3"]
    assert [s["state"] == "absent" for s in d["states"]].count(True) == 1
    assert all(s["supports"] == ["seed:1"] for s in d["states"] if s["state"] != "absent")
    assert "entries" in p["settle"]
    # frozen at a present state: the last present one (both derived)
    assert res.view.get("entry:$1000") is not None
    assert res.view.get("entry:$1000").data["v"] == 2  # type: ignore[union-attr]
    assert not res.unsettled


def test_a_run_that_does_not_converge_says_what_cycles() -> None:
    """A record type that never freezes (`item`) cycles to the round cap: the run names it as
    an open question, with its cycle, the passes, its supports and the rounds."""
    c = Cycle3()
    c.kind = "item"
    res = Runner({"load": [Seed()], "analysis": [c, Echo3()]}, _ctx(), max_rounds=10).run()
    assert not res.converged and not res.parked
    lead = next(u for u in res.unsettled if u["where"] == "item:$1000")
    assert lead["kind"] == "not_converged" and lead["by"] == "runner"
    assert lead["authority"] == "inferred"
    d = lead["detail"]
    assert d["period"] == 3 and "item:$1000" in d["records"]
    assert set(d["records"]) == {"item:$1000", "echo3:1"}  # (they change together)
    assert d["passes"] == ["cycle3", "echo3"] and d["rounds"][1] == 10
    assert [s["supports"] for s in d["states"] if s["state"] != "absent"] == [["seed:1"]] * 2
    assert "round 10" in lead["why"] and lead["settle"]


class Settles(Pass):
    """Absent at first, then A, B, absent, A, B and B from then on."""

    name = "settles"
    needs = frozenset({"seed"})
    uses = frozenset({"echo3"})
    produces = frozenset({"entry"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        v = {1: 1, 2: 2, 3: 0, 4: 1}.get(ctx.round, 2)
        if v:
            yield self.rec("entry", "entry:$1000", "derived", {"v": v}, ["seed:1"])


def test_appeared_changed_and_went_once_is_not_frozen() -> None:
    res = Runner({"load": [Seed()], "analysis": [Settles(), Echo3()]}, _ctx()).run()
    assert res.converged and not res.parked
    assert res.view.get("entry:$1000").data["v"] == 2  # type: ignore[union-attr]

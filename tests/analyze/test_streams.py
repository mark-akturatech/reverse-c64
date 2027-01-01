"""The `stream_walk` pass: streams decoded with the grammar of their
command table, word lists, edges, stop rules, conflicts and format claims."""

from __future__ import annotations

from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, proposals_from, rerun, run
from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.resolve_claims import boundaries, candidates, schedule, sinks
from rc64.analyze.runner import PassError, Runner
from rc64.analyze.util import hx
from rc64.cli import main
from rc64.store.records import Record

pytestmark = needs_kickass


def _streams(r: Ran) -> dict[str, Any]:
    assert r.gate == "PASS" and r.res.converged
    return {s.data["start"]: s for s in r.of("stream_object")}


def _span(r: Ran, s: Any) -> tuple[int, int]:
    return int(s.data["start"][1:], 16), int(s.data["end"][1:], 16)


def _edges(r: Ran, kind: str) -> list[tuple[str, str, list[str]]]:
    return sorted(
        (e.data["from"], e.data["to"], e.data["operands"])
        for e in r.of("stream_edge")
        if e.data["kind"] == kind
    )


def test_patterns_and_their_word_list() -> None:
    r = run("int_pattern_player")
    got = _streams(r)
    sym = r.sym
    spans = {k: (s.data["end"], s.data["kind"]) for k, s in got.items()}
    assert spans == {
        hx(sym("list")): (hx(sym("pat1")), "word_list"),
        hx(sym("pat1")): (hx(sym("pat2")), "music"),  # the SID sink names the kind
        hx(sym("pat2")): (hx(sym("pat3")), "music"),
        hx(sym("pat3")): (hx(sym("pat3") + 3), "music"),
    }
    for s in got.values():
        assert s.authority == "derived" and s.data["size_evidence"] == "grammar"
        assert s.data["table"] in s.supports
        o = r.get(f"d:{s.data['start']}")  # each is an object of its own, with the stream's kind
        assert o is not None and o.data["kind"] == s.data["kind"] and o.authority == "derived"
    lst = hx(sym("list"))
    at = [sym("list") + 2 * n for n in range(3)]
    assert _edges(r, "list") == [
        (hx(a), hx(sym(f"pat{n + 1}")), [hx(a), hx(a + 2)]) for n, a in enumerate(at)
    ]
    # the $FE that ends a pattern names the next one through the list entry it reads
    assert _edges(r, "next") == [
        (hx(sym("pat2") - 1), hx(sym("pat2")), [hx(sym("list") + 2), hx(sym("list") + 4)]),
        (hx(sym("pat3") - 1), hx(sym("pat3")), [hx(sym("list") + 4), hx(sym("list") + 6)]),
    ]
    assert got[lst].data["stride"] == 2
    assert not r.of("stream_conflict") and not r.of("unknown.stream_walk")
    assert not [o for o in r.of("object") if o.data.get("kind") == "island"]


def test_three_voices_through_vectors_and_copied_starts() -> None:
    r = run("stream_voices")
    got = _streams(r)
    sym = r.sym
    (t,) = r.of("command_table")
    # `get_note` and `get_pattern` jump through a vector: one fetch and one list per voice
    assert t.data["fetch"]["pointers"] == [hx(sym("np") + 2 * n) for n in range(3)]
    assert t.data["lists"] == [
        {"pointer": hx(sym("lp") + 2 * n), "fills": [hx(sym("np") + 2 * n)]} for n in range(3)
    ]
    # the starts come from the tables `init` copies into the pointers, byte by byte
    music = {k for k, s in got.items() if s.data["kind"] == "music"}
    assert music == {hx(sym(f"m{n}")) for n in range(1, 6)}
    lists = {k: s.data["end"] for k, s in got.items() if s.data["kind"] == "word_list"}
    assert lists == {
        hx(sym("l1")): hx(sym("l2")),
        hx(sym("l2")): hx(sym("l3")),
        hx(sym("l3")): hx(sym("m1")),
    }
    assert all(s.authority == "derived" for s in got.values())
    assert got[hx(sym("m5"))].data["end"] == hx(sym("m5") + 3)
    assert not r.of("stream_conflict") and not r.of("unknown.stream_walk")


def test_jump_call_and_two_runs() -> None:
    r = run("int_jump_call")
    got = _streams(r)
    sym = r.sym
    script, tail, sub = sym("script"), sym("tail"), sym("sub")
    assert {k: s.data["end"] for k, s in got.items()} == {
        hx(script): hx(script + 5),  # up to and with the call's operands
        hx(script + 5): hx(script + 8),  # the call returns here: the jump
        hx(tail): hx(tail + 3),
        hx(sub): hx(sub + 3),
    }
    # the 16 bytes the jump skips are read by no command, and are not claimed
    for a in range(script + 8, tail):
        assert not any(_span(r, s)[0] <= a < _span(r, s)[1] for s in got.values())
    assert _edges(r, "call") == [(hx(script + 2), hx(sub), [hx(script + 3), hx(script + 5)])]
    assert _edges(r, "jump") == [(hx(script + 5), hx(tail), [hx(script + 6), hx(script + 8)])]
    assert all(s.data["kind"] == "command_stream" for s in got.values())


def test_unknown_count_ends_the_object() -> None:
    r = run("int_paths_disagree")
    got = _streams(r)
    data = r.sym("data")
    (s,) = got.values()
    assert _span(r, s) == (data, data + 2) and s.data["size_evidence"] == "grammar"
    (u,) = r.of("unknown.stream_walk")
    assert u.data["where"] == hx(data + 2) and hx(r.sym("odd")) in u.data["why"]
    assert "propose format" in u.data["settle"]


def test_argument_read_as_command_is_a_conflict() -> None:
    r = run("stream_conflict")
    got = _streams(r)
    s1, s2 = r.sym("s1"), r.sym("s2")
    (c,) = r.of("stream_conflict")
    assert c.data["kind"] == "decode" and c.data["addr"] == hx(s2)
    assert c.data["readings"] == ["arg", "cmd"] and len(c.data["walks"]) == 2
    assert all(any(w.endswith(f"@{hx(a)}") for w in c.data["walks"]) for a in (s1, s2))
    spans = sorted(_span(r, s) for s in got.values())
    assert spans == [(s1, s1 + 1), (s2 + 2, s2 + 5)]  # the bytes in dispute belong to neither


@pytest.mark.parametrize("name", ["calls_three", "sm_intro_states", "shape_player"])
def test_no_command_table_no_records(name: str) -> None:
    r = run(name)
    assert not r.of("stream_object") and not r.of("stream_edge") and not r.of("stream_conflict")
    assert not r.of("unknown.stream_walk")


def test_format_claim_fills_a_gap_and_loses_to_a_derived_count() -> None:
    base = run("int_paths_disagree")
    props = [
        {
            "command": "format",
            "addr": "{data}",
            "author": "t",
            "args": {
                "grammar": {
                    "commands": {
                        "$80": {"args": 1, "handler": "{odd}"},
                        "$81": {"args": 2, "handler": "{one}"},
                    }
                }
            },
            "evidence": ["command_table:{run}"],
        }
    ]
    r = rerun(base, props)
    (pid,) = [p["id"] for p in proposals_from(base, props)]
    out = r.get(f"outcome:{pid}")
    assert out is not None and out.data["outcome"] == "accepted"
    got = _streams(r)
    data = base.sym("data")
    (s,) = got.values()
    # $80 now takes one argument, so the walk reaches the end; what it decodes is inferred
    assert _span(r, s) == (data, data + 7) and s.authority == "inferred"
    assert f"pclaim:{pid}" in s.supports
    (c,) = r.of("stream_conflict")
    assert c.data["kind"] == "grammar" and c.data["command"] == "$81"
    assert (c.data["derived"], c.data["claimed"]) == (1, 2)
    assert set(c.supports) == {c.data["table"], c.data["claim"]}
    assert not r.of("unknown.stream_walk")
    o = r.get(f"d:{hx(data)}")
    assert o is not None and o.authority == "inferred" and o.data["kind"] == "command_stream"


def test_a_stream_object_needs_supports() -> None:
    class Bad(Pass):
        name = "stream_walk"
        produces = frozenset({"stream_object"})

        def run(self, view: StoreView, ctx: RunContext) -> list[Record]:
            return [self.rec("stream_object", "stream:$1000", "derived", {"start": "$1000"})]

    with pytest.raises(PassError, match="no supports"):
        Runner({"load": [Bad()]}, RunContext(b"", "t", {}, {}, {})).run()


def test_an_inferred_stream_beats_a_detector_guess() -> None:
    view = StoreView()
    data = {"start": "$2000", "end": "$2010", "kind": "music", "size_evidence": "grammar"}
    for auth, tier in (("inferred", 3), ("derived", 2)):
        view.replace(
            "stream_object",
            {"stream:$2000": Record("stream:$2000", "stream_object", auth, data, ("x",))},
        )
        guess = {"start": "$2000", "end": "$2040", "kind": "table", "score": 9}
        view.replace("cand", {"cand:t": Record("cand:t", "cand", "inferred", guess)})
        cands = candidates(view, [])
        assert {c.source: c.tier for c in cands} == {"stream:$2000": tier, "cand:t": 4}
        assert [c.source for c in schedule(cands)] == ["stream:$2000"]


def test_status_counts_streams(capsys: pytest.CaptureFixture[str]) -> None:
    r = run("int_pattern_player")
    size = sum(_span(r, s)[1] - _span(r, s)[0] for s in r.of("stream_object"))
    assert main(["status", str(r.ws.root)]) == 0
    assert f"streams: 4 objects, {size} bytes, 0 conflicts\n" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("dst", "entry", "end"),
    [
        ("$D400", "$2019", "$2019"),
        ("$D500", "$2019", "$2019"),  # (the SID's registers show again every 32 bytes)
        ("$D400", "$201B", "$201D"),  # nothing starts where the registers end: the whole run
        ("$C000", "$2019", "$201D"),  # a copy into memory is data to its last byte
    ],
)
def test_a_copy_to_the_sid_ends_where_a_routine_follows_its_registers(
    dst: str, entry: str, end: str
) -> None:
    """29 bytes go to a chip with 25 registers a program can set. What the last four hold does
    nothing there: a routine that starts with them is whole, and no part of the table."""
    view = StoreView()
    span = {"start": "$2000", "end": "$201D"}
    copy = {"src": "$2000", "src_end": "$201D", "dst": dst, "sites": ["$1002", "$1005"]}
    table = {**span, "kind": "table", "size_evidence": "counter", "sites": ["$1002"]}
    sink = {**span, "kind": "sid_data", "evidence": ["copy", "flow"]}
    for rec in (
        Record("copy:a", "copy", "derived", copy, ("x",)),
        Record("acc:a", "accessor", "derived", table, ("x",)),
        Record("sink:a", "sink", "derived", sink, ("copy:a",)),
        Record("r:e", "routine", "inferred", {"entry": entry, "blocks": []}, ("x",)),
    ):
        view.replace(rec.type, {rec.id: rec})
    got = {(hx(c.start), hx(c.end)) for c in candidates(view, [])}
    assert got == {("$2000", end)}
    assert [hx(b) for b in boundaries(view)] == ["$2000", end]
    assert [hx(e) for _s, e, _k in sinks(view)] == [end]


@pytest.mark.parametrize(
    ("how", "length", "ends"),
    [
        ("handler", 6, ("$2024", "$2000")),  # a vector leads there
        ("called", 6, ("$2024", "$2000")),
        ("island", 6, ("$20AC", "$2080")),  # only looks like code: no better than the guess
        ("called", 1, ("$20AC", "$2080")),  # a call into memory that is filled later
    ],
)
def test_a_guessed_end_stops_where_the_program_enters_code(
    how: str, length: int, ends: tuple[str, str]
) -> None:
    """A table nothing bounds, its sink and a shape the detectors guess do not swallow the
    interrupt handler that follows the table's last entry."""
    view = StoreView()
    span = {"start": "$2000", "end": "$20AC"}
    table = {**span, "kind": "table", "size_evidence": "fallback", "sites": ["$1002"]}
    block = {"start": "$2024", "end": "$2040", "ins": [hx(0x2024 + n) for n in range(length)]}
    rows = [
        Record("acc:a", "accessor", "inferred", table, ("x",)),
        Record("sink:a", "sink", "inferred", {**span, "kind": "bitmap", "evidence": ["flow"]},
               ("acc:a",)),
        Record("cand:a", "cand", "inferred", {"start": "$2000", "end": "$2080", "kind": "sprites"}),
        Record("block:$2024", "block", "inferred", block, ("x",)),
        Record("r:$2024", "routine", "inferred", {
            "entry": "$2024", "blocks": ["$2024"],
            "kind": "handler" if how == "handler" else "subroutine"}, ("x",)),
    ]  # fmt: skip
    if how == "called":
        call = {"src": "$1010", "dst": "$2024", "kind": "call"}
        rows.append(Record("edge:c", "edge", "inferred", call, ("x",)))
    for rec in rows:
        view.replace(rec.type, {rec.id: rec})
    got = {c.source: hx(c.end) for c in candidates(view, [])}
    assert (got["acc:a"], got["sink:a"]) == (ends[0], ends[0])
    assert got.get("cand:a", "$2000") == ends[1]  # (not one whole shape before the code)


@pytest.mark.parametrize(
    ("evidence", "calls", "end"),
    [("word_table", 1, "$2024"), ("counter", 2, "$2024"), ("counter", 1, "$20AC")],
)
def test_a_tables_reach_ends_at_proven_code(evidence: str, calls: int, end: str) -> None:
    """A table of words as long as its index could reach ends at the first routine behind the
    entries a dispatch read, and one sized by a counter at a routine called from two places."""
    view = StoreView()
    words = evidence == "word_table"
    table = {"start": "$2000", "end": "$20AC", "kind": "word_table" if words else "table",
             "size_evidence": evidence, "sites": ["$1002"]}  # fmt: skip
    block = {"start": "$2024", "end": "$2030", "ins": ["$2024", "$2026", "$2028", "$202A"]}
    rows = [
        Record("acc:a", "accessor", "derived" if words else "inferred", table, ("x",)),
        Record("block:$2024", "block", "derived", block, ("x",)),
        Record("r:$2024", "routine", "derived",
               {"entry": "$2024", "blocks": ["$2024"], "kind": "subroutine"}, ("x",)),
        *(Record(f"edge:{n}", "edge", "derived",
                 {"src": hx(0x1010 + n), "dst": "$2024", "kind": "call"}, ("x",))
          for n in range(calls)),
    ]  # fmt: skip
    if words:
        entries = {"lo": "$2000", "hi": "$2001", "count": 18, "words": True}
        rows.append(Record("dispatch_table:t", "dispatch_table", "derived", entries, ("x",)))
    for rec in rows:
        view.replace(rec.type, {**view.map(rec.type), rec.id: rec})
    assert next(hx(c.end) for c in candidates(view, []) if c.source == "acc:a") == end

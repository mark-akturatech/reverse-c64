"""Accepted claims reach the partition (proposals-gateway group 5): `entries`,
`vector_tracking`, `walk` and `resolve` act on a `proposal_claim`, the result is authority
`inferred`, proven evidence and directives still win, and the gate passes every time."""

from __future__ import annotations

from typing import Any

from conftest import needs_kickass
from programs import Ran, proposals_from, rerun, run
from rc64.analyze.util import hx
from rc64.proposals import filing

pytestmark = needs_kickass


def _go(
    name: str, proposals: list[dict[str, Any]], directives: dict[str, Any] | None = None
) -> tuple[Ran, Ran, list[str]]:
    base = run(name)
    r = rerun(base, proposals, directives)
    assert r.gate == "PASS" and r.res.converged and not r.res.parked
    return base, r, [p["id"] for p in proposals_from(base, proposals)]


def _outcome(r: Ran, pid: str) -> tuple[str, str | None]:
    o = r.get(f"outcome:{pid}")
    assert o is not None
    return o.data["outcome"], o.data.get("reason")


def _obj(r: Ran, oid: str) -> Any:
    o = r.get(oid)
    assert o is not None, f"{oid} missing: {[x.id for x in r.of('object')]}"
    return o


CODE = [{"command": "code", "addr": "{orphan}", "evidence": ["ins:{br}"], "author": "t"}]


def test_code_claim_becomes_an_inferred_entry() -> None:
    base, r, (pid,) = _go("proposal_guards", CODE)
    orphan = hx(base.sym("orphan"))
    assert _obj(base, f"u:{orphan}").data["class"] == "unknown"
    assert _outcome(r, pid) == ("accepted", None)
    e = r.get(f"entry:{orphan}")
    assert e is not None and e.authority == "inferred"
    assert e.data["kind"] == "dispatch" and e.data["sources"] == ["proposal"]
    assert f"pclaim:{pid}" in e.supports
    assert r.get(f"u:{orphan}") is None
    assert _obj(r, f"c:{orphan}").data["class"] == "code"
    ins = r.get(f"ins:{orphan}")
    assert ins is not None and ins.authority == "inferred"


def test_a_directive_entry_at_the_same_address_promotes_it() -> None:
    base, r, (pid,) = _go("proposal_guards", CODE, {"entries": ["{orphan}"]})
    orphan = hx(base.sym("orphan"))
    e = r.get(f"entry:{orphan}")
    assert e is not None and e.authority != "inferred"
    assert "proposal" in e.data["sources"] and len(e.data["sources"]) == 2
    claim = r.get(f"pclaim:{pid}")
    assert claim is not None and claim.authority == "inferred"  # the claim itself stays inferred
    (row,) = filing.listing(r.ws)
    assert row["claim"] == "promoted" and row["claim_detail"] == e.authority
    assert "accepted, promoted (" in filing.listing_lines([row])[0]


def test_target_claim_writes_the_indirect_edge() -> None:
    props = [
        {"command": "target", "site": "{go}", "target": "{handler}",
         "evidence": ["ins:{go}", "xref:{wlo}"]}
    ]  # fmt: skip
    base, r, (pid,) = _go("proposal_target", props)
    go, h = hx(base.sym("go")), hx(base.sym("handler"))
    assert base.get(f"edge:{go}>{h}:indirect_jump") is None
    assert _outcome(r, pid) == ("accepted", None)
    edge = r.get(f"edge:{go}>{h}:indirect_jump")
    assert edge is not None and edge.authority == "inferred"
    vv = r.get(f"vector_value:proposal>{h}@{go}")
    assert vv is not None and vv.authority == "inferred" and vv.supports == (f"pclaim:{pid}",)
    assert _obj(r, f"c:{h}").data["class"] == "code"


def test_target_refused_when_the_cited_writer_stores_another_word() -> None:
    props = [
        {"command": "target", "site": "{go}", "target": "{sub}",
         "evidence": ["ins:{go}", "xref:{w1}"]}
    ]  # fmt: skip
    base, r, (pid,) = _go("proposal_guards", props)
    assert _outcome(r, pid) == ("refused", "writer_contradicts")
    assert not r.of("proposal_claim")


def test_vector_cell_claim_tracks_a_cell_nothing_jumps_through() -> None:
    props = [
        {"command": "cell", "cell": "{hook}", "args": {"role": "vector"},
         "evidence": ["xref:{copy}"]}
    ]  # fmt: skip
    base, r, (pid,) = _go("cell_no_jmp", props)
    hook, h = hx(base.sym("hook")), hx(base.sym("handler"))
    assert _obj(base, f"u:{h}").data["class"] == "unknown"
    assert _outcome(r, pid) == ("accepted", None)
    vv = r.get(f"vector_value:{hook}>{h}")
    assert vv is not None and vv.authority == "inferred" and vv.data["proposed"]
    assert f"pclaim:{pid}" in vv.supports
    e = r.get(f"entry:{h}")
    assert e is not None and e.authority == "inferred"
    assert _obj(r, f"c:{h}").data["class"] == "code"


INLINE = [
    {"command": "inline-args", "routine": "{skip2}", "args": {"size": 2},
     "evidence": ["ins:{bump}"]}
]  # fmt: skip


def test_inline_args_claim_walks_like_the_detected_case() -> None:
    base, r, (pid,) = _go("proposal_inline", INLINE)
    args, after = hx(base.sym("args")), hx(base.sym("after"))
    assert base.get(f"ins:{args}") is not None  # the arguments decoded as an instruction
    assert _outcome(r, pid) == ("accepted", None)
    assert r.get(f"ins:{args}") is None
    ia = r.get(f"inline_arg_bytes:{args}")
    assert ia is not None and ia.authority == "inferred" and ia.data["end"] == after
    assert ia.supports == (f"pclaim:{pid}",)
    assert _obj(r, f"d:{args}").data["kind"] == "inline_args"
    assert r.get(f"ins:{after}") is not None


def test_inline_args_directive_wins_over_the_claim() -> None:
    d = {"inline_args": [{"routine": "{skip2}", "size": 1}]}
    base, r, (pid,) = _go("proposal_inline", INLINE, d)
    args = base.sym("args")
    ia = r.get(f"inline_arg_bytes:{hx(args)}")
    assert ia is not None and ia.data["end"] == hx(args + 1) and ia.authority != "inferred"
    assert f"pclaim:{pid}" not in ia.supports


NORET = [{"command": "no-return", "routine": "{bail}", "evidence": ["ins:{drop}"]}]


def test_no_return_claim_stops_the_walk_after_the_call() -> None:
    base, r, (pid,) = _go("proposal_noreturn", NORET)
    junk = hx(base.sym("junk"))
    assert base.get(f"ins:{junk}") is not None  # walked as a JAM after the call
    assert _outcome(r, pid) == ("accepted", None)
    assert r.get(f"ins:{junk}") is None
    assert _obj(r, f"u:{junk}").data["class"] == "unknown"


def test_no_return_claim_on_a_routine_a_directive_names_is_ignored() -> None:
    d = {"no_return": ["{bail}"]}
    base, r, (pid,) = _go("proposal_noreturn", NORET, d)
    assert _outcome(r, pid) == ("accepted", None)
    assert r.get(f"ins:{hx(base.sym('junk'))}") is None


# ---- resolve ------------------------------------------------------------------------------------


def test_data_claim_beats_a_detector_guess() -> None:
    props = [
        {"command": "data", "start": "{text}", "end": "{text+12}", "args": {"kind": "text"},
         "evidence": ["xref:{lt}"]}
    ]  # fmt: skip
    base, r, (pid,) = _go("proposal_guards", props)
    o = _obj(r, f"d:{hx(base.sym('text'))}")
    assert o.data["kind"] == "text" and o.authority == "inferred"
    assert o.supports == (f"pclaim:{pid}",)
    assert {b["kind"] for b in o.data["beat"]} == {"screen_text"}
    assert filing.listing(r.ws)[0].get("claim") == "won"


def test_data_claim_yields_to_accessor_proven_extents() -> None:
    props = [
        {"command": "data", "start": "{tbla}", "end": "{tblb+4}", "args": {"kind": "table"},
         "evidence": ["acc:{tblb}:counter:{tblb+4}"]}
    ]  # fmt: skip
    base, r, (pid,) = _go("proposal_guards", props)
    assert _outcome(r, pid) == ("accepted", None)
    for label in ("tbla", "tblb"):
        o = _obj(r, f"d:{hx(base.sym(label))}")
        assert o.authority == "derived" and o.data["kind"] == "screen_data"
        assert f"pclaim:{pid}" in [b["by"] for b in o.data["beat"]]
        old = _obj(base, o.id)
        assert (o.data["start"], o.data["end"]) == (old.data["start"], old.data["end"])
    (row,) = filing.listing(r.ws)
    assert row["claim"] == "beaten" and row["claim_detail"].startswith("by copy:")
    assert "accepted, beaten by" in filing.listing_lines([row])[0]


def test_kind_claim_replaces_a_guess_and_never_a_proven_kind() -> None:
    props = [
        {"command": "kind", "addr": "{tbla}", "args": {"kind": "table"}, "evidence": ["xref:{la}"]},
        {"command": "kind", "addr": "{text}", "args": {"kind": "text"}, "evidence": ["xref:{lt}"]},
    ]
    base, r, (proven, guess) = _go("proposal_guards", props)
    t = _obj(r, f"d:{hx(base.sym('tbla'))}")
    assert t.data["kind"] == "screen_data"
    assert {"by": f"pclaim:{proven}", "kind": "table", "lost_to": "proven screen_data"} in (
        t.data["beat"]
    )
    x = _obj(r, f"d:{hx(base.sym('text'))}")
    assert x.data["kind"] == "text" and f"pclaim:{guess}" in x.supports
    rows = {row["id"]: row.get("claim") for row in filing.listing(r.ws)}
    assert rows == {proven: "beaten", guess: "won"}


def test_extent_claim_moves_an_inferred_end() -> None:
    props = [
        {"command": "extent", "addr": "$0842", "args": {"end": "$0880"},
         "evidence": ["cand:padding:$0855"]}
    ]  # fmt: skip
    base, r, (pid,) = _go("detectors", props)
    assert _obj(base, "d:$0842").data["end"] == "$0856"
    o = _obj(r, "d:$0842")
    assert o.data["end"] == "$0880" and o.data["kind"] == "text"
    assert o.supports == (f"pclaim:{pid}",)


def test_split_claim_cuts_a_guess_and_never_a_proven_extent() -> None:
    props = [
        {"command": "split", "addr": "$2000", "args": {"at": "$2100"},
         "evidence": ["cand:sprites:$2000"]}
    ]  # fmt: skip
    base, r, (pid,) = _go("detectors", props)
    a, b = _obj(r, "d:$2000"), _obj(r, "d:$2100")
    assert (a.data["end"], b.data["end"]) == ("$2100", "$2800")
    assert f"pclaim:{pid}" in a.supports and f"pclaim:{pid}" in b.supports
    # over an accessor-proven table the cut loses and the object is unchanged
    props = [
        {"command": "split", "addr": "{tbl}", "args": {"at": "{tbl+2}"},
         "evidence": ["xref:{cut}"]}
    ]  # fmt: skip
    base, r, (pid,) = _go("proposal_split_proven", props)
    t = hx(base.sym("tbl"))
    o = _obj(r, f"d:{t}")
    assert o.data["end"] == _obj(base, f"d:{t}").data["end"] and o.authority == "derived"
    assert f"pclaim:{pid}" in [x["by"] for x in o.data["beat"]]
    assert filing.listing(r.ws)[0]["claim"] == "beaten"


MERGE = [
    {"command": "merge", "addr": "{tbl}", "other": "{tbl+4}",
     "evidence": ["acc:{tbl}:counter:{tbl+8}"]}
]  # fmt: skip


def test_merge_claim_joins_two_objects_and_stays_accepted() -> None:
    base, r, (pid,) = _go("proposal_merge", MERGE)
    t = base.sym("tbl")
    assert _obj(base, f"d:{hx(t + 4)}").data["kind"] == "table"
    o = _obj(r, f"d:{hx(t)}")
    assert o.data["end"] == hx(t + 8) and o.authority == "inferred"
    assert f"pclaim:{pid}" in o.supports
    assert r.get(f"d:{hx(t + 4)}") is None
    # self-support: the absorbed object is gone, and the claim is judged on its recorded subject
    assert _outcome(r, pid) == ("accepted", None)
    claim = r.get(f"pclaim:{pid}")
    assert claim is not None and claim.data["subject"]["other_start"] == hx(t + 4)
    # and a further analysis of the same workspace keeps it
    again = rerun(base, MERGE)
    assert {x.id: x.content_hash for x in again.of("object")} == {
        x.id: x.content_hash for x in r.of("object")
    }


def test_listing_before_analysis_and_as_json(tmp_path: Any, capsys: Any) -> None:
    import json  # noqa: PLC0415
    import shutil  # noqa: PLC0415

    from rc64.cli import main  # noqa: PLC0415

    base = run("proposal_guards")
    shutil.copytree(base.ws.root, tmp_path / "ws")
    w = ["-w", str(tmp_path / "ws")]
    assert main(["propose", "list", *w]) == 0
    assert capsys.readouterr().out.strip() == "no proposals"
    orphan, br = hx(base.sym("orphan")), hx(base.sym("br"))
    assert main(["propose", "code", orphan, "--evidence", f"ins:{br}", "--author", "t", *w]) == 0
    pid = capsys.readouterr().out.splitlines()[0]
    assert main(["propose", "list", *w]) == 0
    assert "unchecked" in capsys.readouterr().out
    rerun(base, root=tmp_path)
    assert main(["propose", "list", "--json", *w]) == 0
    (row,) = json.loads(capsys.readouterr().out)
    assert row["id"] == pid and row["outcome"] == "accepted" and row["claim"] == "won"
    assert row["text"] == f"code {orphan}" and row["author"] == "t"
    assert main(["propose", "list", *w]) == 0
    line = capsys.readouterr().out.strip()
    assert line.startswith(f"{pid}  code {orphan}") and "accepted" in line

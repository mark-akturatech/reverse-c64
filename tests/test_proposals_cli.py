"""Filing proposals: the command table, stable ids, the touch rule, and
`rc64 propose` with its pre-check, duplicates, retraction and listing."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, rerun, run
from rc64.analyze.util import hx
from rc64.cli import main
from rc64.proposals import commands
from rc64.proposals.commands import BadCommand, build, proposal_id
from rc64.proposals.touch import spans, touches
from rc64.store.workspace import Workspace

pytestmark = needs_kickass

FORMS: list[tuple[str, list[str], dict[str, Any], dict[str, Any]]] = [
    ("code", ["$87F6"], {}, {"addr": "$87F6"}),
    ("target", ["$6103", "$c200"], {}, {"site": "$6103", "target": "$C200"}),
    ("cell", ["$BCCC"], {"role": "vector"}, {"cell": "$BCCC", "args": {"role": "vector"}}),
    (
        "data",
        ["$2000-$2040"],
        {"kind": "sprites", "stride": "64"},
        {"start": "$2000", "end": "$2040", "args": {"kind": "sprites", "stride": 64}},
    ),
    ("kind", ["$2000", "table"], {}, {"addr": "$2000", "args": {"kind": "table"}}),
    ("extent", ["$2000"], {"end": "$2100"}, {"addr": "$2000", "args": {"end": "$2100"}}),
    ("split", ["$2000"], {"at": "$2040"}, {"addr": "$2000", "args": {"at": "$2040"}}),
    ("merge", ["$2000", "$2040"], {}, {"addr": "$2000", "other": "$2040"}),
    ("no-return", ["$C100"], {}, {"routine": "$C100"}),
    ("inline-args", ["$C100"], {"size": "2"}, {"routine": "$C100", "args": {"size": 2}}),
    (
        "inline-args",
        ["$C100"],
        {"terminator": "$00"},
        {"routine": "$C100", "args": {"terminator": 0}},
    ),
    (
        "format",
        ["$3000"],
        {"grammar": '{"commands": {}}'},
        {"addr": "$3000", "args": {"grammar": {"commands": {}}}},
    ),
    ("retract", ["p:0123456789ab"], {"reason": "gate_failed"}, {"ref": "p:0123456789ab"}),
]


@pytest.mark.parametrize("form", FORMS, ids=lambda f: f[0])
def test_every_command_parses_its_documented_form(form: Any) -> None:
    command, words, opts, want = form
    p = build(command, words, opts)
    assert p["command"] == command
    for k, v in want.items():
        assert p[k] == v
    assert command in commands.COMMANDS[command].usage


@pytest.mark.parametrize(
    ("command", "words", "opts"),
    [
        ("data", ["$2400-$2000"], {"kind": "sprites"}),
        ("data", ["$2000"], {"kind": "sprites"}),
        ("data", ["$2000-$2040"], {}),
        ("code", [], {}),
        ("code", ["zzz"], {}),
        ("cell", ["$00FB"], {"role": "counter"}),
        ("inline-args", ["$C100"], {}),
        ("inline-args", ["$C100"], {"size": "2", "terminator": "0"}),
        ("format", ["$3000"], {"grammar": "{not json"}),
        ("retract", ["p:0123456789ab"], {"reason": "because"}),
        ("frobnicate", ["$1000"], {}),
    ],
)
def test_a_malformed_command_is_refused(command: str, words: list[str], opts: Any) -> None:
    with pytest.raises(BadCommand):
        build(command, words, opts)


def test_ids_are_stable_and_ignore_author_date_and_reasoning() -> None:
    p = {**build("code", ["$87F6"], {}), "evidence": ["ins:$87F4", "edge:$1000>$87F6:jump"]}
    a = proposal_id(p)
    assert a == "p:" + a[2:] and len(a) == 14
    assert proposal_id({**p, "author": "x", "date": "2020-01-01", "reasoning": "y"}) == a
    assert proposal_id({**p, "evidence": list(reversed(p["evidence"]))}) == a
    assert proposal_id({**p, "evidence": ["ins:$87F4"]}) != a
    assert proposal_id({**p, "addr": "$87F7"}) != a
    k1 = {**build("kind", ["$2000", "table"], {}), "evidence": []}
    k2 = {**build("kind", ["$2000", "text"], {}), "evidence": []}
    assert proposal_id(k1) != proposal_id(k2)
    assert commands.subject_key(k1) == commands.subject_key(k2)


def test_reason_table_is_complete() -> None:
    outcomes = {o for o, _ in commands.REASONS.values()}
    assert outcomes == {"refused", "lapsed", "superseded", "deferred"}
    assert all(m and not m.endswith(".") for _, m in commands.REASONS.values())
    assert set(commands.CONSUMERS.values()) == {
        "stream_walk",
        "entries",
        "vector_tracking",
        "resolve",
        "walk",
        None,
    }


# (program, record id with {labels}, an address it touches, an address it does not)
TOUCH: list[tuple[str, str, str, str]] = [
    ("table_dispatch_six", "ins:{start}", "{start}", "{h0}"),
    ("table_dispatch_six", "edge:{start}>{start+3}:fallthrough", "{start+3}", "{h0}"),
    ("table_dispatch_six", "entry:{start}", "{start}", "{start+1}"),
    ("table_dispatch_six", "r:{start}", "{start+5}", "{h1}"),
    ("table_dispatch_six", "block:{start}", "{start+3}", "{h0}"),
    ("table_dispatch_six", "acc:{lo}:counter:{hi}", "{lo+5}", "{hi}"),
    ("table_dispatch_six", "table_cand:{lo}:split", "{hi+5}", "{t0}"),
    ("table_dispatch_six", "dispatch_table:{lo}:{hi}@$0822", "{lo}", "{t0}"),
    ("table_dispatch_six", "vector_value:$00FB>{h0}@$0822", "{h0}", "{h1}"),
    ("table_dispatch_six", "vector_cell:$00FB", "$00FB", "$00FD"),
    ("table_dispatch_six", "pointer:$00FB", "$00FC", "$00FD"),
    ("table_dispatch_six", "rts_target:$082F", "{r2}", "{h0}"),
    ("table_dispatch_six", "sink:screen_data:{t5}:$0876", "{t5+2}", "{t0}"),
    ("table_dispatch_six", "xref:{start}", "$DC00", "$DC02"),
    ("table_dispatch_six", "c:{start}", "{start+9}", "{h0}"),
    ("copy_code_c000", "copy:{payload}>$C000", "$C03F", "$C040"),
    ("copy_code_c000", "copy:{payload}>$C000", "{payload+63}", "{buffer}"),
    ("copy_code_c000", "fill:{buffer}:$0897", "{buffer+31}", "{payload}"),
    ("copy_code_c000", "role:{copy}:{payload}", "{payload+1}", "{buffer}"),
]


@pytest.mark.parametrize("case", TOUCH, ids=lambda c: c[1].split(":")[0])
def test_what_a_cited_record_touches(case: Any) -> None:
    from programs import _fill  # noqa: PLC0415
    from rc64.analyze.util import parse_hex  # noqa: PLC0415

    name, rid, inside, outside = case
    r = run(name)
    rec = r.get(_fill(rid, r.symbols))
    assert rec is not None, f"{rid} is not a record of {name}"
    assert spans(rec)
    a, b = parse_hex(_fill(inside, r.symbols)), parse_hex(_fill(outside, r.symbols))
    assert touches(rec, [(a, a + 1)])
    assert not touches(rec, [(b, b + 1)])


# ---- the CLI ------------------------------------------------------------------------------------


def _ws(r: Ran, tmp_path: Path) -> list[str]:
    shutil.copytree(r.ws.root, tmp_path / "ws")
    return ["-w", str(tmp_path / "ws")]


def _props(tmp_path: Path) -> list[dict[str, Any]]:
    return Workspace(tmp_path / "ws").proposals()


def test_file_a_code_proposal(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    r = run("proposal_guards")
    w = _ws(r, tmp_path)
    orphan, br = hx(r.sym("orphan")), hx(r.sym("br"))
    args = ["propose", "code", orphan, "--evidence", f"ins:{br}", "--why", "falls into it"]
    assert main([*args, "--author", "mark", *w]) == 0
    out = capsys.readouterr().out.splitlines()
    (p,) = _props(tmp_path)
    assert out[0] == p["id"] and out[1] == "expected: accepted"
    assert p["command"] == "code" and p["addr"] == orphan and p["evidence"] == [f"ins:{br}"]
    assert p["reasoning"] == "falls into it" and p["author"] == "mark"
    assert len(p["date"]) == 10 and p["checked"] == [f"ins:{br}"]
    sem = json.loads((tmp_path / "ws" / ".rc64" / "semantics.json").read_text())
    assert sem["_version"] == 2
    # the same idea again, whoever files it, is a duplicate
    assert main([*args, "--author", "someone", *w]) == 2
    assert p["id"] in capsys.readouterr().err
    assert len(_props(tmp_path)) == 1
    # the pass agrees with the pre-check
    again = rerun(r, root=tmp_path)
    o = again.get(f"outcome:{p['id']}")
    assert o is not None and o.data["outcome"] == "accepted" and again.gate == "PASS"


def test_range_out_of_order_files_nothing(tmp_path: Path) -> None:
    w = _ws(run("proposal_guards"), tmp_path)
    assert main(["propose", "data", "$2400-$2000", "--kind", "sprites", *w]) == 2
    assert _props(tmp_path) == []


def test_unknown_citation_is_not_filed(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    w = _ws(run("proposal_guards"), tmp_path)
    cite = "edge:$1234>$C000:jump"
    assert main(["propose", "code", "$C000", "--evidence", cite, *w]) == 2
    assert f"citation_unknown: {cite}" in capsys.readouterr().err
    assert _props(tmp_path) == []


def test_expected_refusal_is_still_filed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    r = run("proposal_guards")
    w = _ws(r, tmp_path)
    rng = f"{hx(r.sym('start'))}-{hx(r.sym('start') + 4)}"
    cite = f"xref:{hx(r.sym('sub'))}"
    assert main(["propose", "data", rng, "--kind", "table", "--evidence", cite, *w]) == 0
    assert "expected: refused proven_code" in capsys.readouterr().out
    assert len(_props(tmp_path)) == 1


def test_live_only_guards_are_named_in_the_precheck(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    r = run("proposal_guards")
    w = _ws(r, tmp_path)
    go, w1 = hx(r.sym("go")), hx(r.sym("w1"))
    ev = ["--evidence", f"ins:{go}", f"xref:{w1}"]
    assert main(["propose", "target", go, hx(r.sym("sub")), *ev, *w]) == 0
    out = capsys.readouterr().out
    assert "expected: accepted" in out and "writer_contradicts not checked before analysis" in out
    (p,) = _props(tmp_path)
    o = rerun(r, root=tmp_path).get(f"outcome:{p['id']}")
    assert o is not None and o.data["reason"] == "writer_contradicts"  # the pass decides


def test_retract_by_its_author(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    r = run("proposal_guards")
    w = _ws(r, tmp_path)
    file = ["propose", "code", hx(r.sym("orphan")), "--evidence", f"ins:{hx(r.sym('br'))}"]
    assert main([*file, "--author", "mark", *w]) == 0
    pid = capsys.readouterr().out.splitlines()[0]
    assert main(["propose", "retract", "p:ffffffffffff", "--author", "mark", *w]) == 2
    assert main(["propose", "retract", pid, "--author", "bob", *w]) == 0
    assert "expected: refused not_own_proposal" in capsys.readouterr().out
    assert main(["propose", "retract", pid, "--author", "mark", *w]) == 0
    assert "expected: accepted" in capsys.readouterr().out
    again = rerun(r, root=tmp_path)
    o = again.get(f"outcome:{pid}")
    assert o is not None and (o.data["outcome"], o.data["reason"]) == ("superseded", "retracted")
    assert again.get(f"pclaim:{pid}") is None
    base = {(x.id, x.content_hash) for x in r.of("object")}
    assert {(x.id, x.content_hash) for x in again.of("object")} == base


def test_reasons_lists_every_code(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["propose", "--reasons"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert [ln.split()[0] for ln in lines] == list(commands.REASONS)
    assert all(ln.split()[1] == commands.REASONS[ln.split()[0]][0] for ln in lines)


def test_propose_needs_current_facts(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    w = _ws(run("proposal_guards"), tmp_path)
    (tmp_path / "ws" / ".rc64" / "facts.json").unlink()
    assert main(["propose", "code", "$0842", "--evidence", "ins:$0840", *w]) == 2
    assert "rc64 analyze" in capsys.readouterr().err

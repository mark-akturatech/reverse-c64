"""Interpreter loops in the `idioms` pass (idioms spec): fetch routines, command tables with
argument counts and effects, and the player, decruncher and library shapes."""

from __future__ import annotations

from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64.analyze.util import hx
from rc64.cli import main

pytestmark = needs_kickass


def _table(name: str) -> tuple[Ran, Any, dict[Any, dict[str, Any]]]:
    r = run(name)
    assert r.gate == "PASS" and r.res.converged
    (t,) = r.of("command_table")
    return r, t, {c.get("value", "other"): c for c in t.data["commands"]}


def _match(r: Ran, family: str, sym: str) -> Any:
    m = r.get(f"idiom_match:{family}:{hx(r.sym(sym))}")
    assert m is not None, [x.id for x in r.of("idiom_match")]
    return m


def test_fetch_through_an_indirect_jump() -> None:
    r = run("int_fetch_indirect")
    assert r.gate == "PASS"
    for fn, ptr in (("gn1", "p1"), ("gn2", "p2"), ("gn3", "p3")):
        m = _match(r, "fetch", fn)
        assert m.data["pointers"] == [hx(r.sym(ptr))] and m.data["step"] == 1
        assert m.authority == "derived"
    # `JSR get_note` is one fetch through whichever pointer the state machine selects
    g = _match(r, "fetch", "get_note")
    assert sorted(g.data["pointers"]) == sorted(hx(r.sym(p)) for p in ("p1", "p2", "p3"))
    assert g.data["step"] == 1 and "via" in g.data
    assert len([m for m in r.of("idiom_match") if m.data["family"] == "fetch"]) == 4


def test_archon_pattern_commands() -> None:
    r, t, cmd = _table("int_pattern_player")
    assert t.authority == "derived" and t.data["site"] == hx(r.sym("cmd"))
    assert t.data["fetch"]["routine"] == f"r:{hx(r.sym('get_note'))}"
    assert set(cmd) == {0xFF, 0xFE, 0xFD, 0xFB, 0x00, 0xFC, "other"}
    assert cmd["other"]["range"] == "other" and cmd["other"]["args"] == 1  # a note
    assert cmd[0xFB]["args"] == 1 and cmd[0xFB]["handler"] == hx(r.sym("setdly"))
    assert all(cmd[v]["args"] == 0 for v in (0xFF, 0xFE, 0xFD, 0x00, 0xFC))
    assert cmd[0xFF]["effect"] == "end"
    assert [cmd[v]["effect"] for v in (0xFD, 0xFB, 0x00, 0xFC, "other")] == ["plain"] * 5
    # next pattern: the pointer is loaded from the word list behind `lp`
    assert cmd[0xFE]["effect"] == "next" and cmd[0xFE]["lists"] == [hx(r.sym("lp"))]
    assert t.data["lists"] == [{"pointer": hx(r.sym("lp")), "fills": [hx(r.sym("np"))]}]
    assert t.data["sink"] == "sid" and cmd["other"]["sink"] == "sid"
    assert not [u for u in r.of("unknown.idioms") if u.data["kind"] == "command_args"]


def test_paths_that_disagree_leave_the_count_open() -> None:
    r, _t, cmd = _table("int_paths_disagree")
    assert cmd[0x80]["args"] is None and cmd[0x81]["args"] == 1
    (u,) = [u for u in r.of("unknown.idioms") if u.data["kind"] == "command_args"]
    assert hx(r.sym("odd")) in u.data["why"] and "propose format" in u.data["settle"]


def test_stream_jump_call_and_return() -> None:
    r, _t, cmd = _table("int_jump_call")
    assert (cmd[1]["effect"], cmd[1]["args"]) == ("jump", 2)
    assert (cmd[2]["effect"], cmd[2]["args"]) == ("call", 2)
    assert (cmd[3]["effect"], cmd[3]["args"]) == ("return", 0)
    assert (cmd[4]["effect"], cmd[4]["args"], cmd[4]["sink"]) == ("plain", 1, "vic")
    assert cmd["other"]["effect"] == "end"
    assert cmd[1]["handler"] == hx(r.sym("jump"))


def test_player_shape() -> None:
    r = run("shape_player")
    assert r.gate == "PASS"
    m = _match(r, "player", "play")
    assert m.authority == "inferred" and len(m.supports) == 3
    assert all(s.startswith("ins:") and r.get(s) is not None for s in m.supports)
    assert "three SID voice groups" in m.data["rules"][0]
    # one voice is not a player
    assert not [
        x for x in run("int_pattern_player").of("idiom_match") if x.data["family"] == "player"
    ]


def test_decruncher_shape() -> None:
    r = run("shape_decruncher")
    assert r.gate == "PASS"
    m = _match(r, "decruncher", "unpack")
    assert m.authority == "inferred" and len(m.data["rules"]) == 3
    assert hx(r.sym("src")) in m.data["rules"][0] and hx(r.sym("dst")) in m.data["rules"][1]
    assert hx(r.sym("from")) in m.data["rules"][2]
    assert f"ins:{hx(r.sym('copy'))}" in m.supports


def test_signature_names_the_player() -> None:
    r = run("sig_player")
    (sig,) = r.of("signature_match")
    m = _match(r, "player", "player")
    assert m.supports == (sig.id,) and m.data["name"] == sig.data["name"]
    assert m.data["entry"] == "init"


def test_status_counts_command_tables(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["status", str(run("int_pattern_player").ws.root)]) == 0
    assert "command tables: 1 (7 of 7 commands counted)\n" in capsys.readouterr().out
    assert main(["status", str(run("int_paths_disagree").ws.root)]) == 0
    assert "command tables: 1 (2 of 3 commands counted)\n" in capsys.readouterr().out

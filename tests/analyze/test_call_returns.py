"""Calls into code rc64 cannot see return (`call-returns`).

A `JSR` into code written at run time (a player copied in, zeros a store may overwrite) walks its
return at `inferred` where the decoded image bytes do not return, and the state after it is a
call to unknown code. A `JSR` to a ROM address the port maps to the ROM is the ROM call, whatever
RAM routine a site with an unknown port decoded at the same address.
"""

from __future__ import annotations

import functools

from conftest import needs_kickass
from programs import Ran, run, run_snapshot
from rc64.analyze.finish.call_walk import CallWalker
from rc64.analyze.util import hx

pytestmark = needs_kickass


@functools.cache
def written() -> Ran:
    r = run("call_runtime_written")
    assert r.gate == "PASS", "the rebuilt program is not byte-identical"
    assert r.res.converged, f"did not converge ({r.res.still_changing})"
    return r


@functools.cache
def wild() -> Ran:
    r = run_snapshot("call_zeros_wild", fill=0)
    assert r.gate == "PASS"
    assert r.res.converged, f"did not converge ({r.res.still_changing})"
    return r


@functools.cache
def kernal() -> Ran:
    r = run_snapshot("call_kernal_port", fill=0)
    assert r.gate == "PASS"
    assert r.res.converged, f"did not converge ({r.res.still_changing})"
    return r


def auth(r: Ran, a: int) -> str | None:
    x = r.get(f"ins:{hx(a)}")
    return x.authority if x is not None else None


def edge(r: Ran, src: int, dst: int, kind: str) -> dict[str, object] | None:
    e = r.get(f"edge:{hx(src)}>{hx(dst)}:{kind}")
    return None if e is None else {"auth": e.authority, **e.data}


def state(r: Ran, a: int) -> dict[str, str]:
    st = r.get(f"state:{hx(a)}")
    assert st is not None, f"no state at {hx(a)}"
    return st.data["state"]  # type: ignore[no-any-return]


# ---- code written at run time ------------------------------------------------------------------


def test_a_call_into_a_copied_player_returns_as_proven_code() -> None:
    r = written()
    play, after = r.sym("play"), r.sym("after")
    assert any(
        int(g.data["start"][1:], 16) <= play < int(g.data["end"][1:], 16)
        for g in r.of("generated_region")
    )
    call = edge(r, after - 3, play, "call")
    assert call is not None and call["maybe"] == "runtime_written" and call["auth"] == "inferred"
    back = edge(r, after - 3, after, "fallthrough")
    assert back is not None
    # a proven copy writes the callee: the return is proven, as for a target not loaded
    assert back["auth"] == "derived"
    assert back["after_call"] is True and back["callee"] == "runtime_written"
    assert auth(r, after) == "derived"


def test_the_state_after_it_is_a_call_to_unknown_code() -> None:
    r = written()
    st = state(r, r.sym("after"))
    assert "$00C0" not in st  # (1 before the call: the player may write it)
    assert "A" not in st
    # the port is spared: no `state_port` record, so it is the seed's
    assert r.get(f"state_port:{hx(r.sym('after'))}") is None


def test_zeros_nothing_writes_still_stop_the_walk() -> None:
    r = written()
    idle, gone = r.sym("idle"), r.sym("gone")
    call = edge(r, gone - 3, idle, "call")
    assert call is not None and "maybe" not in call
    assert edge(r, gone - 3, gone, "fallthrough") is None
    assert auth(r, gone) is None


def test_zeros_an_unbounded_store_may_write_are_written_at_run_time() -> None:
    r = wild()
    after = r.sym("after")
    call = edge(r, after - 3, 0x3000, "call")
    assert call is not None and call["maybe"] == "runtime_written"
    assert auth(r, 0x3000) == "inferred"
    back = edge(r, after - 3, after, "fallthrough")
    assert back is not None and back["callee"] == "runtime_written"
    # (zeros only some store may reach: the return is a guess)
    assert back["auth"] == "inferred"
    assert auth(r, after) == "inferred"


# ---- calls the port sends to the ROM -----------------------------------------------------------


def test_a_kernal_call_under_a_kernal_port_returns() -> None:
    r = kernal()
    done = r.sym("done")
    # a site with an unknown port walked RAM at $FFBD (a BRK that never returns)
    ram = r.get("r:$FFBD")
    assert ram is not None and ram.data["no_return"]
    call = edge(r, done - 3, 0xFFBD, "call")
    assert call is not None and call.get("external") and call["symbol"] == "SETNAM"
    assert edge(r, done - 3, done, "fallthrough") is not None
    assert auth(r, done) == "derived"


def test_the_same_call_under_an_unknown_port_returns_at_inferred() -> None:
    r = kernal()
    maybe = r.sym("maybe")
    back = edge(r, maybe - 3, maybe, "fallthrough")
    assert back is not None and back["auth"] == "inferred"
    assert auth(r, maybe) == "inferred"


def test_a_rom_entry_above_zeros_nothing_writes_is_the_rom_call() -> None:
    r = kernal()
    put = r.sym("put")
    call = edge(r, put - 3, 0xFFD2, "call")
    assert call is not None and call.get("external") and call["symbol"] == "CHROUT"
    assert r.get("r:$FFD2") is None


def test_a_kernal_port_takes_the_rom_call_alone() -> None:
    r = kernal()
    assert r.get("r:$FFE4") is not None  # the RAM routine `guess` may reach
    assert state(r, r.sym("back")).get("$00C0") == "$01"


def test_the_finish_walks_take_the_port_rule_too() -> None:
    r = kernal()
    w = CallWalker(r.res.view)
    assert w.ok
    named, done = r.sym("named"), r.sym("done")
    (entry,) = w.contexts[named].values()
    walk = w.walk(named, entry)
    assert done in walk.states  # past `JSR SETNAM`, not stopped at the BRK in RAM
    kept, back = r.sym("kept"), r.sym("back")
    (entry,) = w.contexts[kept].values()
    st = w.walk(kept, entry).states[back]
    assert st.cell(0xC0, w.env).members(256) == frozenset({1})  # type: ignore[arg-type]

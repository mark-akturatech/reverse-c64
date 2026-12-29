"""Words installed through patched immediates (`patched-vectors`).

A handler installs its successor from `LDA #<next / LDX #>next`, and another block patches both
immediates as a pair. The oracle is not relational, so each byte holds two values and the four
crossed words look alike; the `pointers` pass pairs the patch writers by block (`patched_writers`)
and `vector_tracking` takes only the paired words as values.
"""

from __future__ import annotations

import functools

from conftest import needs_kickass
from programs import Ran, run
from rc64.analyze.util import hx, parse_hex

pytestmark = needs_kickass


@functools.cache
def chain() -> Ran:
    r = run("patched_vector_chain")
    assert r.gate == "PASS", "the rebuilt program is not byte-identical"
    assert r.res.converged, f"did not converge ({r.res.still_changing})"
    return r


def entries(r: Ran) -> set[int]:
    return {parse_hex(x.data["entry"]) for x in r.of("routine")}


def values(r: Ran, cell: int) -> dict[int, str]:
    return {
        parse_hex(v.data["target"]): v.authority
        for v in r.of("vector_value")
        if v.data["cell"] == hx(cell)
    }


def candidates(r: Ran, cell: int) -> set[int]:
    return {
        parse_hex(v.data["target"]) for v in r.of("vector_candidate") if v.data["cell"] == hx(cell)
    }


def test_the_patched_install_pairs_its_patch_writers() -> None:
    r = chain()
    p = r.get("pointer:$0314")
    assert p is not None
    assert {parse_hex(w["target"]) for w in p.data["writers"]} >= {r.sym("h1"), r.sym("h2")}
    (pw,) = p.data["patched_writers"]
    h2 = r.sym("h2")
    assert parse_hex(pw["target"]) == r.sym("h3")
    assert (parse_hex(pw["lo_imm"]), parse_hex(pw["hi_imm"])) == (h2, h2 + 5)
    assert (parse_hex(pw["lo_store"]), parse_hex(pw["hi_store"])) == (h2 + 2, h2 + 7)
    assert [parse_hex(x) for x in pw["via"]] == [r.sym("inst"), r.sym("inst") + 2]


def test_the_next_handler_is_a_value_and_walked() -> None:
    r = chain()
    h2, h3 = r.sym("h2"), r.sym("h3")
    got = values(r, 0x0314)
    assert got.get(h3) == "derived"
    assert r.get(f"handler_root:{hx(h3)}") is not None
    assert h3 in entries(r)
    # the crossed words no pair gives stay candidates, never entries
    crossed = {(h2 & 0xFF) | (h3 & 0xFF00), (h3 & 0xFF) | (h2 & 0xFF00)}
    assert crossed <= candidates(r, 0x0314)
    assert not crossed & got.keys()
    assert not crossed & entries(r)


def test_a_patched_jmp_takes_both_paired_targets() -> None:
    r = chain()
    jv, a1, b1 = r.sym("jv"), r.sym("a1"), r.sym("b1")
    at = {
        parse_hex(v.data["target"])
        for v in r.of("vector_value")
        if v.data["cell"] == hx(jv + 1) and v.data.get("site") == hx(jv)
    }
    assert {a1, b1} <= at
    assert {a1, b1} <= entries(r)
    crossed = {(a1 & 0xFF) | (b1 & 0xFF00), (b1 & 0xFF) | (a1 & 0xFF00)}
    assert not crossed & at


def test_patch_writers_in_two_routines_give_no_value() -> None:
    r = chain()
    jw, c2 = r.sym("jw"), r.sym("c2")
    p = r.get(f"pointer:{hx(jw + 1)}")
    assert p is not None and not p.data.get("patched_writers")
    assert c2 not in values(r, jw + 1)
    assert c2 in candidates(r, jw + 1)
    assert c2 not in entries(r)


def test_the_patch_writers_immediates_link_to_what_they_install() -> None:
    r = chain()
    h2, h3, inst = r.sym("h2"), r.sym("h3"), r.sym("inst")

    def link(site: int) -> tuple[str, int]:
        x = r.get(f"imm_link:{hx(site)}")
        assert x is not None, hx(site)
        return x.data["half"], parse_hex(x.data["target"])

    assert link(h2) == ("lo", h3)
    assert link(h2 + 5) == ("hi", h3)
    assert link(inst) == ("lo", h2)  # the patched instruction keeps its image word
    assert link(inst + 2) == ("hi", h2)
    pj, b1 = r.sym("patchj"), r.sym("b1")
    assert link(pj) == ("lo", b1)
    assert link(pj + 5) == ("hi", b1)
    # the source says `#<label` at the patch writer, not the bare byte
    (line,) = [
        x
        for x in r.main_asm(orig=True).splitlines()
        if x.rstrip().endswith(f"{hx(h2)}: A9 {h3 & 0xFF:02X}")
    ]
    assert line.split()[:2][1].startswith("#<"), line


def test_a_patched_immediate_loads_the_union() -> None:
    r = chain()
    h2, h3, inst = r.sym("h2"), r.sym("h3"), r.sym("inst")
    st = r.get(f"state:{hx(inst + 2)}")
    assert st is not None
    assert st.data["state"]["A"] == f"{{${h2 & 0xFF:02X},${h3 & 0xFF:02X}}}"

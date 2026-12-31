"""A vector whose low half alone is changed: the high half is the page all its stores give."""

from __future__ import annotations

from conftest import needs_kickass
from programs import run_snapshot
from rc64.analyze import vector_pairs
from rc64.cpu.domain_abstract import AV, const, top
from rc64.cpu.state import AState, Env

pytestmark = needs_kickass


def test_every_step_of_a_raster_chain_in_one_page_is_code() -> None:
    r = run_snapshot("vector_low_half", port=0x37)
    assert r.gate == "PASS"
    for step in ("first", "second", "third", "fourth"):
        at = f"${r.sym(step):04X}"
        assert r.get(f"handler_root:{at}") is not None, step
        got = r.get(f"entry:{at}")
        assert got is not None and got.data["proven"], step


def test_zeros_below_a_rom_entry_are_no_routine() -> None:
    r = run_snapshot("vector_low_half", port=0x37)
    assert r.get("r:$FF84") is None
    calls = [e.data for e in r.of("edge") if e.data["dst"] == "$FF84"]
    assert [(c.get("external"), c.get("symbol")) for c in calls] == [(True, "IOINIT")]


def _post(**cells: AV) -> AState:
    st = AState()
    for name, v in cells.items():
        st.mem[int(name[1:], 16)] = v
    return st


def test_two_pages_or_an_unknown_one_give_no_word() -> None:
    low, page, other = const(0x46), const(0x80), const(0x90)
    both, alone = _post(_0314=low, _0315=page), _post(_0314=const(0x55))

    def words(*posts: AState, high: set[int]) -> list[tuple[int, int]]:
        return vector_pairs.page_words(list(enumerate(posts)), 0x0314, 0x0315, Env(), high)

    assert words(both, alone, high={0}) == [(0x8055, 1)]
    assert words(both, alone, _post(_0314=low, _0315=other), high={0, 2}) == []
    unknown = _post(_0314=low, _0315=top())
    # a store of the high half with an unknown value; a store that may be anywhere
    assert words(both, alone, unknown, high={0, 2}) == []
    assert words(both, alone, unknown, high={0}) == [(0x8055, 1), (0x8046, 2)]

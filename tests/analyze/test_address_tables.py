"""Tables of code addresses nothing is proven to read (`address_tables`): one program per form.

A candidate makes its targets inferred code and never a proven entry; vector tracking alone
promotes a table, when proven code reads it by index into an indirect transfer.
"""

from __future__ import annotations

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64.analyze.util import hx, parse_hex

pytestmark = needs_kickass

HANDLERS = ("one", "two", "three")


def ok(name: str) -> Ran:
    r = run(name)
    assert r.gate == "PASS", f"{name}: the rebuilt program is not byte-identical"
    assert r.res.converged, f"{name}: did not converge ({r.res.still_changing})"
    return r


def walked_as_inferred(r: Ran, cand_id: str) -> None:
    for h in HANDLERS:
        a = r.sym(h)
        e = r.get(f"entry:{hx(a)}")
        assert e is not None and e.authority == "inferred" and not e.data["proven"]
        assert e.data["sources"] == ["address_table"] and cand_id in e.supports
        i = r.get(f"ins:{hx(a)}")
        assert i is not None and i.authority == "inferred"
        assert r.obj(a).data["class"] == "code"
    # nothing reads the table by index into a jump: vector tracking has nothing to promote
    assert not r.of("vector_value") and not r.of("dispatch_table")


@pytest.mark.parametrize(
    ("name", "form", "minus_one"),
    [("addr_table_words", "words", False), ("addr_table_minus_one", "words_minus_one", True)],
)
def test_word_table_targets_are_inferred_code(name: str, form: str, minus_one: bool) -> None:
    r = ok(name)
    (c,) = r.of("table_cand")
    t = r.sym("table")
    assert c.authority == "inferred"
    assert c.data["form"] == form and c.data["minus_one"] is minus_one
    assert c.data["ranges"] == [[hx(t), hx(t + 6)]] and c.data["count"] == 3
    assert [parse_hex(x) for x in c.data["targets"]] == [r.sym(h) for h in HANDLERS]
    assert not c.data["adopted"]
    walked_as_inferred(r, c.id)


def test_split_table_targets_are_inferred_code_with_a_reference_each() -> None:
    r = ok("addr_table_split")
    (c,) = r.of("table_cand")
    lows, highs = r.sym("lows"), r.sym("highs")
    assert c.data["form"] == "split" and not c.data["minus_one"]
    assert (parse_hex(c.data["lo"]), parse_hex(c.data["hi"])) == (lows, highs)
    assert [parse_hex(x) for x in c.data["targets"]] == [r.sym(h) for h in HANDLERS]
    walked_as_inferred(r, c.id)
    refs = {x.data["island"]: x for x in r.of("island_ref") if x.data["kind"] == "split_table"}
    assert set(refs) == {f"island:{hx(r.sym(h))}" for h in HANDLERS}
    for i, h in enumerate(HANDLERS):
        assert refs[f"island:{hx(r.sym(h))}"].data["at"] == hx(lows + i)


def test_two_addresses_in_a_row_are_not_a_table() -> None:
    r = ok("addr_table_two_hits")
    assert not r.of("table_cand")
    assert r.get(f"island:{hx(r.sym('one'))}") is not None  # still found, still only an island
    for h in HANDLERS:
        assert r.get(f"entry:{hx(r.sym(h))}") is None
        assert r.get(f"ins:{hx(r.sym(h))}") is None


def test_only_an_indexed_read_into_a_jump_promotes_a_table() -> None:
    # proven code reads lo/hi by index into JMP ($FB): vector tracking owns the table and gives
    # the derived targets; the candidate over the same cells stays inferred and adds no entry
    r = ok("table_dispatch_six")
    (c,) = r.of("table_cand")
    assert (parse_hex(c.data["lo"]), parse_hex(c.data["hi"])) == (r.sym("lo"), r.sym("hi"))
    assert c.data["form"] == "split" and c.data["count"] == 6 and c.authority == "inferred"
    (tid,) = c.data["adopted"]
    table = r.get(tid)
    assert table is not None and table.type == "dispatch_table" and table.authority == "derived"
    for i in range(6):
        e = r.get(f"entry:{hx(r.sym(f'h{i}'))}")
        assert e is not None and e.authority == "derived"
        assert all(s.startswith("vector:") for s in e.data["sources"])
    assert not [e for e in r.of("entry") if "address_table" in e.data["sources"]]

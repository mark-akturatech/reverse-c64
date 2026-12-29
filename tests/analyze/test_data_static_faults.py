"""data-static-faults: the static rules A5's data pass showed wrong, each on a
small program of its own."""

from __future__ import annotations

from conftest import needs_kickass
from programs import run

pytestmark = needs_kickass


def _h(a: int) -> str:
    return f"${a:04X}"


def test_word_dispatch_tables_are_one_object_of_words_each() -> None:
    r = run("word_tables_side")
    assert r.gate == "PASS"
    tables = {d.data["lo"]: d.data for d in r.of("dispatch_table")}
    for name, n in (("first", 3), ("second", 2), ("third", 3), ("fourth", 2)):
        a = r.sym(name)
        d = tables[_h(a)]
        assert d["words"] is True and d["count"] == n and d["hi"] == _h(a + 1)
        o = r.obj(a)
        assert (o.data["start"], o.data["end"], o.data["kind"]) == (
            _h(a), _h(a + 2 * n), "address_table"
        )  # fmt: skip
    # the table a state machine reads with an unbounded index stops where the next one starts
    (sm,) = [s for s in r.of("state_machine") if s.data["table"] == _h(r.sym("third"))]
    assert sm.data["bound"]["count"] == 3
    src = r.main_asm()
    assert ".word sub_" in src and src.count(".word ") == 4


def test_tables_a_pointer_is_loaded_from_hold_addresses() -> None:
    r = run("pointer_tables")
    assert r.gate == "PASS"
    kinds = {o.data["start"]: o.data.get("kind") for o in r.of("object")}
    # a word table of variable addresses inside the VIC's charset window: addresses, not glyphs
    cells = r.sym("cells")
    assert kinds[_h(cells)] == "word_table" and r.obj(cells).data["end"] == _h(cells + 4)
    assert kinds[_h(r.sym("messages"))] == "word_table"
    # low and high columns, loaded in one routine and read in another
    for col, pair in (("streams_lo", "streams_hi"), ("streams_hi", "streams_lo")):
        a = r.sym(col)
        assert kinds[_h(a)] == "address_table" and r.obj(a).data["end"] == _h(a + 3)
        (acc,) = [x for x in r.of("accessor") if x.data["start"] == _h(a)]
        assert acc.data["size_evidence"] == "pointer_table" and acc.data["pair"] == _h(r.sym(pair))


def test_reads_through_a_table_loaded_pointer() -> None:
    r = run("pointer_tables")
    reads = {p.data["cell"]: p.data for p in r.of("pointer_read")}
    msgs = reads["$00FB"]
    assert msgs["starts"] == [_h(r.sym(m)) for m in ("m_one", "m_two", "m_three")]
    assert msgs["ranges"][0] == [_h(r.sym("m_one")), _h(r.sym("m_two"))]  # (to the terminator)
    streams = reads["$00FD"]
    assert streams["starts"] == [_h(r.sym(s)) for s in ("s_one", "s_two", "s_three")]
    assert streams["guessed"] == streams["starts"]  # (no length: up to the next start)
    # the routine that reads the streams writes a SID voice: they are its data
    for s in ("s_one", "s_two", "s_three"):
        (sk,) = [k for k in r.of("sink") if k.data["start"] == _h(r.sym(s))]
        assert sk.data["kind"] == "sid_data" and sk.data["evidence"] == ["sid_driver"]
        assert sk.authority == "inferred" and r.obj(r.sym(s)).data["kind"] == "sid_data"


def test_xrefs_lists_a_read_through_a_pointer_table(capsys: object) -> None:
    from rc64.cli import main

    r = run("pointer_tables")
    assert main(["xrefs", "-w", str(r.ws.root), _h(r.sym("m_two") + 1)]) == 0
    out = capsys.readouterr().out  # type: ignore[attr-defined]
    assert "lda izy" in out and _h(r.sym("m_two")) in out


def test_vic_layouts_hold_together_and_read_modify_write_stores_are_solved() -> None:
    r = run("vic_setup_order")
    assert r.gate == "PASS"
    lays = {(v.data["screen"], v.data["charset"]) for v in r.of("vic_layout_fact")}
    # the start layout and the program's own; never the bank of one with `$D018` of the other
    assert lays == {("$0400", "$1000"), ("$C000", "$F000")}
    assert not r.unknowns("register_value")
    kinds = {o.data["start"]: o.data.get("kind") for o in r.of("object")}
    assert kinds[_h(r.sym("shape"))] == "sprites"
    assert kinds[_h(r.sym("glyphs"))] == "charset"
    assert not any(
        ro.data["role"] == "screen" and ro.data["start"] < "$0400" for ro in r.of("role")
    )


def test_the_data_pass_counts_pointer_reads_and_vic_reads() -> None:
    """A5's cut candidates and access sites see reads through table-loaded pointers and the
    VIC's own reads."""
    from rc64.ai import data_cut, data_groups
    from rc64.facts import Facts

    r = run("pointer_tables")
    facts = Facts.load(r.ws)
    by = {o.start: o for o in data_groups.objects(facts)}
    for m in ("m_one", "m_two", "m_three", "s_one"):
        a = r.sym(m)
        assert data_groups.access_sites(facts, a, a + 1), m
        assert by[a].users and not data_cut.unreferenced(facts, by[a]), m
    v = run("vic_setup_order")
    facts = Facts.load(v.ws)
    by = {o.start: o for o in data_groups.objects(facts)}
    glyphs = by[v.sym("glyphs")]
    assert not data_cut.unreferenced(facts, glyphs)


def test_an_unbounded_table_stops_before_code_another_table_enters() -> None:
    r = run("table_stop_entered")
    assert r.gate == "PASS"
    assert r.sym("h1") == 0x08A2
    machines = {s.data["table"]: s.data for s in r.of("state_machine")}
    assert machines[_h(r.sym("tab_b"))]["bound"]["count"] == 2  # (not into `chase`)
    assert machines[_h(r.sym("tab_a"))]["bound"]["count"] == 3
    chase = r.sym("chase")
    assert r.obj(chase).data["class"] == "code"
    assert r.obj(r.sym("tab_b")).data["end"] == _h(r.sym("tab_b") + 4)

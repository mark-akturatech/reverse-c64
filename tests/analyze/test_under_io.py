"""Chip registers stay chip registers when the image holds bytes under `$D000-$DFFF`:
port known in, known out, mixed and not known."""

from __future__ import annotations

import json
import re

from programs import Ran, run
from rc64 import lint, show_packet
from rc64.analyze.data.io_view import operand_text, register_name, view_of
from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.store.records import Record


def _ok() -> Ran:
    r = run("under_io")
    assert r.gate == "PASS" and r.res.converged
    return r


def _line(r: Ran, sym: str) -> str:
    at = hx(r.sym(sym))
    lines = r.main_asm(orig=True).splitlines()  # (the orig tree: the address column)
    (ln,) = [x for x in lines if re.search(rf"\{at}: [0-9A-F]{{2}}", x)]
    return ln.split("//")[0].strip()


def test_what_a_port_value_says_of_the_io_area() -> None:
    assert view_of({7}, "write") == view_of({5, 6, 7}, "read") == "yes"
    assert view_of({4}, "write") == view_of({3}, "read") == "no"  # RAM; the character ROM
    assert view_of({4, 7}, "write") == "mixed" == view_of(range(8), "read")


def test_register_names() -> None:
    assert register_name(0xD020) == (0xD020, "EXTCOL", 0)
    assert register_name(0xD900) == (0xD800, "COLRAM", 0x100)
    assert register_name(0xD3FF, [["$D400", "$D403"]]) == (0xD400, "FRELO1", -1)
    assert register_name(0xD02F) is None and register_name(0xC000, [["$C000", "$C100"]]) is None
    assert [operand_text("A", n) for n in (0, 3, -1)] == ["A", "A+3", "A-1"]


def test_the_stores_that_name_the_port_decide_where_the_state_cannot() -> None:
    r = _ok()
    xs = {x.data["site"]: x.data for x in r.of("xref")}
    # after a store of an unknown byte to an unknown address the state knows no port
    hbord = xs[hx(r.sym("hbord"))]
    assert (hbord["port"], hbord["named_port"], hbord["io"]) == ("?", [7], "yes")
    assert xs[hx(r.sym("mixed"))]["named_port"] == [4, 7]  # one caller each
    assert xs[hx(r.sym("in"))]["io"] == "yes" and "named_port" not in xs[hx(r.sym("in"))]


def test_io_in_names_the_registers() -> None:
    r = _ok()
    assert _line(r, "in") == "sta EXTCOL"
    assert _line(r, "bars") == "lda RASTER"
    assert _line(r, "hbord") == "inc EXTCOL"
    assert _line(r, "past") == "sta FRELO1-1,x"
    assert _line(r, "col_lo") and "lda #<(COLRAM+40)" in r.main_asm()
    io = (r.ws.root / "src" / "io.asm").read_text()
    assert ".label RASTER = $D012" in io and ".label EXTCOL = $D020" in io


def test_io_out_names_the_bytes_beneath() -> None:
    r = _ok()
    x = r.get(f"xref:{hx(r.sym('out'))}")
    assert x is not None and x.data["io"] == "no" and x.data["named_port"] == [4]
    assert r.obj(0xD020).data["start"] == "$D020"
    name = next(n.data["name"] for n in r.of("label_under_io") if n.data["addr"] == "$D020")
    assert _line(r, "out") == f"lda {name},x" and name != "EXTCOL"
    assert f"{name}:" in r.main_asm()  # both names stand: the bytes' and the register's


def test_mixed_and_unknown_sites_are_registers_as_guesses() -> None:
    r = _ok()
    for sym, reg, io in (("mixed", "BGCOL0", "mixed"), ("unk", "BGCOL1", "yes")):
        assert _line(r, sym) == f"sta {reg}"
        at = hx(r.sym(sym))
        x = r.get(f"xref:{at}")
        assert x is not None and x.data["io"] == io
        (role,) = [p for p in r.of("role") if p.data["site"] == at]
        assert role.data["role"] == "vic_register" and role.authority == "inferred"
        assert (role.data.get("also") == "ram_under_io") == (io == "mixed")


def test_no_object_crosses_the_edges_or_comes_from_a_register() -> None:
    r = _ok()
    for o in r.of("object"):
        s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"])
        assert not any(s < x < e for x in (0xD000, 0xE000)), o.id
    starts = {o.data["start"] for o in r.of("object")}
    assert not starts & {"$D012", "$D021", "$D022", "$D400", "$D828"}


def test_the_packet_says_who_shares_a_chip_register_not_the_bytes_beneath() -> None:
    r = _ok()
    facts = Facts.load(r.ws)
    pk = show_packet.Packet(r.ws, facts)
    start = next(x.id for x in facts.of("routine") if x.data["entry"] == hx(r.sym("start")))
    irq = next(x.id for x in facts.of("routine") if x.data["entry"] == hx(r.sym("handler")))
    said = "\n".join(show_packet.chip_neighbours(pk, start))
    assert re.search(rf"\$D020 EXTCOL: {re.escape(irq)} \S+ \(irq\)", said), said
    assert start not in said and "$D012" not in said  # (no other routine reads the raster)
    text = "\n".join(show_packet.data_neighbours(pk, irq))
    assert not re.search(r"^;     [a-z]:\$D", text, re.M), text  # not the bytes beneath


def test_an_unknown_index_shares_the_register_it_names_not_the_page() -> None:
    def xref(site: str, index: str | None, ranges: list[list[str]]) -> Record:
        return Record(f"xref:{site}", "xref", "derived", {
            "site": site, "mode": "aby", "base": "$DC00", "kind": "read", "bounded": True,
            "ranges": ranges, "io": "yes", "index": index,
            "index_value": "?" if index else None})  # fmt: skip

    class _Facts:
        def of(self, _type: str) -> list[Record]:
            return [xref("$1000", "y", [["$DC00", "$DD00"]]),
                    xref("$2000", None, [["$DC00", "$DC01"]]),
                    xref("$2003", None, [["$DC02", "$DC03"]])]  # fmt: skip

    class _Pk:
        facts = _Facts()
        owner = {0x1000: {"r:$1000"}, 0x2000: {"r:$2000"}, 0x2003: {"r:$2000"}}  # noqa: RUF012
        context: dict[str, Record] = {}  # noqa: RUF012

    for rid, other in (("r:$1000", "r:$2000"), ("r:$2000", "r:$1000")):
        head, *rows = show_packet.chip_neighbours(_Pk(), rid)  # type: ignore[arg-type]
        assert rows == [f";     $DC00 CIAPRA: {other} reads"], head


def test_code_nothing_reaches_names_its_registers_and_the_lint_sees_it() -> None:
    r = run("cold_io")
    assert r.gate == "PASS"
    assert "is seen to run this code" in r.main_asm()
    assert _line(r, "cold") == "sty RASTER" and "sta SCROLY" in r.main_asm()
    facts = Facts.load(r.ws)
    raw = json.loads((r.ws.root / "build" / "linemap.json").read_text())
    lines = raw if isinstance(raw, list) else raw["lines"]
    assert not lint.workspace(r.ws, facts)
    src = r.ws.root / "src" / "program.asm"
    kept = src.read_text()
    src.write_text(kept.replace("sty RASTER", "sty dat_padding_d000+18"))
    try:
        assert "io_not_named" in {f.code for f in lint.Lint(r.ws.root, facts, lines).run()}
    finally:
        src.write_text(kept)

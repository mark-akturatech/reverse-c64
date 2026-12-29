"""The `table_formulas` pass and the render of its records (expressive-source): the formula a
person wrote each table with, given back exactly from the bytes, rendered as `.fill`/`.lohifill`
with the `.function`s in `src/const.asm`, every line checked against the image first."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64 import pipeline
from rc64.analyze.finish import generators as g
from rc64.analyze.finish.table_formulas import TableFormulas
from rc64.facts import Facts
from rc64.render.fills import FormulaError
from rc64.render.source import Renderer
from rc64.store.records import Record

pytestmark = needs_kickass


def formulas(r: Ran) -> dict[str, dict[str, Any]]:
    return {x.data["start"]: x.data for x in r.of("table_formula")}


def at(r: Ran, name: str) -> dict[str, Any]:
    return formulas(r)[f"${r.sym(name):04X}"]


def test_every_family_on_its_own_source() -> None:
    r = run("table_formulas")
    row = at(r, "row_lo")
    assert (row["family"], row["form"], row["count"]) == ("stride", "lo", 25)
    assert row["params"] == {"base": 0x400, "step": 40}
    assert row["pair"]["start"] == f"${r.sym('row_hi'):04X}"
    colour = at(r, "colour_rows")
    assert (colour["form"], colour["expr"], colour["count"]) == ("lohi", "$D800 + 40*i", 16)
    assert at(r, "freq_lo")["expr"] == "<noteFreqPal(i)"
    assert at(r, "freq_hi")["expr"] == ">noteFreqPal(i)"
    assert at(r, "freq_lo")["functions"][0]["name"] == "noteFreqPal"
    # a table from the rounded clock: its lone high column takes the low column's table, not
    # the first of the tunings its coarse bytes also fit
    assert at(r, "tune_lo")["expr"] == "<noteFreqPal985(i)"
    assert at(r, "tune_hi")["expr"] == ">noteFreqPal985(i)"
    assert at(r, "sq_lo")["expr"] == "<floor(i*i/4)"
    assert at(r, "sq_hi")["expr"] == ">floor(i*i/4)"
    assert at(r, "masks")["expr"] == "1 << i"
    assert at(r, "masks2")["expr"] == "$c0 >> (2*i)"
    # a stride with nothing that says addresses keeps a number, never a label
    xpos = at(r, "xpos")
    assert xpos["expr"] == "$10 + 8*i" and xpos["named_base"] is None
    # neighbours with no pairing fact: each column on its own
    assert at(r, "left")["form"] == "bytes" and at(r, "left")["pair"] is None
    assert at(r, "right")["form"] == "bytes"
    assert at(r, "sine")["expr"] == "round(128 + 100*sin(toRadians(i*360/256)))"
    assert at(r, "cosine")["expr"] == "round(128 + 100*cos(toRadians(i*360/256)))"
    # a word table read as pointers: `.fillword`, its base marked as an address
    words = at(r, "bitmap_rows")
    assert (words["form"], words["expr"], words["count"]) == ("words", "$E000 + 320*i", 8)
    assert words["named_base"] == "$E000"
    assert all(x.authority in ("derived", "inferred") for x in r.of("table_formula"))


@pytest.mark.parametrize(
    ("name", "form", "expr"),
    [
        ("sampler_freq", "lohi", "round(268 * pow(2, i / 12))"),
        ("sampler_sine", "bytes", "round(128 + 100*sin(toRadians(i*360/256)))"),
        ("sampler_row_table", "lo", "$0400 + 40*i"),
        ("sampler_squares", "bytes", "<floor(i*i/4)"),
        ("sampler_bit_masks", "bytes", "1 << i"),
    ],
)
def test_sampler_programs_give_their_source_formula(name: str, form: str, expr: str) -> None:
    r = run(name)
    got = [(x.data["form"], x.data["expr"]) for x in r.of("table_formula")]
    assert got == [(form, expr)]
    assert r.of("table_near") == []


def test_deterministic() -> None:
    r = run("table_formulas")
    p = TableFormulas()
    one = [(x.id, x.data) for x in p.run(r.res.view, None)]  # type: ignore[arg-type]
    two = [(x.id, x.data) for x in p.run(r.res.view, None)]  # type: ignore[arg-type]
    assert one == two and len(one) == len(r.of("table_formula"))


def test_rendered_lines() -> None:
    src = run("table_formulas").main_asm()
    lines = [ln.split("//")[0].strip() for ln in src.splitlines()]
    for want in (
        ".fill 25, <($0400 + 40*i)",
        ".fill 25, >($0400 + 40*i)",
        ".lohifill 16, $D800 + 40*i",
        ".fill 96, <noteFreqPal(i)",
        ".fill 96, >noteFreqPal(i)",
        ".fill 256, >floor(i*i/4)",
        ".fill 8, 1 << i",
        ".fill 8, $10 + 8*i",
        ".fill 16, $30",
        ".fill 64, round(128 + 100*sin(toRadians(i*360/256)))",
        ".fillword 8, $E000 + 320*i",
    ):
        assert want in lines, want
    assert src.count(".function noteFreqPal(i)") == 1
    assert src.count(".function noteFreqPal985(i)") == 1
    assert "// 96 note frequencies from C-0, PAL, A4 = 440 Hz, low bytes" in src
    assert "// one-bit masks, bit 0 first" in src


def _altered(r: Ran, start: int, **data: Any) -> Facts:
    f = Facts.load(r.ws)
    recs = [
        dataclasses.replace(x, data={**x.data, **data})
        if x.type == "table_formula" and x.data["start"] == f"${start:04X}"
        else x
        for x in f.records
    ]
    return Facts(recs, f.meta, f.image, f.semantics)


def test_a_wrong_formula_stops_the_render() -> None:
    r = run("table_formulas")
    xpos = r.sym("xpos")
    bad = _altered(r, xpos, params={"base": 0x10, "step": 9})
    with pytest.raises(FormulaError, match=r"entry 1 .* holds \$18, '\$10 \+ 9\*i' gives \$19"):
        Renderer(bad).render("t")
    # through the build: the error comes before any file is written
    main = r.ws.main_asm.read_text()
    facts = r.ws.root / ".rc64" / "facts.json"
    saved = facts.read_text()
    try:
        import json

        doc = json.loads(saved)
        for group in doc.values():
            items = (
                group
                if isinstance(group, list)
                else group.values()
                if isinstance(group, dict)
                else []
            )
            for x in items:
                if isinstance(x, dict) and x.get("id") == f"table_formula:${xpos:04X}":
                    x["data"]["params"]["step"] = 9
        facts.write_text(json.dumps(doc))
        with pytest.raises(FormulaError):
            pipeline.build(r.ws)
        assert r.ws.main_asm.read_text() == main
    finally:
        facts.write_text(saved)


def test_a_function_name_taken_by_a_label_stops_the_render() -> None:
    r = run("table_formulas")
    f = Facts.load(r.ws)
    a = f"${r.sym('xpos'):04X}"
    recs = [
        dataclasses.replace(x, data={**x.data, "name": "noteFreqPal"})
        if x.type == "label" and x.data["addr"] == a
        else x
        for x in f.records
    ]
    with pytest.raises(FormulaError, match="function noteFreqPal has the name of a label"):
        Renderer(Facts(recs, f.meta, f.image, f.semantics)).render("t")
    consts = Facts(f.records, f.meta, f.image, {**f.semantics, "_constants": {"noteFreqPal": 1}})
    with pytest.raises(FormulaError, match="noteFreqPal"):
        Renderer(consts).render("t")


def test_a_near_table_keeps_its_bytes_under_a_comment() -> None:
    r = run("table_formulas")
    f = Facts.load(r.ws)
    lo = r.sym("freq_lo")
    recs = [
        x for x in f.records if not (x.type == "table_formula" and x.data["start"] == f"${lo:04X}")
    ]
    near = Record(
        f"table_near:${lo:04X}",
        "table_near",
        "derived",
        {
            "object": f"d:${lo:04X}",
            "start": f"${lo:04X}",
            "end": f"${lo + 96:04X}",
            "family": "notes",
            "params": {},
            "count": 96,
            "expr": "<noteFreqPal(i)",
            "comment": "96 note frequencies from C-0, PAL, A4 = 440 Hz, low bytes",
            "missed": [40],
        },
    )
    out = Renderer(Facts([*recs, near], f.meta, f.image, f.semantics)).render("t")
    text = "\n".join(ln for lines in out.files.values() for ln in lines)
    assert "// 96 note frequencies from C-0, PAL, A4 = 440 Hz, low bytes, except entry 40" in text
    assert ".fill 96, <noteFreqPal(i)" not in text


def test_a_word_table_of_labels_keeps_its_labels() -> None:
    r = run("table_formulas")
    f = Facts.load(r.ws)
    labels = [
        Record(
            f"label:${0xE000 + 320 * k:04X}",
            "label",
            "derived",
            {"addr": f"${0xE000 + 320 * k:04X}", "name": f"row_{k}", "internal": True},
        )
        for k in range(8)
    ]
    out = Renderer(Facts([*f.records, *labels], f.meta, f.image, f.semantics)).render("t")
    text = "\n".join(ln for lines in out.files.values() for ln in lines)
    assert ".word row_0, row_1, row_2, row_3" in text
    assert ".fillword" not in text


def _with_labels(r: Ran, at: list[int]) -> str:
    f = Facts.load(r.ws)
    labels = [
        Record(
            f"label:${a:04X}",
            "label",
            "derived",
            {"addr": f"${a:04X}", "name": f"x_{a:04x}", "internal": True},
        )
        for a in at
    ]
    out = Renderer(Facts([*f.records, *labels], f.meta, f.image, f.semantics)).render("t")
    return "\n".join(ln.split("//")[0].strip() for lines in out.files.values() for ln in lines)


def test_an_inner_label_cuts_the_fill_and_shifts_the_index() -> None:
    r = run("table_formulas")
    x, sine = r.sym("xpos"), r.sym("sine")
    text = _with_labels(r, [x + 4, sine + 16])
    lines = [ln for ln in text.splitlines() if ln]
    i = lines.index(".fill 4, $10 + 8*i")
    assert lines[i + 1 : i + 3] == [f"x_{x + 4:04x}:", ".fill 4, $30 + 8*i"]
    assert ".fill 48, round(128 + 100*sin(toRadians((i + 16)*360/256)))" in lines


def test_labels_on_every_entry_keep_the_bytes() -> None:
    r = run("table_formulas")
    x = r.sym("xpos")
    text = _with_labels(r, [x + k for k in range(1, 8)])
    assert ".fill 1," not in text and "$10 + 8*i" not in text
    assert ".byte $10" in text


def test_half_an_address_is_never_a_named_base() -> None:
    """The low column alone of an address table: its first byte ($28) is no address, so the
    record names none, though a fact says the table holds addresses."""
    p = TableFormulas()
    o = Record("d:$2000", "object", "derived", {"start": "$2000", "end": "$2008"})
    lone = g.fit(g.Series([0x28 + 8 * k for k in range(8)], 1, True))
    words = g.fit(g.Series([0x2800 + 40 * k for k in range(8)], 2, True))
    assert lone is not None and words is not None
    assert p._record(lone, o, None, "bytes", 8, ["acc:x"]).data["named_base"] is None
    assert p._record(words, o, None, "words", 8, ["acc:x"]).data["named_base"] == "$2800"


def test_halves_must_carry_to_be_one_word_table() -> None:
    halves = TableFormulas._halves
    rows = [0xD800 + 40 * k for k in range(16)]
    got = halves([w & 0xFF for w in rows] + [w >> 8 for w in rows], False)
    assert got is not None and got[0] == "lohi" and got[1].expr == "$D800 + 40*i"
    # two counts ($50, $51 ... then $00, $01 ...) are not `$0050 + 257*i`
    assert halves([0x50 + k for k in range(80)] + list(range(80)), False) is None
    # a stride then zeros is not `2048*i`
    assert halves([8 * k for k in range(11)] + [0] * 11, False) is None


def _bare(tables: dict[int, list[int]]) -> dict[str, str]:
    """The pass over objects at the given addresses with no other fact: start -> expression."""
    from rc64.load.image import Image

    data = bytearray(0x10000)
    objs = []
    for s, vals in tables.items():
        data[s : s + len(vals)] = bytes(vals)
        span = {"start": f"${s:04X}", "end": f"${s + len(vals):04X}"}
        objs.append(Record(f"d:${s:04X}", "object", "derived", {"class": "data", **span}))

    class Img(Image):
        def __init__(self) -> None:
            pass

        def read(self, a: int) -> int:
            return data[a]

    class View:
        def of(self, t: str) -> list[Record]:
            return objs if t == "object" else []

        def artifact(self, _name: str) -> Image:
            return Img()

    got = TableFormulas().run(View(), None)  # type: ignore[arg-type]
    return {x.data["start"]: x.data["expr"] for x in got if x.type == "table_formula"}


def test_a_lone_high_note_column_needs_a_low_one() -> None:
    fns = {f.name: list(info["values"]) for f, info in g.note_functions()}
    ntsc = fns["noteFreqNtsc"]
    low, high = [x & 0xFF for x in ntsc], [x >> 8 for x in ntsc]
    assert _bare({0x2000: high}) == {}
    assert _bare({0x1000: low, 0x2000: high})["$2000"] == ">noteFreqNtsc(i)"
    # a typo in the low column leaves it bytes, but still says which table it is
    low[4] = 0x47
    assert _bare({0x1000: low, 0x2000: high}) == {"$2000": ">noteFreqNtsc(i)"}

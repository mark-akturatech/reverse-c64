"""Bytes that were taken for something else: a picture that reads as instructions, a base in front
of a table the program only writes, and a bit mask kept in a pointer's cell."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from conftest import needs_kickass
from programs import run
from rc64.facts import Facts
from rc64.render import bases, immediates, page_tables
from rc64.semantics import tables
from rc64.store.records import Record


class Image:
    def __init__(self, at: int, data: bytes) -> None:
        self.at, self.data = at, data

    def loaded(self, a: int) -> bool:
        return self.at <= a < self.at + len(self.data)

    def read(self, a: int) -> int:
        return self.data[a - self.at] if self.loaded(a) else 0


def _facts(recs: list[Record], sem: dict[str, Any], image: Image) -> Facts:
    img: Any = image
    return Facts(recs, {}, img, sem)


def _object(oid: str, e: int, cls: str, **more: Any) -> Record:
    return Record(oid, "object", "inferred",
                  {"start": oid[2:], "end": f"${e:04X}", "class": cls, **more})  # fmt: skip


def _label(a: int, name: str) -> Record:
    return Record(f"label:${a:04X}", "label", "derived", {"addr": f"${a:04X}", "name": name,
                  "tier": "ai", "for": f"d:${a:04X}", "internal": True,
                  "tool_name": None})  # fmt: skip


def _xref(site: int, mn: str, mode: str, base: int, kind: str, **more: Any) -> Record:
    return Record(f"xref:${site:04X}", "xref", "derived", {"site": f"${site:04X}", "mn": mn,
                  "mode": mode, "base": f"${base:04X}", "kind": kind, **more})  # fmt: skip


SHAPE = {"label": "data__edge_shape", "purpose": "An edge.", "asset": {"kind": "bitmap"}}


def test_a_picture_that_reads_as_instructions_is_data_with_its_places() -> None:
    sem = {"c:$1000": SHAPE, "v:$1003": {"label": "data__edge_width", "purpose": "Its width."}}
    isle = _object("c:$1000", 0x1004, "code", inferred_code=True)
    img = Image(0x1000, b"\x3f\x3e\x3f\x01")
    f = tables.joined(_facts([isle], sem, img))
    got = [(o.id, o.data["class"], o.data["end"]) for o in f.of("object")]
    assert got == [("d:$1000", "data", "$1003"), ("d:$1003", "data", "$1004")]
    assert f.labels() == {0x1000: "data__edge_shape", 0x1003: "data__edge_width"}
    assert f.semantics["d:$1003"]["purpose"] == "Its width."
    # code a run or the program reaches is code, whatever is said of it; so is code called that
    sure = _object("c:$1000", 0x1004, "code", inferred_code=False)
    assert tables.joined(_facts([sure], sem, img)).of("object")[0].id == "c:$1000"
    called = {**sem, "c:$1000": {**SHAPE, "asset": {"kind": "code"}}}
    assert tables.joined(_facts([isle], called, img)).of("object")[0].id == "c:$1000"


def test_a_base_in_front_of_memory_the_program_fills_is_written_from_its_name() -> None:
    reach = {"bounded": True, "ranges": [["$C0A1", "$C0A7"]]}
    recs = [_label(0xC0A0, "cnt__delay"), _label(0xC0A1, "data__y_pos_list"),
            _xref(0x1000, "sta", "abx", 0xC09F, "write", **reach),
            _xref(0x1003, "inc", "abx", 0xC09F, "modify", **reach),
            _xref(0x1006, "sta", "abx", 0xC09F, "write", bounded=False)]  # fmt: skip
    got = bases.before(_facts(recs, {}, Image(0x1000, bytes(9))))
    assert got == {a: (0xC0A1, "data__y_pos_list", -2) for a in (0x1000, 0x1003)}


def _kept(uses: list[str], back: bool) -> set[int]:
    code = bytes.fromhex("b90020856aa56a60")  # lda $2000,y / sta $6a / lda $6a / rts
    pointer = Record("pointer:$0069", "pointer", "derived",
                     {"lo": "$0069", "hi": "$006A", "uses": uses})  # fmt: skip
    block = Record("block:$1000", "block", "derived",
                   {"start": "$1000", "ins": ["$1000", "$1003", "$1005", "$1007"]})  # fmt: skip
    recs = [pointer, block, Record("r:$1000", "routine", "derived", {"blocks": ["$1000"]}),
            _xref(0x1000, "lda", "aby", 0x2000, "read"),
            *([_xref(0x1005, "lda", "zp", 0x6A, "read")] if back else [])]  # fmt: skip
    f: Any = SimpleNamespace(image=Image(0x1000, code), of=_facts(recs, {}, Image(0, b"")).of)
    return page_tables._as_numbers(f)


def test_a_mask_kept_in_a_pointers_cell_is_no_page() -> None:
    assert _kept(["$3000"], back=True) == {0x2000}
    assert _kept(["$3000"], back=False) == set()  # (a routine it calls may point with it)
    assert _kept(["$1005"], back=True) == set()


@needs_kickass
def test_two_small_numbers_in_a_pointers_cells_are_no_address() -> None:
    r = run("pointer_reuse")
    linked = {x.data["target"] for x in r.of("imm_link")}
    assert linked == {f"${r.sym('area'):04X}"}


def test_a_comment_that_says_number_outweighs_the_guess_of_an_address() -> None:
    link = {"target": "$1234", "half": "lo"}
    r: Any = SimpleNamespace(
        packet=False,
        f=SimpleNamespace(of=lambda _t: []),
        imm_links={0x1000: link, 0x1004: {**link, "half": "hi"}, 0x1100: link},
        ins={0x1200: {"mode": "imm"}, 0x1300: {"mode": "abs"}},
        prose=SimpleNamespace(
            inline={
                0x1000: "52 and 18 are lines here, not an address",
                0x1200: "line 52, not an address",
                0x1300: "a count, not an address",
            }
        ),
    )
    assert set(immediates.links(r)) == {0x1100}
    assert r.prose.inline[0x1000] == "52 and 18 are lines here"
    assert r.prose.inline[0x1200] == "line 52"  # (no guess stands there any more)
    assert r.prose.inline[0x1300] == "a count, not an address"

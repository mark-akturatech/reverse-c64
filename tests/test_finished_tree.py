"""What a finished program's readable tree holds: objects
written as what an answer settled them to be, bytes settled as code as instructions, no
`unprocessed/` file, no bytes left unexplained, no names proposed, and the lint rules behind
each."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from rc64.ai import program_triage
from rc64.analyze.util import hx
from rc64.facts import Facts
from rc64.render import chips, forms, output, prose, splits, tree
from rc64.store.records import Record
from rc64.style import tool_names


def _rec(rid: str, rtype: str, **d: Any) -> Record:
    return Record(rid, rtype, "derived", d)


def _obj(s: int, e: int, cls: str = "data", kind: str | None = None) -> Record:
    k = {"data": "d", "code": "c"}.get(cls, "u")
    return _rec(f"{k}:{hx(s)}", "object", start=hx(s), end=hx(e), kind=kind, **{"class": cls})


def _facts(sem: dict[str, Any], *recs: Record, data: dict[int, int] | None = None) -> Facts:
    img: Any = SimpleNamespace(read=lambda a: (data or {}).get(a, 0), loaded=lambda a: True)
    return Facts([_rec("r:$0800", "routine", entry="$0800", blocks=[]), *recs], {}, img,
                 {"r:$0800": {"label": "start_game"}, **sem})  # fmt: skip


def _settled(kind: str) -> dict[str, Any]:
    return {"asset": {"by": "ai-data", "kind": kind}}


@pytest.mark.parametrize(
    ("static", "size", "fmt", "answer", "want"),
    [
        ("screen_text", 9, "text", None, "text"),
        ("screen_text", 9, "text", "text", "text"),
        ("screen_text", 9, "text", "table", "inline"),
        ("text", 60, "text", "colours", "inline"),
        ("text", 60, "text", "screen", "binary"),
        ("charset", 80, "hex", "charset", "binary"),
        ("charset", 80, "hex", "table", "inline"),
        ("screen_data", 80, "hex", "colours", "binary"),
        ("sprites", 64, "sprite", "sprites", "sprites"),
        ("sprites", 64, "sprite", "unused", "inline"),
        ("table", 80, "hex", "charset", "inline"),
    ],
)
def test_the_settled_kind_decides_the_form(
    static: str, size: int, fmt: str, answer: str | None, want: str
) -> None:
    o = _obj(0x1000, 0x1000 + size, kind=static)
    lay = splits.Layout(o.id, ({"bytes": size, "format": fmt},), "split.x", "derived")
    sem = {o.id: _settled(answer)} if answer else {}
    assert forms.form(o, {o.id: lay}, sem) == want
    assert forms.fits(sem, o.id, want)


CODE = {0x1000: 0xA9, 0x1001: 0x00, 0x1002: 0x8D, 0x1003: 0x0B, 0x1004: 0xD4, 0x1005: 0x60}


def _renderer(f: Facts, internal: tuple[int, ...] = ()) -> Any:
    return SimpleNamespace(f=f, img=f.image, ins=f.ins(), internal=set(internal), imm_links={},
                           text=lambda i: i.mnemonic)  # fmt: skip


def test_bytes_settled_as_code_are_written_as_instructions() -> None:
    o = _obj(0x1000, 0x1006, "unknown")
    f = _facts({o.id: _settled("code")}, o, data=CODE)
    got = forms.decoded(_renderer(f), o)
    assert got is not None and [i.mnemonic for i in got] == ["lda", "sta", "rts"]
    assert chips.operands(f)[0x1002] == (0xD40B, "VCREG2", 0)  # (the register by its name)
    assert forms.decoded(_renderer(f, (0x1004,)), o) is None  # a label inside an operand
    assert forms.decoded(_renderer(_facts({}, o, data=CODE)), o) is None  # nobody says it is code
    cut = _obj(0x1000, 0x1004, "unknown")  # the store does not end in it
    assert forms.decoded(_renderer(_facts({cut.id: _settled("code")}, cut, data=CODE)), cut) is None


def test_what_the_walk_read_is_code_without_an_answer() -> None:
    o = _obj(0x1005, 0x1006, "unknown")
    i = _rec("ins:$1005", "ins", addr="$1005", len=1, mn="rts", mode="imp", op=None)
    got = forms.decoded(_renderer(_facts({}, o, i, data=CODE)), o)
    assert got is not None and got[0].mnemonic == "rts"


def test_the_halves_of_an_address_are_linked() -> None:
    code = {0x1000: 0xA9, 0x1001: 0x34, 0x1002: 0x8D, 0x1003: 0x00, 0x1004: 0x20,
            0x1005: 0xA9, 0x1006: 0x12, 0x1007: 0x8D, 0x1008: 0x01, 0x1009: 0x20}  # fmt: skip
    o = _obj(0x1000, 0x100A, "unknown")
    f = _facts({o.id: _settled("code")}, o, data=code)
    r = _renderer(f, (0x1234,))
    forms.link_pairs(r, forms.decoded(r, o) or [])
    assert r.imm_links == {0x1000: {"half": "lo", "target": "$1234"},
                           0x1005: {"half": "hi", "target": "$1234"}}  # fmt: skip


def test_a_spare_byte_is_said_and_the_rest_needs_an_answer() -> None:
    lone, table, after = _obj(0x2000, 0x2001, "unknown"), _obj(0x2100, 0x2105), _obj(
        0x2105, 0x2106, "unknown")  # fmt: skip
    mixed = _obj(0x2200, 0x2203, "unknown")
    x = _rec("xref:$0800", "xref", site="$0800", mn="lda", mode="abx", base="$2100", index=None,
             kind="read", ranges=[["$2100", "$2200"]])  # fmt: skip
    recs = (lone, table, after, mixed, x)
    f = _facts({}, *recs, data={0x2000: 0x60, 0x2201: 7})
    assert forms.spare(f, lone) == "a spare rts: no instruction refers to it"
    assert forms.spare(f, after) is None  # the table before it may be longer
    assert [k for k, _why in forms.unexplained(f)] == [after.id, mixed.id]
    named = _facts({after.id: {"header": "The table's end mark."}, mixed.id: _settled("unused")},
                   *recs)  # fmt: skip
    assert forms.unexplained(named) == []
    half = _facts({}, *recs, _rec("r:$0900", "routine", entry="$0900", blocks=[]))
    assert forms.spare(half, lone) is None and forms.unexplained(half) == []  # (not finished)


def test_a_finished_program_has_no_unprocessed_file() -> None:
    def item(s: int, e: int, cls: str, file: str) -> tree.Item:
        return tree.Item(s, e, f"x:{s}", cls, file, file)

    big, ram = item(10, 200, "unknown", tree.UNKNOWN), item(300, 900, "ram", tree.RAM)
    tree._place_leftovers([item(0, 10, "code", "src/game.asm"), big, ram], True)
    assert big.file == "src/game.asm"
    assert (ram.file, ram.container, ram.form) == (
        "src/data/unused_memory.bin",
        tree.RESOURCES,
        "binary",
    )


def test_an_address_in_a_name_is_a_tools_name() -> None:
    labels = [_rec(f"label:{hx(a)}", "label", addr=hx(a), name=n, tier="human", internal=True)
              for a, n in ((0x5AEF, "x"), (0x1888, "y"))]  # fmt: skip
    f = _facts({"d:$5AEF": {"label": "data__map_5aef_list"}, "r:$1888": {"label": "draw_1888"},
                "v:$0010": {"label": "data__year_1888"}, "v:$0011": {"label": "data__face_list"}},
               *labels)  # fmt: skip
    assert tool_names.addressed(f) == {"data__map_5aef_list": "d:$5AEF", "draw_1888": "r:$1888"}


def test_the_names_proposed_are_the_orig_trees() -> None:
    sem = {"r:$1000": {"header": "Draws x.", "review": [
        {"kind": "CANDIDATES", "text": "paint_x (refused)", "where": "name"}]}}  # fmt: skip
    p = prose.read(sem)
    out = output.Output()
    prose.address_line(out, "a.asm", 0x1000, p)
    out.finish()
    assert "CANDIDATES" not in "\n".join(out.files["a.asm"])
    assert "// - CANDIDATES: paint_x (refused)" in out.orig["a.asm"]


def test_the_first_line_says_what_the_program_is() -> None:
    def line(**d: Any) -> str:
        return output.program_line(
            _facts({"_program": {"overview": {"identification": d}}}), "a.prg"
        )

    assert line() == "a.prg: a Commodore 64 program"
    assert line(kind="loader") == "a.prg: a Commodore 64 loader"
    assert line(title="X", status="identified", kind="game", author="A", publisher="P",
                year=1983) == "X: a Commodore 64 game by A, published by P, 1983"  # fmt: skip
    assert "the name is a guess" in line(title="X", status="guess", kind="game")


def _packet(settle: str, note: str) -> str:
    return (
        f"# rc64 rewrite packet\n\n## settle: 2 subject(s)\n{settle}\n## source\n"
        f"$08C5         .byte $00          // {note}\n"
    )


def test_a_reason_the_answer_has_met_moves_no_rewrite() -> None:
    old = _packet("### d:$1000 dat_1000: -\n- tool_name: dat_1000", "purpose not known")
    more = "### d:$1000 dat_1000: -\n- tool_name: dat_1000\n### u:$2000 u_2000: -\n- tool_name: x"
    new = _packet(more, "a spare byte: no instruction refers to it")
    edit = {"subject": "u:$2000", "field": "label", "value": "data__x", "cites": ["$08C5"]}
    assert program_triage.decide("rewrite-a", old, new, {"edits": [edit]}).decision == "carry"
    assert program_triage.decide("rewrite-a", old, new, {"edits": []}).decision == "reask"

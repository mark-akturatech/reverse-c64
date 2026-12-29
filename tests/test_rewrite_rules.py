"""Rules the final rewrite needed of the naming, the render and the source checker:
prefixes of stepped values and 16-bit pairs, code names for bytes read as code,
code other code runs into, settled bytes in their module, and labels inside a routine."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from conftest import needs_kickass
from programs import run
from rc64.analyze.util import hx
from rc64.facts import Facts
from rc64.render import tree
from rc64.render.comments import entered
from rc64.semantics import naming
from rc64.store.records import Record
from rc64.style import report, source

NONE: Any = SimpleNamespace(loaded=lambda a: False)


def _profile(cell: str, shapes: tuple[str, ...], partner: str | None = None) -> Record:
    d: dict[str, Any] = {"cell": cell, "shapes": {s: {} for s in shapes},
         "partner": {"cell": partner} if partner else None}  # fmt: skip
    return Record(f"cell_profile:{cell}", "cell_profile", "derived", d)


def _refused(name: str, addr: int, *recs: Record) -> str | None:
    return naming.prefix_refusal(name, addr, Facts(list(recs), {}, NONE, {}))


def test_a_stepped_value_may_be_data_and_a_pointer_may_not() -> None:
    assert _refused("data__pick_up_x_pos", 0x1000, _profile("$1000", ("counter",))) is None
    why = _refused("data__thing", 0x1000, _profile("$1000", ("pointer",)))
    assert why is not None and "ptr__" in why
    # a high byte that is only 0 or 1 looks like a flag; the pair is a number
    lo, hi = _profile("$1000", ("counter",), "$1001"), _profile("$1001", ("flag",), "$1000")
    assert _refused("data__x_pos_hi", 0x1001, lo, hi) is None
    assert _refused("data__x_pos_hi", 0x1001, _profile("$1001", ("flag",))) is not None


@needs_kickass
def test_bytes_read_as_code_take_a_codes_name_and_code_run_into_is_reached() -> None:
    r = run("digest_game")
    f = Facts.load(r.ws)
    k = f"d:{hx(r.sym('colours'))}"
    assert report.name_kind(f, k) == "variable"
    assert report.name_kind(f, k, {k: {"asset": {"kind": "code"}}}) == "code"
    draw, h0 = r.sym("draw"), r.sym("h0")
    assert entered(f, draw, h0) and not entered(f, r.sym("colours"), draw)


def _item(start: int, end: int, home: str, cls: str) -> Any:
    o = SimpleNamespace(data={"class": cls})
    return SimpleNamespace(id=f"d:{hx(start)}", start=start, end=end, form="inline", obj=o,
                           cls=cls, file=home, container=home)  # fmt: skip


def test_settled_bytes_go_to_the_module_on_both_sides(monkeypatch: Any) -> None:
    monkeypatch.setattr(tree, "accessor_modules", lambda f: {})
    monkeypatch.setattr(tree, "_own", lambda f, i: False)

    def homes(after: str) -> list[str]:
        items = [_item(0x1000, 0x1010, "src/play.asm", "code"),
                 _item(0x1010, 0x1012, "src/common.asm", "unknown"),
                 _item(0x1012, 0x1020, "src/common.asm", "data"),
                 _item(0x1020, 0x1030, after, "code")]  # fmt: skip
        tree._place_settled(Facts([], {}, NONE, {}), items, "common")
        return [i.container for i in items]

    assert homes("src/play.asm") == ["src/play.asm"] * 4
    assert homes("src/sound.asm")[1:3] == ["src/common.asm"] * 2


SRC = """//------
// 0800
// Does a thing.
//------
start:
    ldx #$03
check_next_piece:
    dex
    bne check_next_piece
    rts
called:
    rts
    jsr called
"""


def test_a_flat_label_only_branched_to_is_no_routine(tmp_path: Path) -> None:
    p = tmp_path / "a.asm"
    p.write_text(SRC)
    found = source.check_files([p], None)
    text = repr(found.__dict__)
    assert "called" in text and "check_next_piece" not in text

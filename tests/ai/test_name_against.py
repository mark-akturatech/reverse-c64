"""A name that contradicts the purpose kept beside it: found by opposing words,
reported by lint, filed as a review item and asked as one question."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from test_architect import _a, _ws, good

from conftest import needs_kickass
from rc64 import lint
from rc64.ai import architect, review, routine_packet, triage, var_groups, var_packet
from rc64.analyze.util import hx
from rc64.cli import main
from rc64.facts import Facts
from rc64.semantics import name_against, setter
from rc64.style import opposites

ANSWER = {"cells": [{"cell": "$0030", "label": "x", "purpose": "It.", "cites": []}]}


@pytest.mark.parametrize(("name", "purpose", "said"), [
    ("data__token_y_pos", "Pixel x position of the current token, from its column.", "x"),
    ("ptr__text_lo", "High byte of the text pointer.", "high"),
    ("move_left", "Moves the player right by one step.", "right"),
    ("scroll_up", "Scrolls the playfield down one line.", "down"),
    ("disable_irq", "Enables the raster interrupt.", "enables"),
    ("data__first_row", "Last line of the box.", "last"),
    ("idx__map_row", "Column of the map the tile is in.", "column"),
    ("hide_sprites", "Shows all eight sprites.", "shows"),
])  # fmt: skip
def test_opposites_are_found(name: str, purpose: str, said: str) -> None:
    got = opposites.check(name, purpose)
    assert got is not None and got.said == said


@pytest.mark.parametrize(("name", "purpose"), [
    ("data__sprite_x_pos_lo", "Low bytes of each sprite's X position, indexed by Y."),
    ("data__sprite_x_list", "Table of positions indexed by Y."),
    ("ptr__path_hi", "High byte of the pointer, stepped when the low byte wraps."),
    ("data__low_marks", "The high score table's marks."),
    ("cnt__steps_down", "Looks up how many steps are left."),
    ("cnt__right_lives", "How many lives are left."),
    ("next_tile_column", "Advances the tile drawer to the next tile in the row."),
    ("param__screen_col", "Screen column of the cell, added to the row's address."),
    ("flag__is_music_on", "1 while the music plays, 0 while it is off."),
    ("move_left", "Moves the player."),
    ("move_left_or_right", "Moves the player right."),
])  # fmt: skip
def test_words_with_another_sense_are_no_opposites(name: str, purpose: str) -> None:
    assert opposites.check(name, purpose) is None


def test_an_item_is_filed_kept_and_resolved() -> None:
    rec: dict[str, Any] = {"label": "pos_y", "purpose": "The x position.", "ai": {"key": "k1"}}
    sem: dict[str, Any] = {
        "v:$0030": rec,
        "_program": {"label": "pos_y", "purpose": "The x position."},
    }
    name_against.file(sem)
    name_against.file(sem)  # (every write files; the same thing once)
    (it,) = rec["review"]
    assert it["kind"] == "UNCERTAIN" and "review" not in sem["_program"]
    asked = name_against.packet_lines(sem, ["v:$0030"])
    assert 'pos_y says y, its purpose says x: "The x position"' in asked[1]
    rec["ai"] = {"key": "k2"}  # an answer that had the item in its packet keeps both
    name_against.file(sem)
    assert "review" not in rec and rec["review_resolved"][0]["resolution"] == name_against.ASKED
    assert name_against.packet_lines(sem, ["v:$0030"]) == asked  # (its key stands)
    assert name_against.standing(sem) == []
    other: dict[str, Any] = {"v:$0030": {"label": "pos_y", "purpose": "The x position."}}
    name_against.file(other)
    other["v:$0030"]["purpose"] = "The y position."
    name_against.file(other)
    assert other["v:$0030"]["review_resolved"][0]["resolution"] == name_against.AGREE


@needs_kickass
def test_the_architects_rename_moves_the_packet_of_the_routine_to_one_question(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    r, ws = _ws(tmp_path)
    h0 = f"r:{_a(r, 'h0')}"
    setter.apply_many(ws, [("label", h0, "move_left", None),
                           ("purpose", h0, "Moves the prompt left.", None)])  # fmt: skip

    def text() -> str:
        f = Facts.load(ws)
        return routine_packet.key_text(f, h0, routine_packet.build(ws, f, h0))

    assert name_against.SECTION not in text()
    a = good(r, ws)
    a["renames"][0]["label"] = "move_right"
    architect.write(ws, a, "sha256:" + "b" * 64, Facts.load(ws))
    rec = ws.semantics()[h0]
    assert [it["reason"] for it in rec["review"]] == ["renamed after the purpose was written"]
    old = "\n".join(ln for ln in text().splitlines() if "says right" not in ln
                    and not ln.startswith(name_against.SECTION))  # fmt: skip
    t = triage.decide(old, text(), {"label": "move_left", "purpose": "Moves the prompt left."})
    assert t.decision == "question" and "move_right says right" in t.diff()
    # the review pass derives the routine's other items from the store and keeps this one
    review.run(ws, tmp_path / "none.jsonl", [h0])
    assert ws.semantics()[h0]["review"] == rec["review"]
    assert "move_right says right" in (ws.root / "docs" / "REVIEW.md").read_text()
    # and lint names the line that defines it
    w = str(ws.root)
    assert main(["analyze", w]) == 0 and main(["build", w]) == 0
    capsys.readouterr()
    main(["lint", w])
    out = capsys.readouterr().out
    assert "name_contradicts" in out and "its purpose says left" in out
    setter.apply_many(ws, [("purpose", h0, "Moves the prompt right.", None)])
    assert "review" not in ws.semantics()[h0]
    assert "name_contradicts" not in {x.code for x in lint.workspace(ws)}


@needs_kickass
def test_a_cells_group_is_asked_too(tmp_path: Path) -> None:
    _r, ws = _ws(tmp_path)
    facts = Facts.load(ws)
    g = var_groups.groups(facts)[0]
    v = f"v:{hx(g.cells[0])}"
    setter.apply_many(ws, [("label", v, "flag__prompt_y", None),
                           ("purpose", v, "Horizontal position of the prompt.", None)])  # fmt: skip
    new = var_packet.build(ws, Facts.load(ws), g.gid)
    old = var_packet.build(ws, facts, g.gid)
    assert var_packet.key(old) != var_packet.key(new)
    t = triage.decide(routine_packet.keyed(old), routine_packet.keyed(new), ANSWER)
    assert t.decision == "question" and "flag__prompt_y says y" in t.diff()

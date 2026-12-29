"""The words the written source and pages use, the working papers' pages once the docs are
finished, and the readers' names."""

from __future__ import annotations

from typing import Any

import pytest

from rc64.ai import pages, words
from rc64.semantics import rewritten
from rc64.style import wording


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("The value the packet shows is a colour.", True),
        ("As rc64 computed it.", True),
        ("See the cell profile for its range.", True),
        ("Sends the packet to the drive, one byte at a time.", False),
        ("What Y then selects is not shown in the packet.", True),
        ("X: as listed by the computed ABI.", True),
        ("The reader of the noise output is not in this routine.", True),
        ("[?] inferred code: not reached from a proven entry", True),
        ("Rendered by the mechanical pass, auto names.", True),
        ("The jump, written as bytes.", True),
        ("The score is not shown on the title screen.", False),
        ("The caller is in the main loop.", False),
        ("Draws the first drawing of the plane.", False),
    ],
)
def test_words_of_the_tool(text: str, found: bool) -> None:
    assert bool(wording.tool_words(text)) is found


def test_one_spelling_leaves_strings_names_and_code_alone() -> None:
    assert wording.spelled("Colours the COLOUR of multicolour1.") == (
        "Colors the COLOR of multicolor1."
    )
    assert wording.spelled('The text "COLOUR" and `colour_x` stay.') == (
        'The text "COLOUR" and `colour_x` stay.'
    )
    assert wording.spelled("data__colour_list") == "data__colour_list"  # (a name)
    line = '    .text "COLOUR // x"   // the colour'
    assert wording.source_line(line) == '    .text "COLOUR // x"   // the color'
    page = "A colour [colour](colour.md).\n```\ncolour\n```\nA colour."
    assert wording.page(page) == "A color [color](colour.md).\n```\ncolour\n```\nA color."
    assert wording.second_spellings("data__colour_list of colour") == ["colour"]


def test_a_working_paper_says_it_is_one_once_the_docs_are_finished() -> None:
    md = "# Overview\n\nDraft, version 2 of today.\n\nText.\n"
    assert pages.early(md, {}) == md
    done: dict[str, Any] = {"_program": {"rewrite": {"contexts": {"docs": {}}}}}
    got = pages.early(md, done)
    assert "Draft, version" not in got and pages.EARLIER in got
    assert pages.early("# X\n", done).endswith(pages.EARLIER + "\n")


def test_the_overlay_goes_back_and_a_hand_edit_stands() -> None:
    rec = {
        "label": "new",
        "purpose": "P.",
        "ai": {"pass": "a", "rewrite": {"key": "k", "at": "t", "before": {"label": "old"}}},
    }
    sem = {"r:$0800": rec, "v:$02": {"label": "made", "ai": {"rewrite": {
        "key": "k", "at": "t", "before": {"label": None}}}}}  # fmt: skip
    assert rewritten.base(sem) == {
        "r:$0800": {"label": "old", "purpose": "P.", "ai": {"pass": "a"}}
    }
    rewritten.stands(rec, "label")
    assert rewritten.base(sem)["r:$0800"]["label"] == "new"
    plain = {"r:$0800": {"label": "x"}}
    assert rewritten.base(plain) is plain


def test_a_live_answer_is_held_to_the_words_and_a_replay_is_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a = {
        "label": "set_colour",
        "header": {"notes": ["As the packet says."]},
        "why": "the packet shows it",
        "purpose": "Sets the colour.",
        "cites": ["cell_profile:$02"],
    }
    monkeypatch.setenv("RC64_AI_MODE", "live")
    assert [(f.code, f.path) for f in words.live(a)] == [
        ("wording", "label"),
        ("wording", "header.notes[0]"),
    ]
    monkeypatch.setenv("RC64_AI_MODE", "replay")
    assert words.live(a) == []

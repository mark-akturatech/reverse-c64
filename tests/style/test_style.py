"""House-style checks: names, comment kinds, terminology, headers against the
computed ABI, the source scanner and `rc64 style`, on the data in tests/data/style/."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest

from rc64.cli import main
from rc64.style import comments, headers, names, source, terms

DATA = Path(__file__).resolve().parents[1] / "data" / "style"


def _rules(found: list[tuple[str, str]]) -> list[str]:
    return [r for r, _ in found]


@pytest.mark.parametrize(
    ("name", "kind", "rules"),
    [
        ("cnt__frames", "variable", []),
        ("ptr__txt__game_list", "variable", []),  # a list of pointers to text: composed
        ("ptr__irq_fn", "variable", []),
        ("param__render_square_ctl", "variable", []),
        ("player_score", "variable", ["missing_prefix"]),
        ("data__irq_fn", "variable", ["suffix_needs_prefix"]),
        ("cnt__idx__row", "variable", ["double_prefix"]),
        ("prt__sound_list", "variable", ["unknown_prefix"]),
        ("dataPlayer", "variable", ["bad_casing", "missing_prefix"]),
        ("draw_board", "code", []),
        ("cnt__loop", "code", ["code_prefix"]),
        ("smc__count", "code", ["smc_prefix"]),
        ("smc__count", "operand", []),
        ("count", "operand", ["smc_prefix"]),
        ("NUM_SCREEN_ROWS", "constant", []),
        ("videoBank", "constant", ["bad_casing"]),
    ],
)
def test_names(name: str, kind: str, rules: list[str]) -> None:
    assert _rules(names.findings(name, kind)) == rules


def test_header_template() -> None:
    good = ["6422", "Converts a board coordinate.", "Requires:", "- A: column", "  (0 to 8)"]
    assert comments.header(good, with_address=True) == []
    assert _rules(comments.header(good[1:], with_address=True)) == ["header_address"]
    assert _rules(comments.header(["Sets:", "- A"], with_address=False)) == ["no_purpose"]
    out = comments.header(["Draws.", "Sets:", "- A", "Requires:", "- X"], with_address=False)
    assert _rules(out) == ["section_order"]
    assert _rules(comments.header(["Draws.", "Sets: A"], with_address=False)) == ["section_item"]


def test_abi_belongs_under_its_heading() -> None:
    notes = ["Draws the board.", "Notes:", "- A, X and Y are changed; no register holds a result."]
    assert _rules(comments.header(notes, with_address=False)) == ["abi_in_notes"]
    assert _rules(comments.header(["Draws; X is preserved."], with_address=False)) == [
        "abi_in_notes"]  # fmt: skip
    fine = ["Draws the board.", "Preserves:", "- X is purposely untouched", "Mutates:", "- A"]
    assert comments.header(fine, with_address=False) == []
    assert comments.header(["Moves a flag that is changed by the IRQ."], False) == []


def test_old_headers_take_the_house_order() -> None:
    old = "Reads a byte.\nSets:\n- A: the byte\nPreserves:\n- X\nNotes:\n- Timed by CIA 2."
    new = comments.normalise_header(old)
    assert new.splitlines() == [
        "Reads a byte.", "Preserves:", "- X", "Mutates:", "- A: the byte", "Notes:",
        "- Timed by CIA 2.",
    ]  # fmt: skip
    assert comments.header(new.splitlines(), with_address=False) == []
    assert comments.normalise_header(new) == new


def test_inline_rules_keep_meaning_and_refuse_restatement() -> None:
    assert _rules(comments.inline("back to the caller", "rts", set())) == ["trivial_instruction"]
    assert comments.inline("Abort move", "pla", set()) == []  # the step's meaning on a PLA
    assert _rules(comments.inline("Set sprite color", "sta", set())) == ["mechanical_verb"]
    assert comments.inline("Set player color state to light", "sta", set()) == []
    assert _rules(comments.inline("table at $6000", None, set())) == ["raw_address"]
    # offsets and memory-configuration windows are not addresses of program things
    assert comments.inline("Screen memory ends at +$03E8", "cpy", set()) == []
    assert comments.inline("+$0000-$07FF char memory", "lda", set()) == []
    # a tool annotation is held to raw addresses only
    assert comments.inline("opcode patched by init", "rts", set(), tool=True) == []
    assert comments.marker("??? not used") == "hypothesis"
    assert comments.marker("fall through") == "fall_through"


def test_terminology() -> None:
    t = terms.load(DATA / "TERMINOLOGY.md")
    assert [x.name for x in t.terms] == ["Icon", "Light", "Dark", "Square"]
    assert t.banned == {"piece": "Icon", "figure": "Icon"}
    assert _rules(t.label("data__piece_count")) == ["banned_synonym"]
    assert _rules(t.prose("each piece moves")) == ["banned_synonym"]
    assert t.label("data__icon_square_list") == []
    assert _rules(t.label("data__wizzard_pos")) == ["unknown_word"]


def test_headers_against_the_abi() -> None:
    routine = {"inputs": ["a", "x"], "no_return": False, "inline_args": False}
    summary = {"regs": {"A": "sets $00", "X": "sets $0C", "Y": "preserves"}}
    text = "Clears a row.\nRequires:\n- X: row\nPreserves:\n- X\nMutates:\n- Y"
    uses = headers.first_uses([{"mn": "pha", "mode": "imp"}, {"mn": "lda", "mode": "abx"}])
    got = headers.check(text, routine, summary, uses)
    # A is only pushed first (not an input); X is claimed preserved but set; Y is preserved
    assert sorted(_rules(got)) == ["mutates_contradicted", "preserves_contradicted"]
    # archon-c64's `Sets:`, in its old place, is the same section
    old = "Clears a row.\nRequires:\n- X: row\nSets:\n- Y\nPreserves:\n- X"
    assert sorted(_rules(headers.check(old, routine, summary, uses))) == [
        "mutates_contradicted", "preserves_contradicted"]  # fmt: skip
    no_return = {"inputs": [], "no_return": True}
    assert _rules(headers.check("Starts the game.", no_return, None)) == ["exit_unstated"]
    assert headers.check("Starts the game; never returns.", no_return, None) == []


def test_source_scan() -> None:
    t = terms.load(DATA / "TERMINOLOGY.md")
    rep = source.check_files([DATA / "sample.asm"], t)
    by = Counter(f.rule for f in rep.findings)
    assert by == {
        "bad_casing": 1,  # maxSquares
        "no_header": 1,  # draw_icons (prt__piece_list continues the table above it)
        "fall_through_unmarked": 1,  # move_icons runs into draw_icons
        "raw_address": 1,  # copy to $0400
        "mechanical_verb": 1,  # copy it ... (no why)
        "double_jump": 1,  # bne !loop++
        "trivial_instruction": 1,  # sei // disable interrupts
        "section_order": 1,  # check_piece: Sets before Requires
        "no_purpose": 1,  # check_piece: an address and sections only
        "unknown_word": 1,  # maxSquares is one word to the vocabulary
        "banned_synonym": 2,  # check_piece, prt__piece_list
        "unknown_prefix": 1,  # prt__
        "inline_too_long": 1,  # the column of this icon ... (an inline comment never wraps)
    }, rep.findings
    assert rep.counts["routine_header"] == 2 and rep.counts["data_header"] == 1


def test_style_source_command(capsys: pytest.CaptureFixture[str]) -> None:
    args = ["style", "source", str(DATA / "sample.asm"), "--terms", str(DATA / "TERMINOLOGY.md")]
    assert main([*args, "--rule", "double_jump"]) == 0
    out = capsys.readouterr().out
    assert "findings 1: double_jump 1" in out and "sample.asm:32" in out


def test_a_question_keeps_the_words_it_was_asked_in() -> None:
    from rc64.style.report import _without_questions  # noqa: PLC0415

    row = {"question": "Does lbl_83c0 reach it?", "answer": "No."}
    prog = {"answers": {"questions": {"question:1": row}, "key": "k"}, "overview": {"a": 1}}
    got = _without_questions(prog)
    assert got["answers"]["questions"] == {"question:1": {"answer": "No."}}
    assert row["question"] and got["overview"] == {"a": 1}
    assert _without_questions({"answers": None}) == {"answers": None}

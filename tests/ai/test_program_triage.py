"""The triage of moved program-level answers: the overview's own evidence
(strings it cites, pictures), cited and context lines, dead cites repaired, identification kept.
Synthetic packets and answers only: no model, no workspace."""

from __future__ import annotations

from typing import Any

from rc64.ai import program_triage as pt
from rc64.ai import triage
from rc64.ai.overview import Finding

HEAD = "# rc64 whole-program packet (overview/1)\n\n"
VIDEO = "## video [inferred] (cite digest:video or the ids in brackets)\n"
STR = "## strings: 2 readable, {n} other (cite the text_value ids)\n"
PIC = "## pictures: 1 distinct screens\n"


def packet(layout: str, junk: bool = False, title: str = "PAPER", sha: str = "aa11",
           ran: str = "sub_1000") -> str:  # fmt: skip
    return (HEAD + VIDEO + f"  {layout}  [vic_layout:$0000:vm1]\n\n"
            + STR.format(n=1 if junk else 0)
            + f'  "{title} PLANES" petscii_upper  [text_value:d:$1000]\n'
            + '  "SCORE" petscii_upper  [text_value:d:$1100]\n'
            + ('  "ZZ^WU" petscii_upper (other)  [text_value:d:$F078]\n' if junk else "")
            + "\n" + PIC
            + f"  run_picture:fire:50 text .rc64/p.png sha256 {sha}"
            + f"  ran since the last: {ran}\n")  # fmt: skip


def answer(cites: list[str], status: str = "guess") -> dict[str, Any]:
    return {
        "identification": {"status": status, "title": "Paper Planes",
                           "evidence": [{"claim": "the title", "cites": ["text_value:d:$1000"]}]},
        "sketch": {"open_questions": [{"question": "what sets $D011?", "cites": cites}]},
    }  # fmt: skip


def test_layouts_and_junk_strings_are_not_the_programs_evidence() -> None:
    a = answer(["digest:video"])
    t = pt.decide("overview", packet("screen $C400", junk=True, ran="sub_1000"),
                  packet("screen $0400", ran="copy_1000"), a)  # fmt: skip
    assert t.decision == triage.QUESTION  # (the video digest it cites changed)
    t = pt.decide("overview", packet("screen $C400", junk=True), packet("screen $C400"),
                  answer(["text_value:d:$1100"]))  # fmt: skip
    assert t.decision == triage.CARRY  # (a string that is no text went; the screens are the same)


def test_a_cited_string_or_another_screen_reasks() -> None:
    a = answer(["text_value:d:$1100"])
    assert pt.decide("overview", packet("x"), packet("x", title="STONE"), a).decision == "reask"
    assert pt.decide("overview", packet("x"), packet("x", sha="bb22"), a).decision == "reask"


def test_a_dead_cite_is_dropped_with_what_it_asked() -> None:
    dead = "unknown.vic_layout:register_value:$0903:$D011"

    def check(ans: Any) -> list[Finding]:
        bad = [c for q in ans["sketch"]["open_questions"] for c in q["cites"] if c == dead]
        return [Finding("unknown_cite", "sketch.open_questions[0]", f"'{c}' is not a fact id")
                for c in bad]  # fmt: skip

    fixed, notes, found = pt.repair(answer([dead]), check)
    assert not found and fixed["sketch"]["open_questions"] == []
    assert any("dropped" in n for n in notes)
    kept, notes, found = pt.repair(answer([dead, "digest:video"]), check)
    assert not found and kept["sketch"]["open_questions"][0]["cites"] == ["digest:video"]


def test_identification_is_sticky_while_the_evidence_holds() -> None:
    prev, new = answer([]), answer([], status="unidentified")
    got, why = pt.sticky(prev, new, packet("a"), packet("b"))
    assert got["identification"]["status"] == "guess" and why
    got, why = pt.sticky(prev, new, packet("a"), packet("a", title="STONE"))
    assert got["identification"]["status"] == "unidentified" and why is None


def test_a_yes_on_open_questions_only_settles_them() -> None:
    a = answer(["digest:video"])
    got = pt.settle(a, ["open_questions[0]"])
    assert got is not None and got[0]["sketch"]["open_questions"] == [] and got[1]
    assert pt.settle(a, ["identification"]) is None
    assert pt.settle(a, ["open_questions[3]"]) is None


def test_a_gone_re_ask_note_is_context() -> None:
    b = triage.Basis.of({})
    got = triage.classify("asked again", ["- its listing was cut at 120 instructions"], [], b)
    assert got[0].cls == "context"
    assert triage.classify("asked again", [], ["- a caller's finding"], b)[0].cls == "own"


def test_pokes_evidence_renamed_only_asks_the_question() -> None:
    def pk(name: str, purpose: str) -> str:
        return ("# rc64 pokes packet\n\n## candidate cells from the code\n"
                f'writers: r:$0A56 {name} "{purpose}"\n'
                f"  > 13A2  8D C4 11  sta {name and 'screen_data_11c4'}\n")  # fmt: skip

    old = pk("draw_map", "Draws the map.")
    new = old.replace("Draws the map.", "Draws the playfield.").replace(
        "screen_data_11c4", "dat_variable_11c4"
    )
    assert pt.decide("pokes", old, new, {}).decision == "question"
    moved = new.replace("13A2  8D C4 11", "13A3  8D C5 11")
    assert pt.decide("pokes", old, moved, {}).decision == "reask"


def test_a_listed_operand_under_another_name_is_no_new_evidence() -> None:
    def pokes(line: str) -> str:
        return f"# rc64 pokes packet\n\n## candidate cells from the code\n  > {line}\n"

    old = pokes("12BE  B9 8C 09  lda u_098c,y")
    named = pokes("12BE  B9 8C 09  lda flag__steer-1,y")
    assert pt.decide("pokes", old, named, {}).decision == "carry"
    other = pokes("12BE  B9 8D 09  lda flag__steer,y")
    assert pt.decide("pokes", old, other, {}).decision == "reask"

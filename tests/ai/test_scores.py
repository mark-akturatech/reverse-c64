"""Scores reviewers and players gave: what is refused, and the line the README prints."""

from __future__ import annotations

from typing import Any

import pytest

from rc64.ai import scores

OV = {"identification": {"status": "identified"}}


def row(**kw: Any) -> dict[str, Any]:
    return {"by": "Zzap!64", "kind": "magazine", "score": "70%", "when": "June 1987", "votes": None,
            "url": "https://example.org/a", "accessed": "2027-01-01",
            "version": "the review names the C64 cartridge", **kw}  # fmt: skip


def players(**kw: Any) -> dict[str, Any]:
    return row(**{"by": "C64-Wiki", "kind": "players", "score": "7.68/10", "when": None,
                  "votes": 19, **kw})  # fmt: skip


def test_good_scores_and_none_at_all_pass() -> None:
    assert scores.check([row(), players()], OV, "confirmed") == []
    assert scores.check([], {"identification": {"status": "guess"}}, "not_found") == []


@pytest.mark.parametrize(
    ("bad", "code"),
    [
        (row(score="about 70"), "score"), (row(score="11/10"), "score"),
        (row(score="120%"), "score"), (row(score="5/0"), "score"), (row(when=None), "score"),
        (players(votes=None), "score"), (row(url="ftp://x/a"), "bad_url"),
        (row(url="https://x.org/A_(game)"), "bad_url"), (row(accessed="2027-13-01"), "schema"),
        (row(by="[x](y)"), "bad_text"),
    ],
)  # fmt: skip
def test_refusals(bad: dict[str, Any], code: str) -> None:
    assert [f.code for f in scores.check([bad], OV, "confirmed")] == [code]


def test_no_score_for_a_guess_or_another_program() -> None:
    guess = {"identification": {"status": "guess"}}
    assert [f.code for f in scores.check([row()], guess, "confirmed")] == ["not_identified"]
    assert [f.code for f in scores.check([row()], OV, "ambiguous")] == ["latched"]


def test_the_readme_lists_the_most_important_score_first() -> None:
    def lines(*rows: dict[str, Any]) -> list[str]:
        return scores.lines({"scores": {"rows": list(rows)}})

    link = "(https://example.org/a)"
    other = row(by="Your Commodore", score="8/10", when="May 1987")
    few = players(by="A Site", votes=1)
    assert lines(few, other, players(), row()) == [
        "What reviewers and players thought of it:", "",
        f"- [Zzap!64]{link} gave it 70% (June 1987).",
        f"- Players at [C64-Wiki]{link} give it 7.68/10 (19 votes, read in January 2027).",
        f"- [Your Commodore]{link} gave it 8/10 (May 1987).",
        f"- Players at [A Site]{link} give it 7.68/10 (1 vote, read in January 2027).", "",
    ]  # fmt: skip
    assert lines(other) == [f"[Your Commodore]{link} gave it 8/10 (May 1987).", ""]
    assert lines() == [] and scores.lines({}) == []

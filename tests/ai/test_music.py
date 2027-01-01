"""Who wrote the music: what is refused, and what the README says."""

from __future__ import annotations

from typing import Any

import pytest

from rc64.ai import music

OV = {"identification": {"status": "identified"}}
PAGE = {"url": "https://example.org/a", "accessed": "2027-01-01", "says": "the C64 file names her"}
TUNE = {"tune": "William Tell", "by": "Rossini", "where": "the title tune", **PAGE}


def rec(**kw: Any) -> dict[str, Any]:
    return {"composer": "Ann Coder", "source": PAGE, "borrowed": [TUNE], **kw}


NOBODY = rec(composer=None, source=None, borrowed=[])


def test_a_credit_passes_and_so_does_nobody() -> None:
    assert music.check(rec(), OV, "confirmed") == []
    assert music.check(NOBODY, {"identification": {"status": "guess"}}, "not_found") == []


@pytest.mark.parametrize(
    ("bad", "code"),
    [
        (rec(source=None), "music"), (rec(composer=None), "music"), (rec(composer=""), "schema"),
        (rec(composer="[a](b)"), "bad_text"), (rec(source={**PAGE, "url": "x"}), "bad_url"),
        (rec(borrowed=[{**TUNE, "accessed": "today"}]), "schema"),
    ],
)  # fmt: skip
def test_refusals(bad: dict[str, Any], code: str) -> None:
    assert [f.code for f in music.check(bad, OV, "confirmed")] == [code]
    assert [f.code for f in music.check(rec(), OV, "ambiguous")] == ["latched"]


def test_the_readme_names_them_and_says_nothing_when_nobody_is_named() -> None:
    assert music.row({"music": rec()}) == ("Music", "Ann Coder",
                                          "[published](https://example.org/a)")  # fmt: skip
    assert music.lines({"music": rec()}) == [
        "- Music by Ann Coder",
        "- The title tune: [William Tell](https://example.org/a) by Rossini",
    ]  # fmt: skip
    for p in ({}, {"music": NOBODY}):
        assert music.row(p) is None and music.lines(p) == []

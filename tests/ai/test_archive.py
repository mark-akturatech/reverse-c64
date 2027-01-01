"""The page of an archive that keeps the original: what is refused, and the README's line."""

from __future__ import annotations

from typing import Any

import pytest

from rc64.ai import archive

CRACKED = "https://archive.org/details/Demo_1983_Acme_cr_XYZ"
OV = {"identification": {"status": "identified"}}


def page(**kw: Any) -> dict[str, Any]:
    return {"by": "the Internet Archive", "url": "https://archive.org/details/d64_Demo_1983_Acme",
            "copy": "original", "accessed": "2027-01-01",
            "version": "Demo, 1983, Acme, for the C64", **kw}  # fmt: skip


def test_a_page_of_each_archive_passes() -> None:
    other = page(by="c64g.com", url="https://c64g.com/games/demo")
    cracked = page(copy="cracked", url=CRACKED)
    for rec in (page(), other, cracked):
        assert archive.check(rec, OV, "confirmed") == []


@pytest.mark.parametrize(
    ("bad", "code"),
    [
        (page(url="https://archive.org/download/d64_Demo/demo.zip"), "bad_url"),
        (page(by="c64g.com"), "bad_url"),
        (page(by="a site"), "schema"),
        (page(url=CRACKED), "changed_copy"),
        (page(accessed="today"), "schema"),
        (page(version="a | b"), "bad_text"),
    ],
)
def test_refusals(bad: dict[str, Any], code: str) -> None:
    assert [f.code for f in archive.check(bad, OV, "confirmed")] == [code]


def test_none_for_a_guess_or_another_program() -> None:
    guess = {"identification": {"status": "guess"}}
    assert [f.code for f in archive.check(page(), guess, "confirmed")] == ["not_identified"]
    assert [f.code for f in archive.check(page(), OV, "mismatch")] == ["latched"]


def test_the_readme_links_the_page_of_an_original() -> None:
    assert archive.lines({}) == []
    assert archive.lines({"archive": page(copy="cracked", url=CRACKED)}) == []
    assert archive.lines({"archive": page()})[0] == (
        "The original is kept at [the Internet Archive]"
        "(https://archive.org/details/d64_Demo_1983_Acme)."
    )

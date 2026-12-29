"""A carried answer that stands after a newer one (two checkouts' stores joined)."""

from __future__ import annotations

from typing import Any

from rc64.ai import answers
from rc64.semantics import rewritten


def _r(
    key: str, at: str, source: str = "live", frm: str | None = None, said: str = ""
) -> dict[str, Any]:
    return {"task": "doc-bugs", "subject": "program", "key": key, "recorded": at,
            "source": source, "outcome": "accepted", "answer": said or key,
            **({"carried": {"from": frm}} if frm else {})}  # fmt: skip


def test_a_carry_of_an_answer_since_replaced_is_overtaken() -> None:
    old, new = _r("a", "2026-01-01"), _r("b", "2026-01-05")
    carry = _r("c", "2026-01-03", "carried", "a")
    assert answers.overtaken([old, new, carry]) == {2}
    again = _r("d", "2026-01-06", "carried", "c")  # (a carry of the carry is no newer)
    assert answers.overtaken([old, new, carry, again]) == {2, 3}
    # one store repaired the answer as it carried it, the other carried the first form again
    fixed = _r("f", "2026-01-02", "carried", "a")
    assert answers.overtaken([old, fixed, carry]) == {2}
    # in the order they were made nothing is overtaken
    assert answers.overtaken([old, carry, new]) == set()
    assert answers.overtaken([old, new, _r("e", "2026-01-06", "carried", "b")]) == set()


def test_a_later_pass_reads_the_final_names_unless_it_was_asked_before() -> None:
    assert not rewritten.before_it(None, None)
    assert rewritten.before_it({"key": "x"}, None)
    assert not rewritten.before_it({"key": "x", rewritten.FINAL: True})

"""An ABI or summary that changed only through callees or branches is one question
with the exact effects; the routine's own change, or one its header denies, a re-ask."""

from __future__ import annotations

from typing import Any

from test_triage import ANSWER, _p

from rc64.ai import carry, triage

HEADER = "Adds the points to zp_30.\nPreserves:\n- X\n- zp_31\nMutates:\n- A: 1"
KEEPS = {**ANSWER, "header": HEADER}
OLD = {"cells": "$0030 sets $01", "exit": "X preserves", "stack": "stack min -2; returns"}


def _call(cells: str, exit: str = OLD["exit"], stack: str = OLD["stack"], flags: str = "",
          calls: str = "calls draw_thing", causes: tuple[str, ...] = (), clobbers: str = "A",
          code: str = "") -> str:  # fmt: skip
    """A routine packet whose ABI and summary say that a call does this."""
    effects = "  ".join(x for x in cells.split(", ") if x != "-")
    said = [f";     {effects}"] if effects else []
    text = _p(clobbers=f"{clobbers}\nexit values: {exit}\n{stack}\ncells at exit: {cells}")
    return (
        text.replace(";   called from", f";   {calls}\n;   called from", 1)
        .replace("what a call does)\n", f"what a call does){flags}\n", 1)
        .replace(";     X preserves", "\n".join([f";     {exit}", *said, *causes]), 1)
        .replace("  1008  60", f"{code}  1008  60", 1)
    )


def _decide(new: str, answer: Any = KEEPS, old: str | None = None) -> triage.Triage:
    return triage.decide(old or _call(OLD["cells"]), new, answer)


def test_effects_of_a_callee_are_one_question_that_lists_them() -> None:
    new = _call("$0030 clobbers, $0C9F sets {$00,$02}, $D002 clobbers, $D003 clobbers")
    t = _decide(new)
    assert t.decision == "question", t.diff()
    (c,) = t.changes  # (the ABI and the summary say the same: said once)
    assert c.old == ["$0030 zp_30: sets $01"]
    assert c.new == ["$0030 zp_30, $D002-$D003: clobbers", "$0C9F: sets {$00,$02}"]
    text = carry.question_text("routine", "r:$1000", {"prev": {"answer": KEEPS}, "diff": t.diff()})
    assert "its own instructions and accesses are the same" in text
    assert "+ $0C9F: sets {$00,$02}" in text


def test_a_change_the_header_denies_is_a_re_ask_that_says_so() -> None:
    lost = _decide(_call(OLD["cells"], exit="X clobbers", clobbers="A, X"))
    assert lost.decision == "reask" and "preserves X, now changed" in lost.reasons[0]
    cell = _decide(_call("$0030 sets $01, $0031 clobbers"))
    assert cell.decision == "reask" and "preserves $0031, now changed" in cell.reasons[0]
    named = {**ANSWER, "header": "Adds.\nPreserves:\n- cnt__somewhere"}  # (no address known)
    assert _decide(_call("$0030 sets $01, $0040 clobbers"), named).decision == "reask"
    assert _decide(_call(OLD["cells"], exit="X clobbers"), ANSWER).decision == "question"


def test_an_exit_the_header_denies() -> None:
    gone = _call("-", exit="-", stack="stack min -2; never returns", flags="  never returns")
    back = _call("$0030 clobbers")
    says = {**ANSWER, "header": "Adds the points and never returns."}
    assert _decide(back, says, gone).decision == "reask"
    assert _decide(back, ANSWER, gone).decision == "question"  # (its header never said so)
    assert _decide(gone, ANSWER, back).decision == "reask"  # (it stopped returning: unsaid)
    assert _decide(gone, says, back).decision == "question"


def test_the_routines_own_change_is_still_a_re_ask() -> None:
    more = "$0030 sets $01, $0C9F clobbers"
    assert _decide(_call(more)).decision == "question"
    assert _decide(_call(more, calls="calls -"), old=_call(OLD["cells"], calls="calls -")
                   ).decision == "reask"  # fmt: skip
    # a store of its own that reaches the new cell, or one through a pointer
    for ins in ("9D 80 0C  sta dat_0c80,x", "91 FB     sta (zp_fb),y"):
        code = f"  1007  {ins}\n"
        t = _decide(_call(more, code=code), old=_call(OLD["cells"], code=code))
        assert t.decision == "reask", t.diff()
    code = "  1007  91 FB     sta (zp_fb),y\n"
    own = (
        ";     writes through pointers:",
        ";       $1007 in sub_1000  sta.izy (zp_fb),y  may write anywhere: zp_fb unknown",
    )
    there = (own[0], ";       call sub_2000: may write anywhere")
    old = _call(OLD["cells"], code=code)
    assert _decide(_call(OLD["cells"], code=code, causes=own), old=old).decision == "reask"
    assert _decide(_call(OLD["cells"], code=code, causes=there), old=old).decision == "question"
    # with its instructions changed too, everything is asked again as before
    t = _decide(_call(more, code="  1007  E8        inx\n"))
    assert t.decision == "reask" and {c.section for c in t.changes} >= {"computed abi"}


def test_how_sure_a_head_line_is_changes_no_answer() -> None:
    old = ["; sub_8bce  r:$8BCE  [inferred]  kind subroutine", "; ranges $8BCE-$8C03"]
    new = ["; sub_8bce  r:$8BCE  [derived]  kind subroutine", "; ranges $8BCE-$8C03"]
    basis = triage.Basis.of({})
    assert triage._head(old, new, basis) == []
    assert [c.cls for c in triage._head(old, [new[0], "; ranges $8BCE-$8C10"], basis)] == ["own"]

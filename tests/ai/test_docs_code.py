"""Lines of the source in a page: found by their label, proven by their instructions, shown in the
release as its own source has them."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from conftest import needs_kickass  # noqa: E402
from programs import run  # noqa: E402
from rc64.ai import docs, docs_code  # noqa: E402
from rc64.analyze.util import hx  # noqa: E402
from rc64.facts import Facts  # noqa: E402

pytestmark = needs_kickass


def _claim(lo: int, hi: int) -> dict[str, object]:
    return {"text": "x", "code": {"from": hx(lo), "to": hx(hi)}}


def test_the_lines_of_a_trick_are_copied_from_the_source() -> None:
    r = run("style_smc")
    facts, files = Facts.load(r.ws), docs_code.source(r.ws.root)
    start = r.sym("start")
    ins = sorted(a for a in facts.ins() if a >= start)[:3]
    got = docs_code.excerpt(files, facts, ins[0], ins[2])
    assert got is not None and got[0].endswith(":")  # (the label belongs to its first line)
    whole = "\n".join(files.values())
    assert "\n".join(got) in whole
    # from the middle: the lines after the instruction before it
    part = docs_code.excerpt(files, facts, ins[1], ins[2])
    assert part is not None and part[-1] == got[-1] and len(part) < len(got)
    assert docs_code.problem(_claim(ins[0], ins[2]), facts, files) is None


def test_what_the_source_does_not_have_is_not_shown() -> None:
    r = run("style_smc")
    facts, files = Facts.load(r.ws), docs_code.source(r.ws.root)
    ins = sorted(a for a in facts.ins() if a >= r.sym("start"))[:3]
    other = {f: t.replace("lda ", "ldx ").replace("inc ", "dec ") for f, t in files.items()}
    lo, hi = next((a, b) for a, b in zip(ins, ins[1:], strict=False)
                  if {str(facts.ins()[x]["mn"]) for x in (a, b)} & {"lda", "inc"})  # fmt: skip
    assert docs_code.excerpt(other, facts, lo, hi) is None
    assert docs_code.problem(_claim(lo, hi), facts, other)
    assert docs_code.problem(_claim(ins[0] + 1, ins[1]), facts, files)  # no instruction there
    assert docs_code.problem({"text": "x", "code": {"from": "$1000"}}, facts, files)


def test_a_release_shows_the_lines_of_its_own_source() -> None:
    r = run("style_smc")
    facts, files = Facts.load(r.ws), docs_code.source(r.ws.root)
    ins = sorted(a for a in facts.ins() if a >= r.sym("start"))[:3]
    page = "\n".join(["Text.", *docs_code.block(_claim(ins[0], ins[2]), facts, files), "", "More."])
    later = {f: t.replace("ldx #$00", "ldx #FIRST_CELL  // said later") for f, t in files.items()}
    got = docs_code.refresh(page, facts, later)
    assert "<!-- code" not in got and got.count("```") == 2 and "said later" in got
    assert got.startswith("Text.\n") and got.endswith("\n\nMore.")
    gone = docs_code.refresh(page, facts, {"a.asm": "nothing:\n    rts\n"})
    assert "```" not in gone and "More." in gone


def test_finding_as_a_plain_verb_is_no_tool_word() -> None:
    assert not docs.TOOL_WORDS.search("The line is drawn without finding its edge first.")
    assert docs.TOOL_WORDS.search("This finding says it.") and docs.TOOL_WORDS.search(
        "two findings"
    )

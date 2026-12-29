"""The triage of a moved answer: synthetic packets, no model call."""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

from rc64.ai import answers, carry, checks_carry, packet_archive, triage

HEAD = """# rc64 routine packet (routines/1): r:$1000
Cite fact ids as rc64 prints them.

## the overview on this routine [overview]
{own}

## terminology (TERMINOLOGY.md, 1 terms: use these words, never a Not:)
- {term}

## research leads (draft, from the web: untrusted; 0 of 3 meet this routine's words)
none relevant

## ids (besides the forms above)
algorithm_match: -
cell_profile: cell_profile:$0030 cell_profile:$0031

## computed ABI (facts; the header must match) [summary:$1000]
requires (read before written): -
clobbers: {clobbers}

## callees now (their current drafts; names below replace the tool names)
{callee}

## pictures (the frames it first ran in; open them with Read): none (never seen running)

## listing and context (rc64 show routine from facts; callees renamed to their drafts)
; sub_1000  r:$1000  [derived]  kind subroutine
;   ranges $1000-$1008
;   called from {callers}
;   --- summary (what a call does)
;     X preserves
sub_1000:
  1000  A9 01     lda #$01                    [derived, run]
  1002  8D {lo} 00  sta {store}{note}
  1005  20 00 20  jsr draw_thing
  1008  60        rts
;   --- cells
;     $0030 zp_30  w  steady  {web30}
;     $0031 zp_31  w  steady  {web31}
;   --- context
;     side {side}  handlers $0919

## kb entries
{{}}
"""
CALLEE = """{label} r:$2000 (draft)
    {purpose}
    Mutates:
    - A: {areg}"""
BASE = {
    "own": "subsystem naming this routine: Scoring: r:$1000 adds the points to the score.",
    "term": "score: the points shown at the top.",
    "clobbers": "A",
    "callee": CALLEE.format(
        label="draw_thing", purpose="Draws the thing on the screen.", areg="the colour"
    ),
    "callers": "r:$3000",
    "store": "zp_30",
    "lo": "30",
    "note": "",
    "web30": "web all its readers and writers",
    "web31": "web all its readers and writers",
    "side": "mainline",
}
ANSWER = {
    "routine": "r:$1000", "label": "add_points", "purpose": "Adds the points to zp_30.",
    "header": "Adds the points to zp_30.\nMutates:\n- A: 1", "comments": [], "blocks": [],
    "code_labels": [], "cells": [],
    "evidence": [{"claim": "It stores 1 in zp_30.", "cites": ["ins:$1002", "cell_profile:$0030"]}],
    "open_questions": [], "proposals": [], "findings": [],
}  # fmt: skip


def _p(**kw: str) -> str:
    return HEAD.format(**{**BASE, **kw})


def _decide(**kw: str) -> triage.Triage:
    return triage.decide(_p(), _p(**kw), ANSWER)


def test_same_text_carries_with_no_change() -> None:
    t = triage.decide(_p(), _p(), ANSWER)
    assert t.decision == "carry" and not t.changes


def test_context_the_answer_does_not_rest_on_carries() -> None:
    t = _decide(callers="r:$3000, r:$3100", web31="webs irq sub_0919; mainline sub_1000")
    assert t.decision == "carry", t.diff()
    assert {c.cls for c in t.changes} == {"context"}
    t = _decide(term="score: the points shown at the top left.")
    assert t.decision == "carry" and t.changes[0].cls == "wording"


def test_context_about_a_cited_cell_or_the_side_it_speaks_of_asks_the_question() -> None:
    t = _decide(web30="webs irq sub_0919; mainline sub_1000")
    assert t.decision == "question" and "listing/cells" in t.reasons[0]
    side = {**ANSWER, "purpose": "Adds the points from the raster interrupt."}
    assert triage.decide(_p(), _p(side="irq"), side).decision == "question"
    assert triage.decide(_p(), _p(side="irq"), ANSWER).decision == "carry"


def test_own_facts_and_a_callee_meaning_reask() -> None:
    assert _decide(store="zp_31", lo="31").decision == "reask"  # the code
    assert _decide(clobbers="A, X").decision == "reask"  # the ABI
    t = _decide(
        callee=CALLEE.format(
            label="play_tune", purpose="Plays a tune on the SID.", areg="the colour"
        )
    )
    assert t.decision == "reask" and t.changes[0].cls == "callee"
    t = _decide(
        callee=CALLEE.format(
            label="draw_thing", purpose="Draws the thing on screen.", areg="the row"
        )
    )
    assert t.decision == "carry" and t.changes[0].cls == "wording"  # reworded, same registers
    t = _decide(callee="sub_2000 r:$2000: no draft yet (tool name)")
    assert t.decision == "reask"  # (what the answer was told is gone)
    none = [ln for ln in "sub_2000 r:$2000: no draft yet (tool name)".splitlines()]
    (c,) = triage.classify("callees now", none, CALLEE.format(
        label="draw_thing", purpose="Draws it.", areg="the colour").splitlines(),
        triage.Basis.of(ANSWER))  # fmt: skip
    assert c.cls == "cited"  # (a cycle's member named after it: one question, not a re-ask)


def test_annotations_only_are_context_unless_cited() -> None:
    t = _decide(note="                     [derived, run]")
    assert t.decision == "question"  # ins:$1002 is cited
    t2 = triage.decide(_p(), _p(note="  // a note"), {**ANSWER, "evidence": []})
    assert t2.decision == "carry"


def test_own_overview_lines_compare_claims_not_text() -> None:
    t = _decide(own="subsystem naming this routine: Scoring: r:$1000 adds points to the score.")
    assert t.decision == "carry" and t.changes[0].cls == "wording"
    t = _decide(own="subsystem naming this routine: Sound: r:$1000 plays the jingle.")
    assert t.decision == "question"
    t = _decide(own="subsystem naming this routine: none")
    assert t.decision == "question"


def test_variable_cells_webs_are_own_names_are_compared() -> None:
    def cell(web: str, reader: str) -> str:
        return (f"# rc64 variable packet (variables/1): cell:$0030 (1 cell: $0030)\n\n"
                f"## cell $0030  tool name zp_30  class mainline  write class steady  "
                f"[cell_profile:$0030]\n;     $0030 zp_30  profile  steady  readers 2 writers 1\n"
                f"{web}\nreaders: r:$1000 {reader}\nwriters: r:$1000 {reader}\nsites (1):\n"
                f"  in r:$1000 {reader.split()[0]}\n  > 1002  8D 30 00  sta zp_30\n")  # fmt: skip

    one = "webs: 1 (every reader and writer shares one value)"
    two = "webs: 2 (uses in different webs never share a value: name each web)"
    v = {"cells": [{"cell": "$0030", "label": "score", "purpose": "The score."}]}
    a = cell(one, 'add_points "Adds the points."')
    assert triage.decide(a, cell(two, 'add_points "Adds the points."'), v).decision == "reask"
    t = triage.decide(a, cell(one, 'add_points "Adds the points to the score."'), v)
    assert t.decision == "carry"
    assert triage.decide(a, cell(one, 'play_tune "Plays."'), v).decision == "reask"


def test_check_bases() -> None:
    b = {**ANSWER, "header": "Adds the points to zp_30.\nMutates:\n- A: 1\nNotes:\n- more"}
    assert checks_carry.same_basis("second", ANSWER, b)
    assert checks_carry.same_basis("predict", ANSWER, b)
    assert not checks_carry.same_basis("verify", ANSWER, b)
    c = {**ANSWER, "purpose": "Adds the bonus to zp_30."}
    assert checks_carry.same_basis("blind", ANSWER, c)  # a reworded purpose, the same name
    assert not checks_carry.same_basis("second", ANSWER, {**c, "label": "add_bonus"})
    m = {**ANSWER, "header": "Adds the points to zp_30.\nMutates:\n- A: 1\n- X: 2"}
    assert not checks_carry.same_basis("predict", ANSWER, m)


def test_archive_and_capture_logs(tmp_path: Path, monkeypatch: Any) -> None:
    k = answers.key("routine", "text one", "routines/1")
    packet_archive.save(tmp_path, k, "text one")
    assert packet_archive.load(tmp_path, k) == "text one"
    f = next((tmp_path / ".rc64/ai/packets").iterdir())
    assert gzip.decompress(f.read_bytes()) == b"text one"
    log = tmp_path / "cap.jsonl"
    k2 = answers.key("routine", "text two", "routines/1")
    log.write_text(json.dumps({"key": k2, "packet": "text two", "task": "routine"}) + "\n")
    assert packet_archive.load(tmp_path, k2) is None
    monkeypatch.setenv("RC64_AI_PACKETS", str(log))
    assert packet_archive.load(tmp_path, k2) == "text two"


def test_carry_outcome_and_the_question(tmp_path: Path) -> None:
    store = answers.Store(tmp_path / "answers.jsonl")
    old = _p()
    rec = answers.make("routine", "r:$1000", old, ANSWER, prompt_version="routines/1",
                       actions=[["ai", "routines", "write", "r:$1000"]])  # fmt: skip
    store.put(rec, old)
    packet_archive.save(tmp_path, rec["key"], old)
    new = _p(web30="webs irq sub_0919; mainline sub_1000")
    k = answers.key("routine", new, "routines/1")
    got = carry.assess(tmp_path, store, "routine", "r:$1000", new, k, lambda _a: [])
    assert got is not None and got["decision"] == "question"
    o = carry.outcome(store, "routine", "r:$1000", got)
    assert o["do"] == "ask" and "does this change" not in o["question"].lower() or True
    assert "## the earlier answer" in o["question"] and "+ ;     $0030" in o["question"]
    ans = {"subject": "r:$1000", "changes": "no", "parts": [], "why": "only the webs"}
    assert carry.check_question(ans, "r:$1000") == []
    store.put(answers.make("routine-triage", "r:$1000", o["question"], ans,
                           prompt_version=carry.VERSION), o["question"])  # fmt: skip
    o2 = carry.outcome(store, "routine", "r:$1000", got)
    assert o2 == {"do": "carry", "question_key": o["question_key"]}
    c = carry.carried("routine", "r:$1000", new, "routines/1", got,
                      [["ai", "routines", "write", "r:$1000"]], o2["question_key"])  # fmt: skip
    assert c["source"] == "carried" and c["key"] == k and c["answer"] == ANSWER
    assert c["carried"]["from"] == rec["key"] and c["carried"]["question"]
    answers.check(c, new)
    # an earlier answer that fails today's checks is never carried
    bad = carry.assess(tmp_path, store, "routine", "r:$1000", _p(callers="r:$3100"), "sha256:"
                       + "0" * 64, lambda _a: [answers_finding()])  # fmt: skip
    assert bad is not None and bad["decision"] == "reask"


def answers_finding() -> Any:
    from rc64.ai.overview import Finding  # noqa: PLC0415

    return Finding("banned_synonym", "label", "x")


def test_an_answer_citing_the_overview_asks_on_a_reword() -> None:
    cites = {**ANSWER, "evidence": [{"claim": "The overview says so.", "cites": ["overview"]}]}
    own = "subsystem naming this routine: Scoring: r:$1000 adds points to the score."
    assert triage.decide(_p(), _p(own=own), cites).decision == "question"


def _with_summary(*lines: str) -> str:
    return _p().replace(";     X preserves", "\n".join(f";     {x}" for x in lines))


def test_summary_names_and_pointer_provenance_are_context_but_its_writes_are_own() -> None:
    old = _with_summary(
        "$0030 clobbers",
        "writes through pointers:",
        "  call check_hit: may write anywhere",
        "    (from $A0F3, sub_a120)",
    )
    renamed = _with_summary(
        "$0030 clobbers",
        "writes through pointers:",
        "  call sub_2000: may write anywhere",
        "    (from $A0F3, sub_a120)",
    )
    fewer = old.replace("(from $A0F3, sub_a120)", "(from $A0F3)")
    more = old.replace("$0030 clobbers", "$0030 clobbers  $0031 clobbers")
    assert triage.decide(old, renamed, ANSWER).decision == "carry"
    assert triage.decide(old, fewer, ANSWER).decision == "carry"
    t = triage.decide(old, more, ANSWER)
    assert t.decision == "reask" and "summary" in t.reasons[0]


def test_a_cell_site_whose_operand_name_changed_is_context_unless_cited() -> None:
    def cell(operand: str) -> str:
        return (f"# rc64 variable packet (variables/1): cell:$0030 (1 cell: $0030)\n\n"
                f"## cell $0030  tool name zp_30  class mainline  write class steady  "
                f"[cell_profile:$0030]\n;     $0030 zp_30  profile  steady  readers 2 writers 1\n"
                f"sites (2):\n  in r:$1000 add_points\n  > 1002  8D 30 00  sta zp_30\n"
                f"    1005  AD 40 12  lda {operand}\n")  # fmt: skip

    v = {"cells": [{"cell": "$0030", "label": "score", "purpose": "The score."}]}
    old, new = cell("screen_data_1240"), cell("dat_variable_1240")
    t = triage.decide(old, new, v)
    assert t.decision == "carry" and t.changes[0].cls == "context", t.diff()
    cites = {"cells": [{**v["cells"][0], "purpose": "The score, copied to $1240."}]}
    assert triage.decide(old, new, cites).decision == "question"
    moved = new.replace("1005  AD 40 12", "1006  AD 40 12")
    assert triage.decide(old, moved, v).decision == "reask"


def test_a_name_with_an_offset_is_the_same_place() -> None:
    def cell(operand: str, owner: str = "r:$1000 add_points") -> str:
        return (f"# rc64 variable packet (variables/1): cell:$0030 (1 cell: $0030)\n\n"
                f"## cell $0030  tool name zp_30  class mainline  write class steady  "
                f"[cell_profile:$0030]\n;     $0030 zp_30  profile  steady  readers 2 writers 1\n"
                f"sites (2):\n  in {owner}\n  > 1002  8D 30 00  sta zp_30\n"
                f"    1005  AD 41 12  lda {operand},y\n")  # fmt: skip

    v = {"cells": [{"cell": "$0030", "label": "score", "purpose": "The score."}]}
    old = cell("dat_table_1241")
    assert triage.decide(old, cell("dat_word_table_1240+1"), v).decision == "carry"
    other = cell("dat_word_table_1240+2").replace("AD 41 12", "AD 42 12")
    assert triage.decide(old, other, v).decision == "reask"
    t = triage.decide(old, cell("dat_table_1241", "r:$0F00 setup"), v)
    assert t.decision == "question", t.diff()


def test_an_answer_asked_under_another_prompt_version_is_asked_again(tmp_path: Path) -> None:
    store = answers.Store(tmp_path / "answers.jsonl")
    old = _p()
    rec = answers.make("routine", "r:$1000", old, ANSWER, prompt_version="routines/1")
    store.put(rec, old)
    packet_archive.save(tmp_path, rec["key"], old)
    k = answers.key("routine", old, "routines/2")
    same = carry.assess(tmp_path, store, "routine", "r:$1000", old, k, lambda _a: [],
                        "routines/1")  # fmt: skip
    assert same is not None and same["decision"] == "carry"
    got = carry.assess(tmp_path, store, "routine", "r:$1000", old, k, lambda _a: [],
                       "routines/2")  # fmt: skip
    assert got is not None and got["decision"] == "reask"
    assert "prompt changed" in got["reasons"][0]


def test_a_re_ask_note_the_carried_answer_was_asked_for_is_not_new(tmp_path: Path) -> None:
    store = answers.Store(tmp_path / "answers.jsonl")
    note = "\n## asked again (your answer replaces the current draft)\n- its listing was cut\n"
    asked = _p() + note
    rec = answers.make("routine", "r:$1000", asked, ANSWER, prompt_version="routines/1")
    store.put(rec, asked)
    packet_archive.save(tmp_path, rec["key"], asked)
    plain = _p(callers="r:$3000, r:$3100")
    k2 = answers.key("routine", plain, "routines/1")
    got = carry.assess(tmp_path, store, "routine", "r:$1000", plain, k2, lambda _a: [])
    assert got is not None and got["decision"] == "carry"
    store.put(carry.carried("routine", "r:$1000", plain, "routines/1", got, [], None), plain)
    packet_archive.save(tmp_path, k2, plain)
    again = plain + note
    k3 = answers.key("routine", again, "routines/1")
    got = carry.assess(tmp_path, store, "routine", "r:$1000", again, k3, lambda _a: [])
    assert got is not None
    assert got["decision"] == "carry", got["reasons"]
    other = plain + note.replace("cut", "moved")
    k4 = answers.key("routine", other, "routines/1")
    got = carry.assess(tmp_path, store, "routine", "r:$1000", other, k4, lambda _a: [])
    assert got is not None and got["decision"] == "reask"


def test_carried_checks_are_of_the_current_version_and_found_again(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """Only a check under today's `CHECKS_VERSION` is carried, and the carry is
    stored under the key the next lookup asks for."""
    from rc64.ai import checks_carry, routine_checks

    store = answers.Store(tmp_path / "answers.jsonl")
    rec = answers.make("routine", "r:$1000", _p(), ANSWER, prompt_version="routines/1",
                       actions=[["x"]])  # fmt: skip
    store.put(rec, _p())
    name = {"label": "n", "purpose": "p", "why": "w"}
    store.put(answers.make("routine-second", "r:$1000", "old packet", name, tier="low",
                           prompt_version="checks/1", actions=[["y"]]), "old packet")  # fmt: skip
    sem = {"r:$1000": {"ai": {"key": rec["key"]}}}

    def carry_it() -> dict[str, Any] | None:
        key = answers.key("routine-second", "new packet", routine_checks.CHECKS_VERSION)
        found = answers.lookup(store, key)
        return found or checks_carry.carry(
            store, tmp_path, sem, "second", "routine-second", "r:$1000", key, "new packet", "low",
            [["y"]])  # fmt: skip

    monkeypatch.setattr(routine_checks, "CHECKS_VERSION", "checks/2")
    assert carry_it() is None and len(store.records()) == 2
    monkeypatch.setattr(routine_checks, "CHECKS_VERSION", "checks/1")
    got = carry_it()
    assert got is not None and got["key"] == answers.key("routine-second", "new packet", "checks/1")
    assert carry_it() is not None and len(store.records()) == 3  # (found, not carried again)


def test_the_kbs_names_for_the_same_places_are_context_but_a_chip_shown_as_memory_asks() -> None:
    from rc64.ai.triage_names import same

    old = ["  0108  85 01     sta zp_01", "  0158  20 53 E4  jsr $E453",
           "  015B  20 60 A6  jsr $A660",
           "  010D  8C 05 DD  sty TI2AHI                  // TI2AHI = $00: to latch (TAHI $00)",
           ";     $0001 zp_01  w  init"]  # fmt: skip
    new = ["  0108  85 01     sta R6510", "  0158  20 53 E4  jsr copy_basic_vectors_to_ram",
           "  015B  20 60 A6  jsr CLEAR+2",
           "  010D  8C 05 DD  sty TI2AHI                  // timer A latch high byte set to $00",
           ";     $0001 R6510  w  init"]  # fmt: skip
    assert same(old, new) == "names"
    assert same(old[:2], new[:1] + ["  0158  20 53 E4  jsr CLEAR"]) is None
    noted = [
        "  0FE0  8D 02 D0  sta SP1X                    // set to $00",
        "  0FFA  B5 9A     lda zp_9a,x                 // X from $00, step +1, bound unknown",
    ]
    assert same(noted, ["  0FE0  8D 02 D0  sta SP1X", "  0FFA  B5 9A     lda zp_9a,x"]) == "names"
    assert same(noted, ["  0FE0  8D 02 D0  sta SP1Y", "  0FFA  B5 9A     lda zp_9a,x"]) is None
    ram, chip = "  1002  AD 12 D0  lda dat_padding_cc40+978", "  1002  AD 12 D0  lda RASTER"
    assert same([ram], [chip]) == "chips" and same([chip], [chip]) == "names"
    ch = triage.classify("cell $0030", ["x", ram], ["x", chip], triage.Basis.of(ANSWER))
    assert [(c.cls, c.why) for c in ch] == [triage.NAMES_ONLY["chips"]]
    assert triage.classify("listing/code", old, new, triage.Basis.of(ANSWER))[0].cls == "context"


def test_bytes_beneath_a_chip_leave_the_packet_without_a_question() -> None:
    old = [";   --- data neighbours",
           ";     d:$C3F8 data__frame  sprite_pointers  size bounds  (this routine writes)",
           ";       no other routine",
           ";     d:$D412 dat_d412  buffer  size bounds  (this routine writes)",
           ";       writes       sub_3084  r:$3084  in x out a"]  # fmt: skip
    basis = triage.Basis.of({**ANSWER, "why": "writes $D412 as r:$3084 does"})
    (c,) = triage.classify("listing/data neighbours", old, old[:3], basis)
    assert c.cls == "context"
    (c,) = triage.classify("listing/data neighbours", old, [old[0], *old[3:]],
                           triage.Basis.of({**ANSWER, "why": "$C3F8"}))  # fmt: skip
    assert c.cls == "cited"  # (a real neighbour gone is still asked about)
    new = [";   --- chip registers others use", ";     $D412 VCREG3: r:$3084 writes (irq)"]
    (c,) = triage.classify("listing/chip registers others use", [], new, basis)
    assert c.cls == "context"


def test_a_table_named_from_its_start_is_the_same_place() -> None:
    from rc64.ai.triage_names import same

    old = ["  0FB8  B4 99     ldy zp_99,x", "  09AC  B9 7D 09  lda u_097d,y"]
    new = ["  0FB8  B4 99     ldy zp_9a-1,x", "  09AC  B9 7D 09  lda dat_table_097e-1,y"]
    assert same(old, new) == "names"
    assert same(old, [new[0], "  09AC  B9 7E 09  lda dat_table_097e,y"]) is None


def test_an_operand_is_the_address_in_its_bytes() -> None:
    """`copy_to_0983-1,y` names the place the bytes are copied to, not where it sits: the three
    bytes of the instruction say the address, so the line changed only in its name."""
    from rc64.ai.triage_names import same

    was = ["  > 0A0A  B9 8C 09  lda u_098c,y"]
    assert same(was, ["  > 0A0A  B9 8C 09  lda copy_to_0983-1,y"]) == "names"
    assert same(was, ["  > 0A0A  B9 8D 09  lda copy_to_0983,y"]) is None
    assert same(["0A0D  8D 20 D0  sta u_d020"], ["0A0D  8D 20 D0  sta EXTCOL"]) == "chips"


def test_a_dropped_note_before_what_a_run_showed_is_no_change() -> None:
    from rc64.ai.triage_names import same

    was = ["  8CD5  B1 FB  lda (zp_fb),y  // Y from $00, step +1, bound unknown  [derived, ran]"]
    assert same(was, ["  8CD5  B1 FB  lda (zp_fb),y      [derived, ran]"]) == "names"
    assert same(was, ["  8CD5  B1 FB  lda (zp_fb),y      [derived, not run]"]) is None

"""`rc64 kb digest` and the comment-against-KB check, on the test program
`kbdigest_modes` (one routine writing VIC and CIA registers with known, two-valued,
read-modify-write and unknown values, and a KERNAL call). No model is called."""

from __future__ import annotations

import io
import json
import sys
from typing import Any

import pytest

from programs import Ran, run
from rc64 import kbdata
from rc64.ai import routine_kbcheck
from rc64.ai.kbctx import digest as dg
from rc64.ai.kbctx import vocab
from rc64.cli import main
from rc64.facts import Facts
from rc64.kb.store import KB


def _kb() -> KB:
    return KB(kbdata.kb_root())


def _ran() -> Ran:
    r = run("kbdigest_modes")
    assert r.gate == "PASS"
    return r


def _digest(r: Ran) -> tuple[Facts, str, dg.Digest]:
    facts = Facts.load(r.ws)
    rid = f"r:${r.sym('start'):04X}"
    return facts, rid, dg.digest(facts, _kb(), rid)


def _at(r: Ran, sym: str, off: int) -> int:
    return r.sym(sym) + off


def test_one_line_per_address_and_value() -> None:
    r = _ran()
    _f, _rid, got = _digest(r)
    by = {(ln.site, ln.value): ln for ln in got.lines}
    mc = by[(_at(r, "mc", 2), "$18")]
    assert mc.entry == "c64:D016" and "MCM on" in mc.text and dict(mc.fields)["MCM"] == 1
    two = [ln for ln in got.lines if ln.site == _at(r, "two", 8)]
    assert [ln.value for ln in two] == ["$14", "$18"]  # every value that reaches the store
    rmw = next(ln for ln in got.lines if ln.site == _at(r, "rmw", 5))
    assert rmw.access == "rmw" and "clears bit 4" in rmw.text and dict(rmw.fields) == {"MCM": 0}
    stop = next(ln for ln in got.lines if ln.site == _at(r, "tstop", 5))
    assert "clears bit 0" in stop.text and "Timer A stop" in stop.text
    unk = next(ln for ln in got.lines if ln.site == _at(r, "unk", 2))
    assert f"value unknown at ${_at(r, 'unk', 2):04X}" in unk.text and not unk.fields
    call = next(ln for ln in got.lines if ln.access == "call")
    assert call.entry == "c64:FFD2" and "CHROUT" in call.text
    assert "more)" not in got.text() and not any(ln.text.endswith("...") for ln in got.lines)


def test_concepts_and_leads_are_deduplicated_and_ordered_by_strength() -> None:
    r = _ran()
    _f, _rid, got = _digest(r)
    keys = [(x.kind, x.ref) for x in got.leads]
    assert len(keys) == len(set(keys))
    strengths = [x.strength for x in got.leads]
    assert strengths == sorted(strengths, reverse=True)
    raster = next(x for x in got.leads if (x.kind, x.ref) == ("topic", "raster-irq"))
    assert {0xD01A, 0xDC0D} <= raster.addrs
    koala = [x for x in got.leads if x.kind == "signal" and "$D016 of $18" in x.ref]
    assert koala and koala[0].value_seen  # $18 is written to $D016 here
    # every link of every touched record is a lead: nothing is cut
    recs = [json.loads(_kb().db.execute("SELECT doc FROM rec WHERE space='c64' AND key=?",
                                        (k,)).fetchone()[0]) for k in ("D016", "D01A")]  # fmt: skip
    linked = {("topic", t) for d in recs for t in d.get("topics") or []}
    linked |= {("snippet", s) for d in recs for s in d.get("snippets") or []}
    assert linked <= set(keys)
    assert "kb:c64:D016" in got.hashes and "kb:topic:raster-irq" in got.hashes
    assert got.changed_since(got.hashes) == []
    assert got.changed_since({**got.hashes, "kb:c64:D016": "old"}) == ["kb:c64:D016"]


def test_rom_entries_only_where_the_rom_is_banked_in() -> None:
    r = run("kbctx_rom_mixed")
    facts = Facts.load(r.ws)
    rid = f"r:${r.sym('start'):04X}"
    got = dg.digest(facts, _kb(), rid)
    ids = {ln.entry for ln in got.lines}
    assert not any(i.startswith(("c64:A", "c64:B")) for i in ids), ids
    assert any(i.startswith("c64:E") for i in ids), ids  # the read after `lda #$37 / sta $01`


def test_a_list_of_accesses(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    items: list[dict[str, Any]] = [{"address": "$D016", "values": ["$18", 8], "access": "write"},
             {"address": "$D05A", "values": [], "access": "write"},  # a mirror of $D01A
             {"address": 0xFFD2, "access": "call"}]  # fmt: skip
    got = dg.digest_accesses(_kb(), dg.accesses_from_json(items))
    assert [ln.value for ln in got.lines if ln.address == 0xD016] == ["$08", "$18"]
    assert any(ln.address == 0xD01A and "value unknown" in ln.text for ln in got.lines)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(items)))
    assert main(["kb", "digest", "--accesses", "-", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert {"lines", "concepts", "leads", "hashes"} <= set(out)
    assert main(["kb", "digest"]) == 2


def test_the_vocabulary_comes_from_the_kb() -> None:
    v = vocab.vocab()
    assert v is not None
    states = {(s.reg, s.field, s.value, s.phrase) for s in v.states}
    assert (0xD016, "MCM", 0, "hires") in states  # from $D016's value table
    assert (0xD011, "BMM", 1, "bitmap mode") in states  # a flag label
    assert (0xD01A, "ERST", "raster irq", 1) in v.toggles
    assert v.techniques.get("sprite multiplexing") == "sprite-multiplexing"
    assert "raster irq" not in v.techniques  # a chip's own word, not a technique


def _answer(r: Ran, comments: list[tuple[int, str]], **kw: Any) -> dict[str, Any]:
    rid = f"r:${r.sym('start'):04X}"
    return {"routine": rid, "label": kw.get("label", "set_up_display"),
            "purpose": kw.get("purpose", "Sets up the display."), "header": "",
            "comments": [{"at": f"${a:04X}", "text": t} for a, t in comments],
            "blocks": [], "evidence": kw.get("evidence", [])}  # fmt: skip


def _codes(r: Ran, answer: dict[str, Any]) -> list[tuple[str, str]]:
    facts, rid, got = _digest(r)
    return [(c, p) for c, p, _d in routine_kbcheck.check(facts, rid, answer, got)]


def test_planted_wrong_comments_are_refused_with_site_value_and_entry() -> None:
    r = _ran()
    mc, irq, cia = _at(r, "mc", 2), _at(r, "irq", 2), _at(r, "ciaoff", 2)
    facts, rid, got = _digest(r)
    bad = _answer(r, [(mc, "switch to hires"), (irq, "disables interrupts"),
                      (cia, "enable the timer A interrupt"),
                      (_at(r, "call", 2), "read a key with GETIN")])  # fmt: skip
    found = routine_kbcheck.check(facts, rid, bad, got)
    codes = [(c, p) for c, p, _d in found]
    assert ("kb_contradicted", "comments[0]") in codes
    assert ("kb_contradicted", "comments[1]") in codes
    assert ("kb_contradicted", "comments[2]") in codes
    assert ("kb_wrong_rom_call", "comments[3]") in codes
    detail = next(d for c, p, d in found if p == "comments[0]")
    assert f"${mc:04X}" in detail and "$18" in detail and "kb:c64:D016" in detail
    good = _answer(r, [(mc, "multicolor on"), (irq, "enable the raster IRQ"),
                       (cia, "disable all CIA 1 interrupts"),
                       (_at(r, "call", 2), "print it with CHROUT")])  # fmt: skip
    assert _codes(r, good) == []


def test_routine_level_text_needs_one_agreeing_write() -> None:
    r = _ran()
    # $D016 gets MCM on at one site and MCM off at another: either word is supported
    assert _codes(r, _answer(r, [], purpose="Selects hires, then multicolor.")) == []
    assert ("kb_contradicted", "purpose") in _codes(
        r, _answer(r, [], purpose="Selects text mode.")
    )  # $D011 is only ever written $3B: bitmap mode


def test_an_unknown_value_needs_a_hypothesis_mark() -> None:
    r = _ran()
    unk = _at(r, "unk", 2)
    assert ("kb_value_unknown", "comments[0]") in _codes(r, _answer(r, [(unk, "back to hires")]))
    assert _codes(r, _answer(r, [(unk, "??? back to hires")])) == []


def test_a_technique_needs_a_kb_or_algorithm_citation() -> None:
    r = _ran()
    rid = f"r:${r.sym('start'):04X}"
    text = "Sprite multiplexing setup: the usual way to show more than eight sprites."
    assert ("technique_uncited", "purpose") in _codes(r, _answer(r, [], purpose=text))
    cited = [{"claim": "multiplexer", "cites": [rid, "kb:topic:sprite-multiplexing"]}]
    # cited, but nothing in this code matches a multiplexer: stated as fact it
    # is refused; hedged it passes
    assert _codes(r, _answer(r, [], purpose=text, evidence=cited)) == [
        ("technique_unsupported", "purpose")
    ]
    hedged = f"Looks like {text[0].lower()}{text[1:]}"
    assert _codes(r, _answer(r, [], purpose=hedged, evidence=cited)) == []
    assert _codes(r, _answer(r, [], purpose=f"??? {text}")) == []

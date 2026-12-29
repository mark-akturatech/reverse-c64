"""The KB context builder's profiles, the verifier's floor and `rc64 kb context`."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

import kbctx
from conftest import needs_kickass
from kbctx import ctx, entry
from programs import run
from rc64.ai import kb_context
from rc64.ai.kb_context import Scope
from rc64.ai.kbctx import depth, profiles
from rc64.cli import main

pytestmark = needs_kickass
CONCEPT = ("architect", "module_split", "terminology", "tidy", "doc_writer")


def ids(c: kb_context.KbContext) -> list[str]:
    return [i for i, _ in c.selection]


def test_concept_profiles_carry_no_address_card() -> None:
    for profile in CONCEPT:
        irq = ctx("kbctx_raster_irq", "program", profile)
        assert ids(irq) == ["topic:raster-irq"], profile
        bank = ctx("kbctx_banking", "program", profile)
        assert ids(bank) == ["banking:%100", "banking:%101"], profile
    text = entry(ctx("kbctx_banking", "program", "architect"), "banking:%101")
    assert text.splitlines()[:2] == [
        "[banking:%101] $01 bits %101",
        "$1000 ram, $8000 ram, $A000 ram, $C000 ram, $D000 io, $E000 ram",
    ]
    summary = entry(ctx("kbctx_raster_irq", "program", "architect"), "topic:raster-irq")
    assert summary.splitlines()[0] == "[topic:raster-irq summary] Raster interrupts"
    assert summary.splitlines()[-1] == "more: rc64 kb topic raster-irq"


def test_doc_writer_sends_how_it_works() -> None:
    c = ctx("kbctx_raster_irq", "program", "doc_writer")
    text = entry(c, "topic:raster-irq")
    assert text.splitlines()[0] == "[topic:raster-irq how_it_works] Raster interrupts"
    assert "Four VIC IRQ sources latch in $D019" in text and len(text) <= 1200
    assert c.selection == (("topic:raster-irq", "full"),)


def test_comments_see_at_least_what_purpose_sees() -> None:
    for name in kbctx.PROGRAMS:
        for r in run(name).of("routine"):
            purpose = dict(ctx(name, r.id, "routine_purpose").selection)
            comments = dict(ctx(name, r.id, "routine_comments").selection)
            assert set(purpose) <= set(comments), (name, r.id)
            for eid, d in purpose.items():
                assert depth.ORDER[comments[eid]] >= depth.ORDER[d], (name, r.id, eid)
    # the difference: a mirror write with an unknown value is a card for purpose
    assert ("c64:D020", "card") in ctx("kbctx_raster_irq", "r:$082B", "routine_purpose").selection
    assert ("c64:D020", "full") in ctx("kbctx_raster_irq", "r:$082B", "routine_comments").selection


def test_scan_profiles_send_cards_for_what_is_written() -> None:
    c = ctx("kbctx_raster_irq", "program", "scan_indirect")
    assert all(d == "card" for _, d in c.selection)
    assert {"c64:0314-0315", "c64:EA31", "c64:EA81", "c64:D01A"} <= set(ids(c))
    assert not any(i.startswith(("topic:", "opcode:")) for i in ids(c))
    # the raster read in the wait loop is not a write: only the compare-line write selects it
    assert not any("read" in t for t in c.trace["c64:D012"] if " at $" in t)


def test_data_profiles_send_vic_layout_registers_in_full() -> None:
    c = ctx("player_sink", "program", "scan_data")
    assert ("c64:D018", "full") in c.selection
    assert all(d == "card" for i, d in c.selection if i not in profiles.VIC_LAYOUT)
    assert ctx("player_sink", "program", "data_labels").selection == c.selection


def test_debug_sends_the_base_depth() -> None:
    c = ctx("kbctx_raster_irq", "r:$082B", "debug")
    assert ("c64:D020", "full") in c.selection
    assert "full: base depth (debug)" in c.trace["c64:D020"]


def test_verifier_floor_and_named_registers() -> None:
    view = run("kbctx_cia_mask").res.view
    floor = (("c64:D018", "card"), ("c64:DD00", "full"))
    scope = Scope.claim(["reg_write:$0815:$D016"], [0xD018])
    c = kb_context.build(view, scope, "claim_verifier", kbctx.kb(), floor)
    got = dict(c.selection)
    assert got["c64:D018"] == "full" and got["c64:DD00"] == "full" and got["c64:D016"] == "full"
    text = entry(c, "c64:D018")
    assert "write bits 4-7 VM" in text and "read bits" in text
    assert "in the worker's selection" in c.trace["c64:DD00"]
    # an entry the worker saw is never dropped or made shallower
    plain = kb_context.build(view, Scope.claim([], []), "claim_verifier", kbctx.kb(), floor)
    assert dict(plain.selection) == {"c64:D018": "card", "c64:DD00": "full"}


# ---- command line ----------------------------------------------------------------------------


def _cli(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    code = main(["kb", "--kb", str(kbctx.kb().root), "context", *args])
    out = capsys.readouterr()
    return code, out.out, out.err


def test_cli_prints_the_block_and_why(capsys: pytest.CaptureFixture[str]) -> None:
    ws = str(run("kbctx_cia_mask").ws.root)
    code, out, _ = _cli(["$080E", "-w", ws, "--why"], capsys)
    assert code == 0
    assert "[c64:D016 full] SCROLX" in out
    assert "selection (routine_purpose, builder v1, core " in out
    assert "  c64:D016 full\n      write $D016 at $0815 (value $18)" in out
    code, plain, _ = _cli(["r:$080E", "-w", ws], capsys)
    assert code == 0 and "write $D016 at" not in plain and "  c64:DD0D full" in plain


def test_cli_json_matches_build(capsys: pytest.CaptureFixture[str]) -> None:
    r = run("kbctx_raster_irq")
    code, out, _ = _cli(["program", "--profile", "debug", "--json", "-w", str(r.ws.root)], capsys)
    assert code == 0
    want = ctx("kbctx_raster_irq", "program", "debug")
    assert [tuple(s) for s in json.loads(out)["selection"]] == list(want.selection)
    assert json.loads(out)["hashes"] == want.hashes


def test_cli_object_target(capsys: pytest.CaptureFixture[str]) -> None:
    r = run("sta_d400_x")
    code, out, _ = _cli(["d:$0832", "-w", str(r.ws.root), "--profile", "data_labels"], capsys)
    assert code == 0 and "selection (data_labels" in out


def test_cli_errors(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    ws = str(run("kbctx_raster_irq").ws.root)
    code, _, err = _cli(["$0900", "-w", ws], capsys)
    assert code != 0 and "nearest routines: r:$0838, r:$082B, r:$080E" in err
    code, _, err = _cli(["$080E", "-w", ws, "--profile", "routine_naming"], capsys)
    assert code != 0 and "unknown profile" in err and "routine_comments" in err
    code, _, err = _cli(["program", "-w", str(tmp_path)], capsys)
    assert code != 0 and "no rc64 workspace" in err


def test_the_command_writes_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    r = run("kbctx_raster_irq")

    def state() -> dict[str, str]:
        return {
            str(p): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(r.ws.root.rglob("*"))
            if p.is_file()
        }

    before = state()
    targets = ["program", *[x.id for x in r.of("routine")]]
    for target in targets:
        for profile in profiles.PROFILES:
            code, _, _ = _cli([target, "-w", str(r.ws.root), "--profile", profile], capsys)
            assert code == 0, (target, profile)
    assert state() == before

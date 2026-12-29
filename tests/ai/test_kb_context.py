"""The KB context builder: scopes, normalisation and triggers (`rc64.ai.kb_context`).

Purpose-built programs from `tests/data/programs/` and the context test KB; cases no program
can produce yet (drive code, an ambiguous banking state) use facts built in memory.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

import kbctx
from conftest import needs_kickass
from kbctx import ctx, entry, rec, routine_view
from programs import run
from rc64.ai import kb_context
from rc64.ai.kb_context import Scope
from rc64.ai.kbctx import profiles
from rc64.kb.store import KB

pytestmark = needs_kickass


def ids(c: kb_context.KbContext) -> list[str]:
    return [i for i, _ in c.selection]


def build(view: kbctx.View, profile: str = "debug", scope: Scope | None = None):  # type: ignore[no-untyped-def]
    return kb_context.build(view, scope or Scope.routine("r:$1000"), profile, kbctx.kb())


# ---- contract and scopes -----------------------------------------------------------------


def test_unknown_profile_lists_the_valid_ones() -> None:
    with pytest.raises(ValueError, match="routine_purpose") as e:
        ctx("kbctx_cia_mask", "program", "routine_naming")
    assert all(name in str(e.value) for name in profiles.PROFILES)
    assert len(profiles.PROFILES) == 14


def test_routine_scope_sees_only_its_instructions() -> None:
    main = ctx("kbctx_raster_irq", "r:$080E")
    wait = ctx("kbctx_raster_irq", "r:$082B")
    handler = ctx("kbctx_raster_irq", "r:$0838")
    assert "c64:0314-0315" in ids(main) and "c64:D020" not in ids(main)
    assert ids(wait) == ["c64:D012", "c64:D020", "opcode:A7"]
    assert ids(handler) == ["c64:EA81", "c64:D019", "c64:D021"]
    assert main.trace["_scope"][0] == "13 instructions in scope"
    assert main.version == kb_context.VERSION and len(main.core_sha) == 64


def test_group_and_program_scopes() -> None:
    view = run("kbctx_raster_irq").res.view
    both = kb_context.build(view, Scope.group(["r:$082B", "r:$0838"]), "debug", kbctx.kb())
    assert set(ids(both)) == {
        "c64:D012",
        "c64:D020",
        "opcode:A7",
        "c64:EA81",
        "c64:D019",
        "c64:D021",
    }
    whole = ctx("kbctx_raster_irq")
    assert set(ids(both)) < set(ids(whole))
    with pytest.raises(ValueError, match="no routine"):
        kb_context.build(view, Scope.routine("r:$4000"), "debug", kbctx.kb())


def test_object_scope_takes_only_the_accessing_instructions() -> None:
    r = run("sta_d400_x")
    table = next(o for o in r.of("object") if o.data["start"] == "$0832")
    c = ctx("sta_d400_x", table.id)
    # the routine also writes the SID, colour RAM and a sprite pointer: none of it is in scope
    assert ids(c) == []
    assert c.trace["_scope"][0] == "1 instructions in scope"


def test_claim_scope_names_addresses() -> None:
    view = run("kbctx_cia_mask").res.view
    c = kb_context.build(
        view, Scope.claim(["reg_write:$0815:$D016"], [0xD018]), "claim_verifier", kbctx.kb()
    )
    assert ids(c) == ["c64:D016", "c64:D018"]
    assert "named $D018" in c.trace["c64:D018"]


def test_same_context_twice() -> None:
    assert ctx("kbctx_raster_irq").to_json() == ctx("kbctx_raster_irq").to_json()


# ---- normalisation ---------------------------------------------------------------------------


def test_vic_mirror_folds_to_the_base_register() -> None:
    c = ctx("kbctx_raster_irq", "r:$082B")
    assert "c64:D020" in ids(c) and not any("D060" in i for i in ids(c))
    assert "write $D020 at $0832" in c.trace["c64:D020"]


def test_cia_mirror_through_an_index() -> None:
    view = routine_view(
        {
            0x1000: {
                "mn": "lda",
                "mode": "abx",
                "kind": "read",
                "index": "x",
                "ranges": [["$DDFD", "$DDFE"]],
                "roles": [("$DDFD", "$DDFE", "cia2_register")],
            }
        }
    )
    c = build(view)
    assert ids(c) == ["c64:DD0D"]
    assert c.trace["c64:DD0D"][0] == "read $DD0D at $1000 [indexed]"


def test_indexed_walk_collapses_to_one_entry() -> None:
    c = ctx("sta_d400_x")
    assert ("c64:D400-D418", "card") in c.selection
    assert not any(i.startswith("c64:D40") and "-" not in i for i in ids(c))
    whole = ctx("player_sink")  # STA $D400,X over 25 registers
    assert ("c64:D400-D418", "card") in whole.selection


def test_ram_under_io_and_under_the_kernal() -> None:
    c = ctx("kbctx_banking")
    assert "c64-ram:D000-DFFF" in ids(c) and "c64:D020" not in ids(c)
    assert "c64-ram:E000-FFF9" in ids(c)
    assert "write $D020 at $081F (value $34)" in c.trace["c64-ram:D000-DFFF"]


def _read_e000(port: str) -> list[str]:
    view = routine_view(
        {0x1000: {"mn": "lda", "mode": "abs", "kind": "read", "ranges": [["$E000", "$E001"]],
                  "port": port}}
    )  # fmt: skip
    return ids(build(view, "routine_comments"))


def test_rom_only_where_every_banking_state_maps_it() -> None:
    # (ai-routines: a ROM card under a mixed or unknown $01 invited wrong names, e.g. BASIC's
    # FOUT tables for game RAM at $A000-$BFFF; RAM under the ROM is still named)
    assert _read_e000("{$35,$37}") == ["c64-ram:E000-FFF9"]
    assert _read_e000("$37") == ["c64:E000"]
    assert _read_e000("$35") == ["c64-ram:E000-FFF9"]


def test_unbounded_store_selects_nothing_and_is_counted() -> None:
    view = routine_view(
        {
            0x1000: {
                "mn": "sta",
                "mode": "izy",
                "kind": "write",
                "index": "y",
                "bounded": False,
                "ranges": [],
            }
        }
    )
    c = build(view)
    assert c.selection == () and "unbounded accesses: 1" in c.trace["_scope"]


def test_plain_program_ram_has_no_entry() -> None:
    c = ctx("sta_d400_x")
    assert not any(i.startswith("c64:08") or i.startswith("c64:04") for i in ids(c))
    assert "c64:07F8" in ids(c)  # a sprite pointer store is named by its role


# ---- triggers --------------------------------------------------------------------------------


def test_rom_call_into_the_middle_of_a_routine() -> None:
    c = ctx("kbctx_banking")
    assert "c64:E3A2" in ids(c)
    assert "(entered at +$0D)" in entry(c, "c64:E3A2").splitlines()[0]
    assert "call $E3AF at $080E (+$0D)" in c.trace["c64:E3A2"]


def test_kernal_jump_table_calls_are_covered_by_the_core_sheet() -> None:
    c = ctx("call_rom")
    assert c.selection == (("c64:FFD2", "omit"), ("c64:FFE4", "omit"))
    assert c.block == "" and "omit: the core sheet covers it in full" in c.trace["c64:FFD2"]


def test_irq_exit_and_vector_write() -> None:
    assert "c64:EA81" in ids(ctx("kbctx_raster_irq", "r:$0838"))
    main = ctx("kbctx_raster_irq", "r:$080E")
    assert {"c64:0314-0315", "c64:EA31"} <= set(ids(main))
    assert "power-on target of the vector written at $0811" in main.trace["c64:EA31"]
    assert "c64:EA31" in ids(ctx("irq_install"))


def test_raster_wait_carries_timing_notes() -> None:
    c = ctx("kbctx_raster_irq", "r:$082B")
    assert "read $D012 at $082B [raster wait]" in c.trace["c64:D012"]
    assert "\ntiming: " in entry(c, "c64:D012")
    # the write of the compare line in the main routine is no raster wait
    assert "raster wait" not in " ".join(ctx("kbctx_raster_irq", "r:$080E").trace["c64:D012"])


def test_illegal_opcode_entry() -> None:
    c = ctx("kbctx_raster_irq", "r:$082B")
    text = entry(c, "opcode:A7")
    assert text.splitlines()[:2] == [
        "[opcode:A7] lax zp",
        "undocumented, stable, 2 bytes, 3 cycles, flags NZ",
    ]
    assert "LAX" in text and text.endswith("more: rc64 kb topic illegal-opcodes")
    assert not any(i.startswith("opcode:") for i in ids(ctx("kbctx_cia_mask")))


def test_in_irq_gotcha_only_in_the_handler() -> None:
    handler = ctx("kbctx_raster_irq", "r:$0838", "routine_comments")
    main = ctx("kbctx_raster_irq", "r:$080E", "routine_comments")
    note = "Latches never self-clear; ack before RTI"
    assert note in entry(handler, "c64:D019") and note not in entry(main, "c64:D019")
    assert "write $D019 at $083A (value $01) [in IRQ]" in handler.trace["c64:D019"]


def test_rom_dependent_record_suppressed_when_the_kernal_is_out() -> None:
    c = ctx("kbctx_banking")
    assert "c64:00A0-00A2" not in ids(c)
    (why,) = c.trace["c64:00A0-00A2"]
    assert why.startswith("suppressed: rom_dependent (kernal)") and "$0819" in why
    # the same store with the KERNAL in does select the jiffy clock
    view = routine_view(
        {0x1000: {"mn": "sta", "mode": "zp", "kind": "write", "ranges": [["$00A0", "$00A1"]]}}
    )
    assert ids(build(view)) == ["c64:00A0-00A2"]


def test_rom_dependent_record_suppressed_when_the_irq_is_replaced() -> None:
    site = {0x1000: {"mn": "sta", "mode": "zp", "kind": "write", "ranges": [["$00A0", "$00A1"]]}}
    own = rec("vector_value", "vector_value:$0314>$2000", {"cell": "$0314", "target": "$2000"})
    c = build(routine_view(site, [own]))
    assert c.selection == () and "KERNAL IRQ is replaced" in c.trace["c64:00A0-00A2"][0]
    exit_ = rec(
        "edge",
        "edge:$2010>$EA31:jump",
        {"src": "$2010", "dst": "$EA31", "kind": "jump", "external": True},
    )
    assert ids(build(routine_view(site, [own, exit_]))) == ["c64:00A0-00A2"]


def test_one_topic_trigger_is_not_enough() -> None:
    write = {"mn": "sta", "mode": "abs", "kind": "write"}
    reg = [("$D012", "$D013", "vic_register")]
    one = routine_view({0x1000: {**write, "ranges": [["$D012", "$D013"]], "roles": reg}})
    assert "topic:raster-irq" not in ids(build(one))
    two = routine_view(
        {
            0x1000: {**write, "ranges": [["$D012", "$D013"]], "roles": reg},
            0x1003: {
                **write,
                "ranges": [["$D01A", "$D01B"]],
                "roles": [("$D01A", "$D01B", "vic_register")],
            },
        }
    )
    c = build(two)
    assert "topic:raster-irq" in ids(c)
    assert c.trace["topic:raster-irq"][:2] == [
        "write $D012 (strong): xref:$1000",
        "write $D01A (strong): xref:$1003",
    ]
    # the handler alone acknowledges $D019 (one weak trigger): no topic
    assert not any(i.startswith("topic:") for i in ids(ctx("kbctx_raster_irq", "r:$0838")))
    assert "topic:raster-irq" in ids(ctx("kbctx_raster_irq", "r:$080E"))


def test_the_same_fact_does_not_count_twice() -> None:
    # one instruction that writes $D012 and $D01A through an index is one fact record
    view = routine_view(
        {
            0x1000: {
                "mn": "sta",
                "mode": "abx",
                "kind": "write",
                "index": "x",
                "ranges": [["$D012", "$D01B"]],
                "roles": [("$D012", "$D01B", "vic_register")],
            }
        }
    )
    assert "topic:raster-irq" not in ids(build(view))


def test_pull_only_topic_and_topic_links_never_push() -> None:
    whole = [i for name in kbctx.PROGRAMS for i in ids(ctx(name))]
    assert "topic:3d-graphics" not in whole
    # $D020 links several topics; writing it alone selects none
    assert not any(i.startswith("topic:") for i in ids(ctx("irq_install")))


def test_fact_triggers_fire_topics() -> None:
    c = ctx("patched_jsr")
    assert "topic:self-modifying-code" in ids(c)
    assert c.trace["topic:self-modifying-code"][0].startswith("record patched_ins (strong): ")
    # in scope only where the patched instruction or its writers are
    assert "topic:self-modifying-code" not in ids(ctx("patched_jsr", "r:$081C"))
    # a known player shape is one strong record trigger: enough alone
    site = {0x1000: {"mn": "nop", "mode": "imp"}}
    player = rec(
        "idiom_match", "idiom_match:player:$1000", {"family": "player", "routine": "r:$1000"}
    )
    assert ids(build(routine_view(site, [player]))) == ["topic:sid-music-players"]
    # a byte-fetch routine is a weak sign of a depacker: it needs a second trigger
    fetch = rec("idiom_match", "idiom_match:fetch:$1000", {"family": "fetch", "routine": "r:$1000"})
    assert build(routine_view(site, [fetch])).selection == ()
    elsewhere = rec(
        "idiom_match", "idiom_match:player:$3000", {"family": "player", "routine": "r:$3000"}
    )
    assert build(routine_view(site, [elsewhere])).selection == ()


def test_concept_records_of_the_static_passes_fire() -> None:
    """The record types the static plugins produce today are live triggers, not dormant."""
    assert {"topic:state-machines", "topic:dispatch-tables"} <= set(ids(ctx("table_dispatch_six")))
    assert "topic:sid-music-players" in ids(ctx("shape_player"))
    chain = ctx("irq_chain_two")
    assert not any("irq_chain" in x or "irq_cells" in x for x in chain.trace.get("_dormant", []))
    assert any("[in IRQ]" in line for lines in chain.trace.values() for line in lines)


def test_dormant_triggers_are_listed() -> None:
    c = ctx("kbctx_cia_mask")
    assert (
        "topic:demo-effects: record irq_chain is dormant (no such record in these facts)"
        in c.trace["_dormant"]
    )
    chain = rec("irq_chain", "irq_chain:$1000", {"members": ["$1000"], "schedule": []})
    view = routine_view(
        {
            0x1000: {
                "mn": "sta",
                "mode": "abs",
                "kind": "write",
                "ranges": [["$D016", "$D017"]],
                "roles": [("$D016", "$D017", "vic_register")],
            }
        },
        [chain],
    )
    c = build(view)
    assert not any("irq_chain" in line for line in c.trace.get("_dormant", []))
    assert "write $D016 at $1000 [in IRQ]" in c.trace["c64:D016"]


def test_drive_code_resolves_in_the_1541_space_only() -> None:
    site = {0x0500: {"mn": "sta", "mode": "abs", "kind": "write", "ranges": [["$1C00", "$1C01"]]}}
    region = rec("region", "region:$0500", {"start": "$0500", "end": "$0600", "cpu": "drive"})
    scope = Scope.routine("r:$0500")
    c = build(routine_view(site, [region]), scope=scope)
    assert ids(c) == ["1541:1C00"]
    assert "rc64 kb addr 1541:1C00" in entry(c, "1541:1C00")
    # the same store in C64 code is plain RAM: the drive space is never chosen
    assert build(routine_view(site), scope=scope).selection == ()


def test_inferred_records_say_so() -> None:
    c = ctx("kbctx_banking")
    assert entry(c, "c64-ram:D000-DFFF").splitlines()[0].endswith("(inferred)")


# ---- concept records: command tables, VIC layouts, signatures ----------------------------------

CALL_PLAYER = {0x1000: {"mn": "jsr", "mode": "abs", "kind": "read", "ranges": [["$4003", "$4004"]]}}


def test_a_signature_match_fires_when_the_scope_calls_into_it() -> None:
    sig = rec(
        "signature_match",
        "signature_match:player.x@$4000",
        {"family": "player", "name": "X", "start": "$4000", "end": "$4800", "entries": {}},
    )
    c = build(routine_view(CALL_PLAYER, [sig]))
    assert "topic:sid-music-players" in ids(c)
    why = c.trace["topic:sid-music-players"]
    assert any("record signature_match (strong): signature_match:player.x@$4000" in w for w in why)
    # a packer signature pushes the depacking topic, not the player one
    packer = rec(
        "signature_match",
        "signature_match:packer.y@$4000",
        {"family": "packer", "name": "Y", "start": "$4000", "end": "$4800", "entries": {}},
    )
    assert ids(build(routine_view(CALL_PLAYER, [packer]))) == ["topic:decrunching"]
    # a call outside the range brings nothing in
    far = {0x1000: {"mn": "jsr", "mode": "abs", "kind": "read", "ranges": [["$5000", "$5001"]]}}
    assert build(routine_view(far, [sig])).selection == ()


def test_a_command_table_fires_the_dispatch_topics() -> None:
    site = {0x1000: {"mn": "nop", "mode": "imp"}}
    table = rec("command_table", "command_table:$1000", {"fetch": "$1000", "commands": []})
    got = set(ids(build(routine_view(site, [table]))))
    assert {"topic:dispatch-tables", "topic:state-machines"} <= got


def test_a_bitmap_layout_fires_the_bitmap_topic() -> None:
    """The test KB has no bitmap topic (its core sheet would change); the shipped one is added
    to a copy."""
    root = kbctx.copy_kb()
    shipped = Path(__file__).resolve().parents[2] / "kb" / "topics" / "bitmap-graphics.json"
    shutil.copy(shipped, root / "topics" / "bitmap-graphics.json")
    site = {0x1000: {"mn": "sta", "mode": "abs", "kind": "write", "ranges": [["$D011", "$D012"]]}}
    lay = {"sites": ["$1000"], "bitmap_mode": True, "mcm": False, "ecm": False}
    fact = rec("vic_layout_fact", "vic_layout:$2000", lay)
    view = routine_view(site, [fact])
    got = kb_context.build(view, Scope.routine("r:$1000"), "debug", KB(root))
    assert "topic:bitmap-graphics" in ids(got)
    text = {**lay, "bitmap_mode": False}
    plain = rec("vic_layout_fact", "vic_layout:$2000", text)
    got = kb_context.build(routine_view(site, [plain]), Scope.routine("r:$1000"), "debug", KB(root))
    assert "topic:bitmap-graphics" not in ids(got)


def test_a_concept_record_no_topic_uses_is_dormant() -> None:
    """The test KB has no topic on `vic_layout_fact`: in scope, it is listed, not silent."""
    site = {0x1000: {"mn": "sta", "mode": "abs", "kind": "write", "ranges": [["$D018", "$D019"]]}}
    fact = rec("vic_layout_fact", "vic_layout:$0400", {"sites": ["$1000"], "bitmap_mode": False})
    c = build(routine_view(site, [fact]))
    assert (
        "record vic_layout_fact is dormant (no topic triggers on it): vic_layout:$0400"
        in c.trace["_dormant"]
    )


def test_rom_cards_need_the_rom_banked_in_on_a_program() -> None:
    from kbctx import ctx  # noqa: PLC0415

    got = ids(ctx("kbctx_rom_mixed"))
    assert "c64-ram:A000-BFFF" in got and "c64-ram:E000-FFF9" in got, got
    assert not any(i.startswith("c64:A") or i.startswith("c64:B") for i in got), got
    assert "c64:E000" in got  # the read after `lda #$37 / sta $01`

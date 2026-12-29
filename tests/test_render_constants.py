"""Named constants in the rendered source (constant-names, source-render): where a name comes
from, what stays a number, and the check of every definition and use against the image."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64.ai import names_wanted
from rc64.facts import Facts
from rc64.render import constants
from rc64.render.constant_names import Namer, words
from rc64.render.output import Output
from rc64.render.source import Renderer

pytestmark = needs_kickass


def rendered(r: Ran, semantics: dict[str, Any]) -> tuple[Output, str]:
    f = Facts.load(r.ws).with_semantics(semantics)
    out = Renderer(f).render("t")
    return out, "\n".join(ln for lines in out.files.values() for ln in lines)


def key(r: Ran, name: str) -> str:
    return f"d:${r.sym(name):04X}"


def set_of(r: Ran, name: str) -> str:
    base = f"${r.sym(name):04X}"
    return next(x.id for x in r.of("index_set")
                if any(t["base"] == base for t in x.data["tables"]))  # fmt: skip


def elements(index: str, count: int, **more: Any) -> dict[str, Any]:
    return {"asset": {"elements": {"count": count, "stride": 1, "index": index,
                                   "meaning": "m", **more}}}  # fmt: skip


def test_messages_are_named_from_their_text() -> None:
    src = run("named_constants").main_asm()
    assert ".const MSG_GAME_OVER = 0" in src
    assert "lda #MSG_PRESS_FIRE_WHEN_READY" in src and "lda #MSG_GAME_OVER" in src


def test_the_halves_of_an_address_are_written_from_its_label() -> None:
    r = run("named_constants")
    src = r.main_asm()
    label = Facts.load(r.ws).labels()[r.sym("handler")]
    assert f"lda #<{label}" in src and f"ldx #>{label}" in src


def test_numbers_nothing_names_stay_numbers_and_are_wanted() -> None:
    r = run("named_constants")
    out, src = rendered(r, {})
    assert "ldx #$02" in src and "cpx #$05" in src and "cmp #$40" in src
    assert out.constants is not None
    wanted = {(w["set"], w["value"]) for w in out.constants.wanted}
    assert (set_of(r, "speeds"), 2) in wanted and (set_of(r, "pairs"), 3) in wanted
    assert not any(w["value"] == 0x40 for w in out.constants.wanted)


def test_the_data_pass_names_entries_and_the_count() -> None:
    r = run("named_constants")
    sem = {key(r, "speeds"): elements("ball (0-4)", 5, entries=[{"value": 2, "name": "BALL_SLOW"}])}
    _out, src = rendered(r, sem)
    assert ".const BALL_SLOW = 2" in src and "ldx #BALL_SLOW" in src
    assert ".const BALL_COUNT = 5" in src and "cpx #BALL_COUNT" in src


def test_the_words_of_an_index_name_its_entries() -> None:
    r = run("named_constants")
    said = "ball (0 red, 1 blue, 2 green, 3 white, 4 grey)"
    _out, src = rendered(r, {key(r, "speeds"): elements(said, 5)})
    assert "ldx #BALL_GREEN" in src
    # a guess, or a list that does not cover the entries, names nothing
    for text in (
        "ball (0 red, 1 blue, 2 probably green, 3 white, 4 grey)",
        "ball (0 red, 2 green)",
    ):
        _out, src = rendered(r, {key(r, "speeds"): elements(text, 5)})
        assert "ldx #$02" in src


def machine(r: Ran, *names: str) -> dict[str, Any]:
    (m,) = r.of("state_machine")
    states = [{"value": i + 1, "name": n} for i, n in enumerate(names)]
    return {"_program": {"architecture": {"state_machines": [
        {"machine": m.id, "name": "game_phase", "states": states}]}}}  # fmt: skip


def test_the_architects_states() -> None:
    r = run("named_constants")
    _out, src = rendered(r, machine(r, "PHASE_ONE_UP", "PHASE_BATTLE"))
    assert "// the values of game phase" in src
    assert src.count("#PHASE_BATTLE") == 2 and src.count("#PHASE_ONE_UP") == 2


def test_a_persons_word_wins_and_one_for_no_entry_is_reported() -> None:
    r = run("named_constants")
    sem = machine(r, "PHASE_ONE_UP", "PHASE_BATTLE")
    (m,) = [x.id for x in r.of("index_set") if x.data.get("machines")]
    sem["_constants"] = {
        "PHASE_FIGHT": {"set": m, "value": 2},
        "ICON_GOLEM": {"set": "index_set:table:$BD00:1", "value": 5},
    }
    out, src = rendered(r, sem)
    assert "#PHASE_FIGHT" in src and "PHASE_BATTLE" not in src
    assert out.constants is not None and out.constants.unused == ["ICON_GOLEM"]


def test_a_name_that_is_taken_or_said_twice_names_nothing() -> None:
    r = run("named_constants")
    # COLOR_RAM-like names of the KB, and one name for two entries
    twice = [{"value": 2, "name": "BALL_SLOW"}, {"value": 3, "name": "BALL_SLOW"}]
    _out, src = rendered(r, {key(r, "speeds"): elements("ball", 5, entries=twice)})
    assert "BALL_SLOW" not in src
    label = "LIGHT_RED"  # (KickAssembler's own)
    _out, src = rendered(
        r, {key(r, "speeds"): elements("ball", 5, entries=[{"value": 2, "name": label}])}
    )
    assert label not in src


def test_a_use_that_gives_another_byte_stops_the_render() -> None:
    c = constants.Constants(at={0x1000: "TUNE_END"}, values={"TUNE_END": 0xFF})
    assert c.operand(0x1000, 0xFF) == "TUNE_END"
    with pytest.raises(constants.ConstantError, match=r"\$1000.*\$FE.*TUNE_END"):
        c.operand(0x1000, 0xFE)


def test_command_bytes_in_a_row() -> None:
    c = constants.Constants(data={0x1002: "TUNE_REST"}, values={"TUNE_REST": 0xFE})
    mem = {0x1000: 0x0C, 0x1001: 0x18, 0x1002: 0xFE, 0x1003: 4}
    row = c.row(".byte $0C,$18,$FE,$04", 0x1000, 0x1004, mem.__getitem__)
    assert row == ".byte $0C,$18,TUNE_REST,$04"
    mem[0x1002] = 0xFD
    with pytest.raises(constants.ConstantError):
        c.row(".byte $0C,$18,$FD,$04", 0x1000, 0x1004, mem.__getitem__)


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("THE FLOW OF TIME IS REVERSED", "FLOW OF TIME REVERSED"),
        ("IT IS A STALEMATE", "STALEMATE"),
        ("WHICH ICON WILL YOU HEAL?", "WHICH ICON WILL YOU HEAL"),
        ("GOLEM (GROUND 3)", "GOLEM"),
        ("ALAS, MASTER, THERE IS NO OPENING IN THE CHARMED SQUARE", "ALAS MASTER THERE NO OPENING"),
    ],
)
def test_words_of_a_message(text: str, want: str) -> None:
    assert " ".join(words(text)) == want


def test_a_format_value_is_named_only_from_a_plain_short_meaning() -> None:
    say = Namer._phrase
    assert say(["TUNE"], "end of the tune: stop") == "TUNE_END"
    assert say(["TUNE"], "set the note duration") == "TUNE_SET_NOTE_DURATION"
    assert say(["PATTERN"], "rest for one row (hypothesis)") == ""
    assert say(["TRACK"], "jump to the track position in the next byte") == ""


def test_names_an_answer_may_not_give() -> None:
    def faults(entries: Any) -> list[str]:
        return [w for _f, w in names_wanted.faults({"elements": {"entries": entries}}, {})]

    assert faults([{"value": 3, "name": "EFFECT_EXPLOSION"}]) == []
    assert "upper snake" in faults([{"value": 3, "name": "explosion"}])[0]
    assert "says the value again" in faults([{"value": 5, "name": "CONST_05"}])[0]
    assert "0 to 255" in faults([{"value": 300, "name": "EFFECT_BIG_ONE"}])[0]
    two = [{"value": 1, "name": "EFFECT_SHOT"}, {"value": 2, "name": "EFFECT_SHOT"}]
    assert "names two values" in faults(two)[0]
    rest = {"format": {"values": [{"value": "$FE", "meaning": "rest", "name": "tune_rest"}]}}
    assert len(names_wanted.faults(rest, {})) == 1


def test_a_base_below_its_table_by_the_index_s_top_bit() -> None:
    r = run("index_top_bit")
    assert r.gate == "PASS"
    label = Facts.load(r.ws).labels()[r.sym("colours")]
    assert f"lda {label} - $80,y" in r.main_asm()


def test_the_partner_of_a_base_below_its_table() -> None:
    r = run("index_top_bit_pair")
    assert r.gate == "PASS"
    names = Facts.load(r.ws).labels()
    colours, shades = names[r.sym("colours")], names[r.sym("shades")]
    text = r.main_asm()
    assert text.count(f"lda {colours} - $80,y") == 1
    # the same index value takes the partner along; a new index value does not
    assert text.count(f"lda {shades} - $80,y") == 1


def test_a_format_names_its_commands_in_code_and_data() -> None:
    r = run("int_pattern_player")
    (t,) = r.of("command_table")
    values = [
        {"value": "$FF", "meaning": "end of the tune: stop"},
        {"value": "$FE", "meaning": "end of the pattern"},
    ]
    sem = {"_formats": {"tune_command": {"values": values, "cites": [t.id]}}}
    _out, src = rendered(r, sem)
    assert ".const TUNE_END_OF_PATTERN = $FE" in src and "cmp #TUNE_END" in src
    assert any(".byte" in ln and "TUNE_END_OF_PATTERN" in ln for ln in src.splitlines())


def test_sprite_pointers_from_the_frame_s_label() -> None:
    r = run("sprite_frame_values")
    f = Facts.load(r.ws)
    c = constants.build(f, f.labels(), {r.sym("ship"): "spr__ship"})
    exprs = {name: expr for _what, defs in c.blocks for name, expr, _v in defs}
    assert exprs == {"SHIP_FRAME": "(spr__ship & $3FFF) / 64", "BLANK_SPRITE_FRAME": "129"}
    assert sorted(c.at.values()) == ["BLANK_SPRITE_FRAME", "SHIP_FRAME"]


def test_a_frame_drawn_at_run_time_and_a_cleared_pointer_are_not_blank() -> None:
    r = run("sprite_frame_drawn")
    assert {x.data["frame"] for x in r.of("sprite_frame_use")} == {"$0000", "$2000"}
    f = Facts.load(r.ws)
    assert not constants.build(f, f.labels(), {}).at


def test_a_frame_in_a_module_is_named_with_its_module() -> None:
    r = run("sprite_frame_values")
    f = Facts.load(r.ws)
    ship = r.sym("ship")
    c = constants.build(f, f.labels(), {ship: "spr__ship"}, {ship: "gfx.spr__ship"})
    assert ".const SHIP_FRAME = (gfx.spr__ship & $3FFF) / 64" in c.lines()  # (and evaluated)


def test_messages_stored_one_after_the_other_end_where_the_next_begins() -> None:
    r = run("named_constants")
    f = Facts.load(r.ws)
    n = Namer(f, f.labels())
    mem = dict(enumerate(b"START\x00STAGE\x00", 0x3000))
    n.read = lambda a: mem.get(a, 0) if a >= 0x3000 else 0  # type: ignore[assignment]
    n.texts = [
        (0x3000, 0x300C, {"terminator": "none", "encoding": "petscii_upper", "text": "?"})
    ]  # fmt: skip
    assert n._text(0x3000, {0x3005, 0x3006}) == "START"
    # an address outside every string, with no marked last character near, is no text
    assert n._text(0x4000, set()) is None


def test_a_lone_zero_for_the_sid_names_no_voice() -> None:
    r = run("named_constants")
    f = Facts.load(r.ws)
    (x, *_rest) = f.of("index_set")
    for value, want in ((0, {}), (7, {0: "SID_VOICE_1", 7: "SID_VOICE_2", 14: "SID_VOICE_3"})):
        m = {"site": "$0801", "value": value, "how": "direct"}
        rec = dataclasses.replace(x, data={"tables": [], "sid_voice": True, "members": [m]})
        assert Namer(f, f.labels()).named(rec).names == want

"""What the KB names is written by its name (run-hardening 5a.3): the CPU port, a vector's second
byte, a ROM entry and a call past its start; a decoded register write is said as prose."""

from __future__ import annotations

from conftest import needs_kickass
from programs import run
from rc64.render.comments import write_notes
from rc64.render.prose import chip_names

pytestmark = needs_kickass


def _code() -> list[str]:
    r = run("kb_names")
    assert r.gate == "PASS"
    return [ln.strip() for ln in r.main_asm().splitlines()]


def test_ports_vectors_and_rom_entries_have_their_kb_name() -> None:
    code = _code()
    ops = [ln.split("//")[0].strip() for ln in code]
    assert "sta R6510" in ops and "sta CINV" in ops and "sta CINV_hi" in ops
    assert "jsr copy_basic_vectors_to_ram" in ops and "jsr CLEAR+2" in ops
    assert "jsr reset_text_pointer_to_start_of_program" in ops and "jmp NEWSTT" in ops
    for name, at in (("R6510", "$01"), ("CINV_hi", "$0315"), ("CLEAR", "$A65E"),
                     ("copy_basic_vectors_to_ram", "$E453")):  # fmt: skip
        assert sum(ln.startswith(f".label {name} = {at} ") for ln in code) == 1, name
    assert not any("$E453" in o or "$A660" in o for o in ops if not o.startswith(".label"))


def test_register_writes_are_prose() -> None:
    text = "\n".join(_code())
    assert "// timer A latch high byte set to $00\n" in text + "\n"
    assert "// timer A latch low byte set to $FE\n" in text + "\n"
    # (the `lda #$00` above says it, also for the next store; not where a branch comes in)
    assert text.count("// set to $00") == 1 and "lda #YELLOW\n" in text + "\n"
    assert "to latch (" not in text and "EXTCOL = $07" not in text


def test_an_analysts_chip_number_is_said_by_name() -> None:
    chips = {0xD011: "SCROLY", 0xD012: "RASTER", 0xD800: "COLRAM"}
    for text, want in (
        ("$D012/$D011: raster compare", "RASTER/SCROLY: raster compare"),
        ("set by SCROLY ($D011) and ($D012)", "set by SCROLY and (RASTER)"),
        ("RAM at $D000-$D3FF, $D8000 and $C011", "RAM at $D000-$D3FF, $D8000 and $C011"),
    ):
        assert chip_names(text, chips) == want


def test_write_notes() -> None:
    assert write_notes(["SP0X = $00: S0X $00"], "SP0X") == ["set to $00"]
    assert write_notes(["SP0X = $00: S0X $00", "SP0Y = $00: S0Y $00"], "SP0X") == ["set to $00"]
    assert write_notes(["SP0COL = $01: white", "SP1COL = $02: red"], "SP0COL") == [
        "white", "SP1COL red"]  # fmt: skip
    assert write_notes(["EXTCOL = $06: blue"], "data__colour") == ["EXTCOL blue"]
    assert write_notes(["VICIRQ: acknowledge the pending flags it read"], "VICIRQ") == [
        "acknowledge the pending flags it read"]  # fmt: skip
    assert write_notes(["SCROLY = %0.......: RST8 0, ECM, DEN, YSCROLL unknown"], "SCROLY") == [
        "RST8 0 (the other bits are not known)"]  # fmt: skip


def test_an_index_the_analysis_could_not_bound_has_no_note() -> None:
    r = run("open_index")
    assert r.gate == "PASS"
    assert any("bound unknown" in str(n.data["text"]) for n in r.of("note"))  # (the packet's)
    assert "bound unknown" not in r.main_asm()

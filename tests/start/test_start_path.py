"""The path from power-on and the free rule, on the small releases
of `releases.py`. No model, no emulator."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent / "trace")]
import releases as R  # noqa: E402
from emulator_trap import no_emulator  # noqa: E402, F401
from releases import quick  # noqa: E402, F401

from conftest import needs_kickass  # noqa: E402
from disk_writer import F, image  # noqa: E402
from rc64.start import proof, rule, trail  # noqa: E402
from rc64.start.drive import NeedsDrive  # noqa: E402
from rc64.start.path import Disk, Route  # noqa: E402

pytestmark = needs_kickass


def press(*keys: str) -> dict[str, Any]:
    return {"do": "press", "keys": list(keys)}


def route(data: bytes, answers: list[dict[str, Any]] | None = None, **kw: Any) -> Route:
    r = Route(data, "prg", **kw)
    r.follow(answers or [])
    return r


@pytest.fixture(scope="module")
def full() -> Route:
    return route(R.release(True, True), [press("space"), press("n"), press("joy2:fire")])


@pytest.mark.parametrize("name", ["clean", "own_page"])
def test_a_program_with_nothing_in_front_is_clean(name: str) -> None:
    r = route(R.plain(name))
    got = rule.decide(r)
    assert got["rule"] == "clean" and got["start"] is None, got["reasons"]


def test_one_and_two_decrunchers_are_passed_without_a_question() -> None:
    for data, least in ((R.packed(R.game()[0], R.GAME), 1), (R.chain(), 2)):
        r = route(data)
        got = rule.decide(r)
        pick, _seen = rule.earliest(r)
        assert got["rule"] == "decrunchers", got
        assert pick is not None and pick.dst == R.GAME and pick.step == got["start"]
        assert r.m is not None
        assert sum(c.kind == "written" for c in r.m.handovers()) >= least


def test_an_added_part_is_a_question_for_the_model() -> None:
    r = route(R.release())
    got = rule.decide(r)
    assert got["rule"] == "ask" and "crack" in " ".join(got["reasons"]).lower()
    one = r.rests[0]
    assert one["why"] == "input" and one["wants"] == ["space"]
    assert "CRACKED BY THE EXAMPLE CREW" in one["text"]
    assert any("GREETINGS TO EVERYBODY" in t["text"] for t in one["texts_read"])


def test_the_path_through_every_added_part(full: Route) -> None:
    assert full.rests[0]["wants"] == ["space"] and set(full.rests[1]["wants"]) == {"y", "n"}
    assert full.rests[2]["wants"] == ["joy2:fire"]
    assert "STONE GARDEN" in full.rests[3]["text"][0]
    ends = [h["to"] for h in full.handovers()]
    assert ends[-2:] == ["$0100", "$2000"]


def test_the_path_is_the_same_twice_and_from_a_saved_state(tmp_path: Path) -> None:
    data = R.release()
    a = route(data, [press("space")], out=tmp_path / "a")
    b = Route(data, "prg", out=tmp_path / "b")
    b.follow([])
    c = Route(data, "prg", out=tmp_path / "b")  # goes on from the state saved at s1
    c.follow([press("space")])
    assert a.to_json() == c.to_json()
    for n in (1, 2):
        name = f"rest-{n}.png"
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()


def test_a_resumed_path_puts_its_own_pictures_back(tmp_path: Path) -> None:
    r = route(R.release(), out=tmp_path)
    own = (tmp_path / "rest-1.png").read_bytes()
    (tmp_path / "rest-1.png").write_bytes(b"another path's")
    Route(r.data, "prg", out=tmp_path).follow([])
    assert (tmp_path / "rest-1.png").read_bytes() == own


def test_an_input_ends_with_the_stage_it_was_given_for() -> None:
    """FIRE is due when the game has taken over: it does not start it."""
    r = route(R.release(True), [press("space"), press("n", "joy2:fire")])
    assert r.unused == {"s2": ["joy2:fire"]}
    assert "PRESS FIRE TO START" in " ".join(r.rests[-1]["text"])
    assert r.m is not None and r.m.ram[0xC6] == 0
    assert r.to_json()["unused"] == r.unused


ASKS = """
.encoding "screencode_upper"
BasicUpstart2(start)
start:  sei
        lda #$7f
        sta $dc0d
        cli
        ldy #0
        jsr print
        .text "ONE Y OR N"
        .byte 0
        jsr ask
        jsr print
        .text "TWO Y OR N"
        .byte 0
last:   lda $dc01
        and #$10
        bne last
        inc $d020
        jmp *
ask:    lda $dc01
        and #$10
        bne ask
up:     lda $dc01
        and #$10
        beq up
        rts
print:  pla
        sta $fb
        pla
        sta $fc
more:   inc $fb
        bne !+
        inc $fc
!:      ldx #0
        lda ($fb,x)
        beq done
        jsr put
        jmp more
put:    sta $0400,y
        iny
        rts
done:   lda $fc
        pha
        lda $fb
        pha
        rts
"""


def test_a_return_past_the_text_behind_a_jsr_is_no_hand_over() -> None:
    r = route(R._build("asks", ASKS, {})[0], [press("space")])
    assert "ONE Y OR NTWO Y OR N" in r.rests[1]["text"][0]
    assert [h["how"] for h in r.handovers()] == ["jmp_ind"] and not r.unused


def reset_release() -> tuple[bytes, int]:
    """The game with a cartridge signature at $8000, entered by a reset: nothing is unpacked."""
    prg, _sym = R.game()
    text = f"""
BasicUpstart2(start)
start:  jmp ($0801 + go - $0801)
go:     .word $fce2
        * = ${R.GAME:04X}
        .import binary "payload.bin"
        * = $8000
        .word ${R.GAME:04X}, ${R.GAME:04X}
        .byte $c3, $c2, $cd, $38, $30
"""
    return R._build("reset", text, {"payload.bin": prg[2:]})[0], R.GAME


def test_a_program_entered_by_the_kernals_reset_starts_there() -> None:
    data, entry = reset_release()
    r = route(data)
    got = rule.decide(r)
    pick, _seen = rule.earliest(r)
    assert got["rule"] == "decrunchers" and "cartridge signature" in got["reasons"][0]
    assert pick is not None and pick.dst == entry and pick.src == rule.AUTOSTART
    left = trail.leftover(start(r))
    # (the launcher, and neither the signature nor bytes the ROM happened to read)
    assert left and all(b <= 0x0900 for _a, b in left)


# ---- the start, what was changed, the memory left -----------------------------------------------


def start(r: Route, dst: int = R.GAME) -> trail.Start:
    assert r.m is not None
    c = [c for c in r.m.handovers() if c.dst == dst][-1]
    return trail.begin(r, dst, c.step)


def test_the_original_game_is_told_from_the_trained_one(full: Route) -> None:
    hit = R.game()[1]["hit"]
    s = start(full)
    left = trail.leftover(s)
    assert s.at.ram[hit] == 0xC6 and trail.pokes(s, left) == []
    other = trail.opposite(full, s, "s2", ["y"], R.GAME)
    assert other["reached"]
    assert [d["addr"] for d in other["differs"]] == [f"${hit:04X}"]
    assert (other["differs"][0]["given"], other["differs"][0]["opposite"]) == ("$C6", "$A5")

    yes = route(full.data, [press("space"), press("y"), press("joy2:fire")])
    t = start(yes)
    got = trail.pokes(t, trail.leftover(t))
    assert [(p["addr"], p["before"], p["after"]) for p in got] == [(f"${hit:04X}", "$C6", "$A5")]


def test_the_memory_left_behind_is_the_earlier_stages_only(full: Route) -> None:
    prg, _sym = R.game()
    s = start(full)
    left = trail.leftover(s)
    game = range(R.GAME, R.GAME + len(prg) - 2)
    assert left and not any(a < game.stop and b > game.start for a, b in left)
    assert any(a <= 0x0900 < b for a, b in left)


def test_the_proof_holds_for_the_start_and_not_for_a_broken_machine(full: Route) -> None:
    s = start(full)
    got, drop = proof.prove(full, s, trail.leftover(s))
    assert got["ok"] and drop and got["rests"][0]["picture"] >= 0.97
    s.at.ram[R.GAME] = 0x02  # (a jam)
    bad, drop = proof.prove(full, s, [])
    assert not bad["ok"] and not drop and "stopped" in bad["why"]


PAGE = """
#import "lib.inc"
* = $1f00
page:   ClearScreen(1)
        Print(2, 2, words, 11)
wait:   lda $dc01
        and #$10
        bne wait
        inc choice
        lda choice
        sta $d020
        jmp $2000
words:  .text "PRESS SPACE"
        .fill 12, $55
choice: .byte 0
        .fill 40, $aa
        * = $2000
        .import binary "payload.bin"
"""


def test_a_stages_own_variable_is_no_change_to_the_program() -> None:
    """Written, read back and lying a few unused bytes behind that stage's code."""
    prg, _sym = R.game()
    both, sym = R._build("page", PAGE, {"payload.bin": prg[2:]})
    r = route(R.packed(both, 0x1F00), [press("space")])
    s = start(r)
    left = trail.leftover(s)
    assert s.at.ram[sym["choice"]] == 1
    assert any(a <= sym["choice"] < b for a, b in left)
    assert not any(a < R.GAME + 0x100 and b > R.GAME for a, b in left)
    assert trail.pokes(s, left) == []


MOVES = """
#import "lib.inc"
* = $1e00
page:   ClearScreen(1)
        Print(2, 2, words, 11)
wait:   lda $dc01
        and #$08
        beq other
        lda $dc01
        and #$10
        bne wait
        jmp mover
other:  inc $d020
        lda #<words
        jmp wait
words:  .text "PRESS SPACE"
mover:  ldx #0
!:      lda low,x
        sta $0340,x
        inx
        cpx #low_end - low
        bne !-
        jmp $0340
low:
.pseudopc $0340 {
        lda #5
        sta $d020
        jmp $2000
}
low_end:
        * = $2000
        .import binary "payload.bin"
"""


def test_a_stage_that_only_moves_the_program_is_not_its_start() -> None:
    prg, _sym = R.game()
    both, sym = R._build("moves", MOVES, {"payload.bin": prg[2:]})
    r = route(R.packed(both, 0x1E00), [press("space")])
    assert r.m is not None
    got = {c.dst: c for c in r.m.handovers()}
    assert rule.in_place(r.m, got[sym["mover"]], r.m.steps) is got[0x0340]
    assert rule.in_place(r.m, got[0x0340], r.m.steps) is got[0x0340]
    # the branch nobody took (RUN/STOP, F7) is the page's code all the same
    s = start(r, 0x0340)
    left = trail.leftover(s)
    assert s.at.first[sym["other"]] == 0
    assert any(a <= sym["other"] < b for a, b in left)


ASKED = """
BasicUpstart2(page)
page:   lda #0
        sta flag
ask:    jsr $ffe4
        cmp #$4e
        beq go
        cmp #$59
        bne ask
        inc flag
go:     ldx #0
!:      lda low,x
        sta $0340,x
        inx
        cpx #low_end - low
        bne !-
        lda flag
        beq run
        lda #6
        sta $0341
run:    jmp $0340
flag:   .byte 0
low:
.pseudopc $0340 {
        lda #5
        sta $d020
        jmp *
}
low_end:
"""


def test_the_other_answers_change_is_seen_in_low_memory_too() -> None:
    r = route(R._build("asked", ASKED, {})[0], [press("n")])
    got = trail.opposite(r, start(r, 0x0340), "s1", ["y"], 0x0340)
    assert got["reached"]
    assert {"addr": "$0341", "given": "$05", "opposite": "$06"} in got["differs"]


def test_neighbouring_differences_are_told_as_one() -> None:
    from rc64.start.write import _runs  # noqa: PLC0415

    rows = [{"addr": f"${a:04X}", "given": "$01", "opposite": "$02"} for a in (0x10, 0x11, 0x20)]
    assert _runs(rows) == [("$0010", "$0011", "01 01", "02 02"), ("$0020", "$0020", "01", "02")]


# ---- the virtual drive --------------------------------------------------------------------------

LOADER = """
.encoding "petscii_upper"
BasicUpstart2(start)
start:  lda #1
        ldx #8
        ldy #1
        jsr $ffba
        lda #4
        ldx #<name
        ldy #>name
        jsr $ffbd
        lda #0
        jsr $ffd5
        bcs *
        jmp $2000
name:   .text "GAME"
"""
OWN = """
.encoding "petscii_upper"
BasicUpstart2(start)
start:  lda #15
        ldx #8
        ldy #15
        jsr $ffba
        lda #6
        ldx #<name
        ldy #>name
        jsr $ffbd
        jsr $ffc0
        jmp *
name:   .text "M-W"
        .byte 0, 5, 1
"""


def loader(text: str = LOADER) -> bytes:
    return R._build("loader", text, {})[0]


def test_a_second_file_loads_from_the_virtual_drive() -> None:
    box = Disk(image([F("BOOT", loader()), F("GAME", R.game()[0])]))
    r = route(loader(), box=box)
    assert r.stop is None and r.to_json()["files"] == ["game"]
    assert "STONE GARDEN" in r.rests[0]["text"][0]
    pick, _seen = rule.earliest(r)
    assert pick is not None and pick.dst == R.GAME


def test_a_loader_of_its_own_needs_the_real_drive() -> None:
    r = route(loader(OWN), box=Disk(image([F("BOOT", loader(OWN))])))
    assert r.stop is not None and r.stop["reason"] == "needs_drive"
    assert "M-W" in r.stop["detail"]
    assert issubclass(NeedsDrive, Exception)


# ---- found on real releases ---------------------------------------------------------------------


def test_the_same_text_in_another_picture_is_no_proof() -> None:
    assert proof._same(0.98, 0.0) and proof._same(0.85, 1.0)
    assert not proof._same(0.52, 1.0) and not proof._same(0.9, 0.5)


def test_a_variable_among_the_earlier_stages_code_goes_with_it() -> None:
    from types import SimpleNamespace  # noqa: PLC0415

    size = 0x10000
    by, first, need = [0] * size, [0] * size, bytearray(size)
    first[0x4000] = first[0x4010] = first[0x5000] = 1
    by[0x4182] = 0x4000  # a counter of the stage at $4000
    for a in range(0x8000, 0x8100):
        by[a] = 0x4010  # its copier's work: the program
    by[0x8BFB], need[0x8BFB] = 0x4000, 1  # a patch in code the program runs
    by[0x9000], need[0x5000] = 0x5000, 1  # written by the program itself
    m = SimpleNamespace(by=by, first=first)
    assert trail._own(m, need) == {0x4182}  # type: ignore[arg-type]

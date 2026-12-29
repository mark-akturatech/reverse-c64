"""The `known_algorithms` finish pass, its catalogue and the algorithm shape.
Each program under `tests/data/programs/algorithms/` is one KB snippet's code in a small
KickAssembler harness (its header names the ref); the near misses say what was changed."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_build_scripts, needs_kickass
from programs import Ran, run
from rc64 import kbdata
from rc64.analyze.finish.algorithms import shape
from rc64.analyze.finish.algorithms.view import RoutineView
from rc64.analyze.util import hx, parse_hex

ROOT = Path(__file__).resolve().parents[2]

# program -> (algorithms it holds, the KB snippet its code is)
PROGRAMS: dict[str, tuple[set[str], str]] = {
    "mul_shift_add": ({"multiply_8x8"}, "maths/shift-and-add-8x8-to-16-bit-multiply"),
    "mul_sentinel": ({"multiply_8x8"}, "maths/8x8-unsigned-multiply-with-sentinel-bit-counter"),
    "mul_quarter_square": (
        {"multiply_8x8"},
        "optimisation/signed-8x8-multiply-with-a-table-of-quarter-squares",
    ),
    "mul16": ({"multiply_16"}, "6502-instructions/16x16-to-32-bit-shift-and-add-multiply-2"),
    "div8": ({"divide"}, "maths/8-bit-shift-and-subtract-division"),
    "div16": ({"divide"}, "6502-instructions/16-bit-unsigned-shift-subtract-division"),
    "prng_lfsr16": ({"prng"}, "random-numbers/16-bit-galois-lfsr-random-generator"),
    "prng_lfsr8": ({"prng"}, "random-numbers/8-bit-galois-lfsr-pseudo-random-generator"),
    "prng_xorshift": ({"prng"}, "random-numbers/16-bit-xorshift-random-generator"),
    "prng_shift_taps": ({"prng"}, "random-numbers/16-bit-shift-register-pseudo-random-step"),
    "prng_mul_add": ({"prng"}, "random-numbers/16-bit-pseudo-random-generator-via-multiply-add"),
    "prng_sid": ({"prng"}, "sid-random/random-value-from-sid-voice-3-noise"),
    "bcd_score": ({"bcd_add"}, "maths/score-addition-in-decimal-mode"),
    "bcd_screen_digits": ({"bcd_add"}, "text-output/decimal-score-held-as-screen-characters"),
    "checksum_eor": ({"checksum"}, "1541-internals/block-checksum-by-eor"),
    "hex_chrout": (
        {"hex_print"},
        "text-output/print-a-16-bit-value-as-four-hex-digits-via-chrout",
    ),
    "hex_table": (
        {"hex_print"},
        "text-output/byte-to-hex-digits-written-into-memory-via-a-lookup-table",
    ),
    "dec_subtract": (
        {"decimal_print"},
        "maths/convert-a-to-decimal-digits-by-repeated-subtraction",
    ),
    "dec_divide10": (
        {"decimal_print"},
        "text-output/convert-16-bit-value-to-five-decimal-digits-by-repeated-divi",
    ),
    "dec_doubling": ({"decimal_print"}, "maths/8-bit-binary-to-bcd-by-doubling-in-decimal-mode"),
    "joy_flags": (
        {"joystick_decode"},
        "joystick/read-joystick-port-2-into-direction-and-fire-flags",
    ),
    "joy_shift": (
        {"joystick_decode"},
        "joystick/joystick-direction-and-fire-test-by-shifting-dc00",
    ),
    "joy_table": ({"joystick_decode"}, "joystick/joystick-read-through-offset-lookup-tables"),
    "kbd_table": (
        {"keyboard_scan"},
        "keyboard-matrix/scan-the-whole-keyboard-matrix-into-an-8-byte-table",
    ),
    "kbd_kernal": ({"keyboard_scan"}, "keyboard-matrix/keyboard-matrix-scan-loop"),
    "kbd_unrolled": (
        {"keyboard_scan"},
        "keyboard-matrix/unrolled-full-keyboard-matrix-scan-into-zero-page",
    ),
    "kbd_minikey": ({"keyboard_scan"}, "keyboard-matrix/scan-the-keyboard-matrix-for-a-single-key"),
    "sort_bubble": ({"sprite_sort"}, "sprite-multiplexing/index-list-bubble-sort-of-sprites-by-y"),
    "sort_bubble_nosprite": (
        {"sprite_sort"},
        "sprite-multiplexing/index-list-bubble-sort-of-sprites-by-y",
    ),
    "sort_insert": ({"sprite_sort"}, "sorting/insertion-sort-of-sprite-order-by-y"),
    "sort_insert_nosprite": ({"sprite_sort"}, "sorting/insertion-sort-of-sprite-order-by-y"),
    "sort_restart": ({"sprite_sort"}, "sorting/sprite-order-sort-with-restart-index"),
    "sort_restart_nosprite": ({"sprite_sort"}, "sorting/sprite-order-sort-with-restart-index"),
    "line_x": ({"line_draw"}, "line-drawing/line-drawing-along-x-with-an-error-accumulator"),
    "line_patched": (
        {"line_draw"},
        "line-drawing/bresenham-inner-loop-with-patched-inx-dex-and-iny-dey",
    ),
    "circle": (
        {"circle_draw"},
        "bitmap-graphics/integer-circle-octant-loop-with-an-error-accumulator",
    ),
}
NEAR_MISSES = (
    "mul_by_ten", "prng_lfsr16_crossed", "bcd_score_binary", "shift_chars",
    "joy_fire", "kbd_single", "plot_loop",
)  # fmt: skip


def _run(name: str) -> Ran:
    r = run(f"algorithms/{name}")
    assert r.gate == "PASS"
    return r


def _matches(r: Ran, algorithm: str | None = None) -> list[dict[str, Any]]:
    return [
        m.data
        for m in r.of("algorithm_match")
        if algorithm is None or m.data["algorithm"] == algorithm
    ]


def _role(m: dict[str, Any], side: str, role: str) -> dict[str, Any]:
    (x,) = [x for x in m["inputs" if side == "in" else "outputs"] if x["role"] == role]
    return dict(x["place"])


def _cells(r: Ran, *names: str) -> list[str]:
    return [hx(r.sym(n)) for n in names]


# ---- the shape -----------------------------------------------------------------------------


def test_a_monitor_listing_reads_like_source() -> None:
    mon = """0B14   48         PHA
0B16   20 1A 0B   JSR $0B1A   ; display
0B1A   4A         LSR
0B1B   90 02      BCC $0B1F
0B1D   69 06      ADC #$06
0B1F   4C D2 FF   JMP $FFD2"""
    src = """go:  pha
     jsr one     // display
one: lsr
     bcc !+
     adc #6
!:   jmp $ffd2"""
    assert shape.from_text(mon) == shape.from_text(src)
    assert shape.from_text(src) == [
        ["pha imp", "jsr m @+1", "lsr acc", "bcc rel @+2", "adc imm #06", "jmp m *"]
    ]


def test_gaps_split_a_snippet_and_bad_lines_are_refused() -> None:
    segs = shape.from_text("lda #0\n...\nsta $d020\ndata: .byte 1\nrts")
    assert segs == [["lda imm #00"], ["sta m *"], ["rts imp"]]
    with pytest.raises(shape.ShapeError, match="unknown mnemonic"):
        shape.from_text("  lda #0\n  frob $10")
    with pytest.raises(shape.ShapeError, match="cannot be read"):
        shape.from_text("  lda ($10,y),z")


def test_segments_match_in_order_with_gaps() -> None:
    lines = ["lda imm #00", "tay imp", "nop imp", "sta m @+3", "rts imp"]
    assert shape.find([["lda imm #?"], ["sta m *"]], lines) == [(0, 4)]
    assert shape.find([["sta m *"], ["lda imm #?"]], lines) == []


# ---- the catalogue -------------------------------------------------------------------------


def _builder() -> Any:
    path = ROOT / "dev" / "kb_build" / "algorithms.py"
    spec = importlib.util.spec_from_file_location("kb_algorithms", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@needs_build_scripts
def test_the_table_is_built_from_the_snippets() -> None:
    table = kbdata.table("algorithms")
    assert table == json.loads(json.dumps(_builder().build()))
    mul = next(a for a in table["algorithms"] if a["algorithm"] == "multiply_8x8")
    s = next(x for x in mul["snippets"] if x["ref"] == "maths/shift-and-add-8x8-to-16-bit-multiply")
    assert s["segments"][0][:2] == ["lda imm #00", "tay imp"]
    assert s["hash"] == shape.shape_hash(line for seg in s["segments"] for line in seg)


@needs_build_scripts
def test_the_build_refuses(tmp_path: Path) -> None:
    b = _builder()
    topics = tmp_path / "topics"
    topics.mkdir()
    (topics / "t.json").write_text(
        json.dumps({"id": "t", "snippets": [{"id": "bad", "code": "  frob #1"}]})
    )

    def build(entries: list[dict[str, Any]]) -> Any:
        p = tmp_path / "in.json"
        p.write_text(json.dumps({"about": "", "algorithms": entries}))
        return b.build(p, topics)

    with pytest.raises(b.BuildError, match="divide: no snippet"):
        build([{"algorithm": "divide", "family": "maths", "snippets": []}])
    with pytest.raises(b.BuildError, match="t/none: not in the KB"):
        build([{"algorithm": "divide", "family": "maths", "snippets": ["t/none"]}])
    with pytest.raises(b.BuildError, match="unknown mnemonic frob"):
        build([{"algorithm": "divide", "family": "maths", "snippets": ["t/bad"]}])


@needs_kickass
@pytest.mark.parametrize("name", sorted(PROGRAMS))
def test_each_program_holds_its_snippets_shape(name: str) -> None:
    r = _run(name)
    ref = PROGRAMS[name][1]
    (entry,) = [
        s
        for a in kbdata.table("algorithms")["algorithms"]
        for s in a["snippets"]
        if s["ref"] == ref
    ]
    seq = sorted((i.data for i in r.of("ins")), key=lambda d: parse_hex(d["addr"]))
    assert shape.find(entry["segments"], shape.from_ins(seq)), name
    assert any(ref in m["shape"]["references"] for m in _matches(r)), name


# ---- the pass ------------------------------------------------------------------------------


@needs_kickass
@pytest.mark.parametrize("name", sorted(PROGRAMS) + list(NEAR_MISSES))
def test_each_program_matches_its_own_algorithm_only(name: str) -> None:
    """The confusion test: every rule runs on every program."""
    r = _run(name)
    want = PROGRAMS[name][0] if name in PROGRAMS else set()
    got = _matches(r)
    assert {m["algorithm"] for m in got} == want, name
    for m in got:
        rec = r.get(f"algorithm_match:{m['algorithm']}:{m['at']}")
        assert rec is not None and rec.authority == "inferred"
        assert m["routine"] in {x.id for x in r.of("routine")}
        # outputs are cells the routine writes
        assert not any(x.get("outside_writes") for x in m["outputs"]), (name, m["outputs"])


@needs_kickass
def test_no_algorithm_no_record() -> None:
    for name in ("ctx_cells", "ctx_notes"):  # ctx_notes holds a copy loop
        assert _matches(run(name)) == [], name


@needs_kickass
def test_multiply_shift_and_add() -> None:
    r = _run("mul_shift_add")
    (m,) = _matches(r)
    assert (m["algorithm"], m["variant"]) == ("multiply_8x8", "shift_add")
    assert m["at"] == hx(r.sym("enterLoop")) and m["loop"]
    assert _role(m, "in", "multiplicand") == {"cells": _cells(r, "num1", "num1Hi")}
    assert _role(m, "in", "multiplier") == {"cells": _cells(r, "num2")}
    assert _role(m, "out", "product") == {"registers": ["a", "y"]}
    assert m["shape"]["references"] == ["maths/shift-and-add-8x8-to-16-bit-multiply"]
    assert [x["rule"] for x in m["rules"]] == [
        "loop", "multiplier_shift", "carry_guarded_add", "pass_shift"
    ]  # fmt: skip
    r16 = _run("mul16")
    (m,) = _matches(r16)
    assert m["algorithm"] == "multiply_16" and m["detail"]["passes"] == 16
    assert _role(m, "in", "multiplier") == {"cells": _cells(r16, "temp0", "temp1")}
    assert _role(m, "out", "product") == {"cells": _cells(r16, "temp4", "temp5", "temp6", "temp7")}


@needs_kickass
def test_quarter_squares() -> None:
    r = _run("mul_quarter_square")
    (m,) = _matches(r)
    assert (m["variant"], m["at"]) == ("quarter_square", hx(r.sym("MUL")))
    assert _role(m, "in", "factors") == {"registers": ["x", "y"]}
    assert m["detail"]["tables"] == _cells(r, "SQRL", "SQRH")


@needs_kickass
def test_two_copies_of_a_multiply_are_one_family() -> None:
    r = _run("mul_family")
    ms = _matches(r, "multiply_8x8")
    assert len(ms) == 2
    fams = {m["shape"]["shape_family"] for m in ms}
    assert len(fams) == 1 and None not in fams
    (fam,) = fams
    rec = r.get(fam)
    assert rec is not None and {m["routine"] for m in ms} == set(rec.data["members"])
    cands = sorted(_role(m, "in", "multiplicand")["cells"][0] for m in ms)
    assert cands == sorted(_cells(r, "num1", "numB1"))


@needs_kickass
def test_divide() -> None:
    r = _run("div16")
    (m,) = _matches(r)
    assert m["at"] == hx(r.sym("divloop")) and m["detail"]["passes"] == 16
    dividend = [hx(r.sym("dividend")), hx(r.sym("dividend") + 1)]
    assert _role(m, "in", "dividend") == {"cells": dividend}
    assert _role(m, "in", "divisor") == {"cells": [hx(r.sym("divisor")), hx(r.sym("divisor") + 1)]}
    assert _role(m, "out", "quotient") == {"cells": dividend}
    rem = [hx(r.sym("remainder")), hx(r.sym("remainder") + 1)]
    assert _role(m, "out", "remainder") == {"cells": rem}
    (m8,) = _matches(_run("div8"))
    assert m8["detail"]["passes"] == 8


@needs_kickass
def test_random_numbers() -> None:
    r = _run("prng_lfsr16")
    (m,) = _matches(r)
    assert m["variant"] == "lfsr"
    seed = [hx(r.sym("seed")), hx(r.sym("seed") + 1)]
    (inp,) = m["inputs"]
    assert inp["place"] == {"cells": seed} and inp["also_written"] and inp["read_first"]
    assert _role(m, "out", "seed") == {"cells": seed}
    variants = {
        "prng_lfsr8": "lfsr",
        "prng_xorshift": "xorshift",
        "prng_shift_taps": "lfsr_taps",
        "prng_mul_add": "mul_add",
        "prng_sid": "chip",
    }
    for name, variant in variants.items():
        (m,) = _matches(_run(name))
        assert m["variant"] == variant, name
    (m,) = _matches(_run("prng_sid"))
    assert _role(m, "in", "source") == {"chip": "$D41B", "name": "sid_osc3"}
    assert _role(m, "out", "value") == {"cells": ["$004C"]}


@needs_kickass
def test_bcd_add() -> None:
    r = _run("bcd_score")
    (m,) = _matches(r)
    score = _cells(r, "score1", "score2", "score3")
    assert m["variant"] == "decimal"
    assert _role(m, "out", "score") == {"cells": score}
    assert _role(m, "in", "addend") == {"constants": ["#50"]}
    (m,) = _matches(_run("bcd_screen_digits"))
    assert m["variant"] == "digits"
    assert _role(m, "out", "digits") == {"ranges": [["$0778", "$077C"]]}


@needs_kickass
def test_checksum() -> None:
    r = _run("checksum_eor")
    (m,) = _matches(r)
    assert (m["variant"], m["at"]) == ("eor", hx(r.sym("CHKB10")))
    assert _role(m, "in", "buffer")["pointer"] == ["$00FB", "$00FC"]
    assert _role(m, "out", "sum") == {"registers": ["a"]}


@needs_kickass
def test_number_printing() -> None:
    r = _run("hex_chrout")
    (m,) = _matches(r)
    # the nibble split is in `hex8`; the digit and CHROUT in `hex1`, which it falls into
    assert (m["variant"], m["routine"]) == ("adjust", f"r:{hx(r.sym('hex8'))}")
    assert _role(m, "in", "value") == {"registers": ["a"]}
    assert _role(m, "out", "digits") == {"kernal": "CHROUT", "addr": "$FFD2"}
    # a routine that ends in `JMP $FFD2` returns (the KERNAL jump table returns)
    hex1 = r.get(f"r:{hx(r.sym('hex1'))}")
    assert hex1 is not None and hex1.data["returns"]
    (m,) = _matches(_run("hex_table"))
    assert m["variant"] == "table" and _role(m, "out", "digits")["pointer"] == ["$00FB", "$00FC"]
    r = _run("dec_subtract")
    got = {(m["variant"], m["at"]) for m in _matches(r)}
    assert got == {("subtract", hx(r.sym("todec3"))), ("subtract", hx(r.sym("todec2")))}
    r = _run("dec_divide10")
    (m,) = _matches(r)
    # a loop in a larger routine: the match is at the loop's header
    assert (m["variant"], m["at"]) == ("divide10", hx(r.sym("_LOOP")))
    assert _role(m, "in", "value") == {"cells": _cells(r, "temp20", "temp21")}
    r = _run("dec_doubling")
    (m,) = _matches(r)
    assert m["variant"] == "doubling"
    assert _role(m, "out", "bcd") == {"cells": [hx(r.sym("BCD")), hx(r.sym("BCD") + 1)]}


@needs_kickass
def test_the_view_follows_carry_and_flow() -> None:
    r = _run("mul_shift_add")
    rid = f"r:{hx(r.sym('mult'))}"
    rec = r.get(rid)
    assert rec is not None
    blocks = {b.data["start"]: b.data for b in r.of("block")}
    ins = {i.data["addr"]: i.data for i in r.of("ins")}
    loops = [lp.data for lp in r.of("loop") if lp.data["routine"] == rid]
    v = RoutineView.build(rid, rec.data, blocks, ins, loops)
    [(b, s)] = [(b, s) for reg in v.regions()[:1] for b, s in v.carry_branches(reg)]
    assert (b.mn, s.mn, s.plain) == ("bcs", "lsr", r.sym("num2"))
    arm = v.carry_set_arm(b)
    assert [i.mn for i in arm] == ["clc", "adc", "tax", "tya", "adc", "tay", "txa"]
    # A at the second ADC: the high byte from Y, which held the product's high byte
    second = arm[4]
    assert v.a_from(second) == {"in:y"}


@needs_kickass
def test_the_digest_lists_the_matches() -> None:
    r = _run("prng_lfsr8")
    rec = r.get("digest:control")
    assert rec is not None
    (row,) = [x for x in rec.data["rows"] if x["row"] == "known_algorithms"]
    assert [x["algorithm"] for x in row["matches"]] == ["prng"]
    assert row["supports"] == [f"algorithm_match:prng:{hx(r.sym('prng8'))}"]


# ---- input and graphics (known-algorithms-gfx-input) ---------------------------------------


@needs_kickass
def test_joystick_decode() -> None:
    r = _run("joy_flags")
    (m,) = _matches(r)
    assert (m["variant"], m["at"]) == ("shift", hx(r.sym("j2read")))
    assert _role(m, "in", "port") == {"chip": "$DC00", "name": "joystick_port_2"}
    flags = _cells(r, "j2v", "j2u", "j2d", "j2l", "j2r", "j2f")[1:]
    assert _role(m, "out", "state") == {"cells": flags}
    assert m["detail"]["bits"] == [0, 1, 2, 3, 4]
    r = _run("joy_shift")
    (m,) = _matches(r)
    assert m["variant"] == "shift" and m["detail"]["ports"] == ["$DC00", "$DC01"]
    acts = {hx(r.sym(n)) for n in ("addround", "subround", "setslow", "setfast")}
    assert set(_role(m, "out", "actions")["calls"]) == acts
    r = _run("joy_table")
    (m,) = _matches(r)
    assert (m["variant"], m["at"]) == ("table", hx(r.sym("Joystick")))
    assert _role(m, "in", "port") == {"chip": "$DC01", "name": "joystick_port_1"}
    want = {hx(r.sym("ytab") - 0xE5), hx(r.sym("xtab") - 0xE5)}
    assert set(_role(m, "out", "direction")["base"]) == want


@needs_kickass
def test_keyboard_scan() -> None:
    r = _run("kbd_table")
    (m,) = _matches(r)
    assert (m["variant"], m["at"]) == ("loop", hx(r.sym("nextRow")))
    assert _role(m, "in", "rows") == {"chip": "$DC01", "name": "keyboard_rows"}
    table_ = hx(r.sym("scanTable"))
    assert _role(m, "out", "matrix") == {"ranges": [[table_, hx(r.sym("scanTable") + 7)]]}
    r = _run("kbd_unrolled")
    (m,) = _matches(r)
    assert m["variant"] == "unrolled" and m["detail"]["columns"] == 8
    assert _role(m, "out", "matrix") == {"cells": [hx(0xF0 + k) for k in range(8)]}
    r = _run("kbd_kernal")
    (m,) = _matches(r)
    assert m["variant"] == "loop" and m["at"] == hx(r.sym("scn20"))
    assert _role(m, "out", "key") == {"cells": _cells(r, "shflag", "sfdx")}
    # the row walk is a patched immediate: still a scan, its key returned in registers
    (m,) = _matches(_run("kbd_minikey"))
    assert m["variant"] == "loop" and "registers" in _role(m, "out", "key")


@needs_kickass
@pytest.mark.parametrize("form", ["bubble", "insert", "restart"])
def test_sprite_sort_needs_the_copy_to_sprite_y(form: str) -> None:
    r = _run(f"sort_{form}")
    (m,) = _matches(r)
    assert m["variant"] == "sprite_y"
    keys, order = ("ypos", "sort") if form == "bubble" else ("spry", "sortorder")
    got = _role(m, "in", "keys")
    assert hx(r.sym(keys)) in got.get("base", []) or got["ranges"][0][0] == hx(r.sym(keys))
    got = _role(m, "out", "order")
    assert hx(r.sym(order)) in got.get("base", []) or got["ranges"][0][0] == hx(r.sym(order))
    assert len(m["detail"]["sprite_y_stores"]) == 8
    (m,) = _matches(_run(f"sort_{form}_nosprite"))
    assert m["variant"] == "sort" and "detail" not in m


@needs_kickass
def test_line_and_circle() -> None:
    r = _run("line_x")
    (m,) = _matches(r)
    assert (m["variant"], m["at"]) == ("cells", hx(r.sym("dl00a")))
    assert _role(m, "in", "deltas") == {"cells": _cells(r, "dx", "dy")}
    assert _role(m, "out", "plot") == {"calls": _cells(r, "plot")}
    r = _run("line_patched")
    (m,) = _matches(r)
    assert (m["variant"], m["at"]) == ("patched", hx(r.sym("loopx")))
    deltas = _role(m, "in", "deltas")
    assert deltas == {"cells": [hx(r.sym("t_y_1") + 1), hx(r.sym("t_x_1") + 1)]}
    assert all(x.get("patched") for x in m["inputs"])
    assert _role(m, "out", "plot") == {"pointer": ["$00FB", "$00FC"]}
    r = _run("circle")
    (m,) = _matches(r)
    assert m["at"] == hx(r.sym("loop"))
    assert _role(m, "in", "radius") == {"cells": ["$00FD"]}
    assert _role(m, "out", "coordinates") == {"cells": ["$00FB", "$00FC"]}
    assert _role(m, "out", "plot") == {"calls": _cells(r, "PLOT8")}

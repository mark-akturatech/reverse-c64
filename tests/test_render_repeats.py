"""Repeated code written once in the readable tree (repeated-code): `.for` for unrolled code, the
macro for a call that keeps the registers, what stays unrolled, merged comments, the line map and
the proof. Every build here is byte-identical."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64 import lint, pipeline, verify
from rc64.analyze.util import hx
from rc64.facts import Facts
from rc64.render import manifest, repeat_fit, repeat_proof, repeats
from rc64.render import repeat_prose as rp
from rc64.render.output import Output
from rc64.render.source import Renderer
from rc64.semantics import setter
from rc64.store.workspace import Workspace

pytestmark = needs_kickass


def _ws(tmp_path: Path, name: str, sem: dict[str, Any] | None = None,
        names: dict[str, str] | None = None) -> tuple[Ran, Workspace]:  # fmt: skip
    """The program built with `names` on addresses (`handler+34`) and `sem` (`r:handler+34`)."""
    r = run(name)
    shutil.copytree(r.ws.root, tmp_path / "ws")
    ws = Workspace(tmp_path / "ws")

    def at(text: str) -> str:
        base, _, off = text.partition("+")
        return hx(r.sym(base) + int(off or 0))

    prose = {
        f"{k[:2]}{at(k[2:])}": {
            f: {at(a): t for a, t in v.items()} if isinstance(v, dict) else v for f, v in d.items()
        }
        for k, d in (sem or {}).items()
    }
    ws.semantics_path.write_text(json.dumps(prose))
    for where, label in (names or {}).items():
        setter.apply(ws, "label", f"r:{at(where)}", label)
    pipeline.analyze(ws)
    pipeline.build(ws)
    assert pipeline.verify_workspace(ws).result.status is verify.Status.PASS
    return r, ws


def _text(ws: Workspace, root: str = "") -> str:
    return (ws.root / root / "src" / "program.asm").read_text()


def _routine(r: Ran, name: str) -> str:
    text = _text(r.ws)
    body = text[re.search(rf"^sub_{r.sym(name):04x}:", text, re.M).start() :]  # type: ignore[union-attr]
    return re.split(r"\n(?=sub_|dat_|// sub_)", body)[0]


def _code(text: str) -> list[str]:
    return [ln.split("//")[0].strip() for ln in text.splitlines() if ln.split("//")[0].strip()]


# ---- what becomes a loop --------------------------------------------------------------------


def test_a_row_of_registers_and_a_screen_column() -> None:
    r = run("repeats")
    assert _code(_routine(r, "sprites"))[1:] == [
        ".for (var i = 0; i < 8; i++) {",
        f"lda {_label(r, 'places')} + i",
        "sta SP0X + 2*i",
        "}",
        "rts",
    ]
    assert "sta $0400 + 40*i,x" in _code(_routine(r, "rows"))


def _label(r: Ran, name: str) -> str:
    return Facts.load(r.ws).labels()[r.sym(name)]


def test_bits_and_steps_down() -> None:
    r = run("repeats")
    bits = _code(_routine(r, "bits"))
    assert "ora #1 << i" in bits and "and #$FF - (1 << i)" in bits
    down = _code(_routine(r, "down"))
    assert "lda #$50 - 8*i" in down and "sta $0365 - i" in down


def test_a_block_repeated_as_it_is() -> None:
    assert _code(_routine(run("repeats"), "eight"))[1:-1] == [
        ".for (var i = 0; i < 8; i++) {", "asl $03D0", "rol $03D1", "dec $03D2", "}"]  # fmt: skip


def test_a_branch_to_the_next_copy() -> None:
    code = _code(_routine(run("repeats"), "chain"))
    assert "beq next_copy" in code and code[-3:] == ["next_copy:", "}", "rts"]
    assert "bcs !skip+" in code and code.count("!skip:") == 1


def test_two_skips_in_a_copy_and_no_label_left_behind_it() -> None:
    code = _code(_routine(run("repeats"), "slots"))
    assert code.count("!skip:") == 2 and code.count("next_copy:") == 1
    assert code[code.index("}") + 1] == "inc $0642"


def test_tool_names_beside_multi_labels(tmp_path: Path) -> None:
    """One copy's skip keeps a flat name (it has a header): the others' multi-label stands."""
    r = run("repeats")
    at = "odd_one+46"  # `one` in the third copy
    sem = {f"d:{at}": {"header": "Where the third copy goes on."}}
    _r, ws = _ws(tmp_path, "repeats", sem)
    text = _text(ws)
    assert f"lbl_{r.sym('odd_one') + 46:04x}:" in _text(ws, "build/orig")
    body = text[text.index(f"sub_{r.sym('odd_one'):04x}:") :].split("    rts")[0]
    assert body.count(".for") == 1 and _code(body).count("!skip:") == 2


def test_handlers_reached_through_a_table() -> None:
    r = run("repeats")
    code = _code(_text(r.ws))
    name = f"sub_{r.sym('dispatch') + 16:04x}"
    at = code.index(f"{name}: .for (var i = 0; i < 8; i++) {{")
    assert code[at + 1] == "start:"
    assert f".fillword 8, {name}[i].start" in code


def test_the_bound_is_the_tables_count() -> None:
    r = run("repeats")
    f = Facts.load(r.ws)
    out = Renderer(f).render("t")
    loops = [b for b in out.repeats.blocks if isinstance(b, repeats.Loop)]
    row = next(b for b in loops if b.fit.units[0].at == r.sym("sprites"))
    assert row.bound == "8"
    out.constants.counts[r.sym("places")] = ("PLACE_COUNT", 8)
    assert out.repeats._bound(row.fit) == "PLACE_COUNT"
    out.constants.counts[r.sym("places")] = ("PLACE_COUNT", 9)
    assert out.repeats._bound(row.fit) == "8"


# ---- what stays -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name", ["twice", "voice", "vectors", "shifts", "patched", "middle", "compares", "offs"]
)
def test_stays_unrolled(name: str) -> None:
    r = run("repeats")
    text = _text(r.ws)
    at = text.index(f"\nsub_{r.sym(name):04x}:")
    end = text.index("    rts", at)
    assert ".for" not in text[at:end]


def test_the_registers_keep_their_names() -> None:
    voice = _routine(run("repeats"), "voice")
    assert all(n in voice for n in ("FRELO1", "FREHI1", "PWLO1", "VCREG1", "SUREL1"))


def _units(texts: list[str], values: list[int], size: int = 1) -> list[repeat_fit.Unit]:
    out, at = [], 0x1000
    for t, v in zip(texts, values, strict=True):
        out.append(repeat_fit.Unit(0, 0, at, 3, hash(t.split()[0]) & 0xFF, "abs", v, t))
        at += 3
    return out


def test_names_must_be_one_family() -> None:
    where = {"SP0X": 0xD000, "SP1X": 0xD002, "SP2X": 0xD004, "a": 0x40, "b": 0x41, "c": 0x42}

    def fit(names: list[str]) -> repeat_fit.Fit | None:
        us = _units([f"sta {n}" for n in names], [where[n] for n in names])
        return repeat_fit.fit(us, 1, where.get, lambda _n: False)

    got = fit(["SP0X", "SP1X", "SP2X"])
    assert got is not None and got.operands == ["SP0X + 2*\0"]
    assert fit(["a", "b", "c"]) is None


def test_two_values_prove_nothing_and_short_loops_do_not_pay() -> None:
    assert not repeat_fit.pays(2, 50)
    assert not repeat_fit.pays(5, 1) and repeat_fit.pays(6, 1)
    assert not repeat_fit.pays(3, 3) and repeat_fit.pays(3, 4)


# ---- names, comments, the line map ----------------------------------------------------------

STEP = 30  # bytes of one handler of `repeats.asm`


def _handlers(tmp_path: Path) -> tuple[Ran, Workspace]:
    names = {f"dispatch+{16 + STEP * k}": f"serve_slot_{k}" for k in range(8)}
    sem: dict[str, Any] = {}
    for k in range(8):
        at = 16 + STEP * k
        sem[f"r:dispatch+{at}"] = {
            "header": f"Serves hardware sprite {k} of the frame.\nNotes:\n- Goes on to hardware "
            f"sprite {k + 1} below line 128."
            + ("\n- The cell at the end counts empty slots for the score panel." if k == 5 else ""),
            "comments": {f"dispatch+{at + 8}": f"park sprite {k} at bit 7 of the mask"},
        }
    sem[f"r:dispatch+{16 + STEP * 6}"]["comments"][f"dispatch+{16 + STEP * 6 + 14}"] = (
        "wait for the beam to pass the panel"
    )
    return _ws(tmp_path, "repeats", sem, names)


def test_the_number_becomes_the_variable(tmp_path: Path) -> None:
    _r, ws = _handlers(tmp_path)
    text = _text(ws)
    assert "serve_slot: .for (var slot = 0; slot < 8; slot++) {" in text
    assert "// Serves hardware sprite (slot) of the frame." in text
    assert "sprite (slot + 1) below line 128." in text
    assert "// serve_slot_0 to serve_slot_7: one copy for each slot." in text
    assert "sta SP0Y + 2*slot               // park sprite (slot) at bit 7 of the mask" in text
    assert ".fillword 8, serve_slot[i].start" in text
    assert "bcc next_slot" in text
    assert text.count("Serves hardware sprite") == 1
    assert _text(ws, "build/orig").count("Serves hardware sprite") == 8


def test_what_only_one_copy_says_stays(tmp_path: Path) -> None:
    _r, ws = _handlers(tmp_path)
    text = _text(ws)
    assert "// - The cell at the end counts empty slots for the score panel." in text
    assert "// wait for the beam to pass the panel" in text


def test_line_map_and_label_file_know_every_copy(tmp_path: Path) -> None:
    r, ws = _handlers(tmp_path)
    lm = json.loads((ws.build_dir / "linemap.json").read_text())
    first = r.sym("dispatch") + 16
    line = next(m["line"] for m in lm if m["start"] == hx(first) and "label" not in m)
    mine = [m["start"] for m in lm if m["line"] == line and "label" not in m
            and m["file"] == "src/program.asm"]  # fmt: skip
    assert mine == [hx(first + STEP * k) for k in range(8)]
    third = next(m for m in lm if m.get("name") == "serve_slot_2")
    assert third["label"] == "serve_slot[2].start" and third["start"] == hx(first + 2 * STEP)
    assert f"al C:{first + 2 * STEP:04x} .serve_slot_2" in (ws.build_dir / "main.vs").read_text()
    assert not [f for f in lint.workspace(ws) if f.code == "prose_name"]


def test_the_orig_tree_has_every_copy() -> None:
    r = run("repeats")
    orig = _text(r.ws, "build/orig")
    assert ".for" not in orig and orig.count("sta SP") == 16


def test_numbers_that_are_not_the_copys_stay() -> None:
    b = rp.Binder("slot")
    texts = [(k, f"sprite {k}: bit {k} of MSIGX, bit 7 of the colour byte") for k in range(8)]
    b.learn(texts)
    assert b.bind(7, texts[7][1]) == (
        "sprite (slot): bit (slot) of MSIGX, bit 7 of the colour byte"
    )
    assert b.bind(7, "so bit 7 is free") == "so bit 7 is free"


def test_a_text_that_speaks_of_its_copy_is_marked() -> None:
    b, kept = rp.Binder("slot"), rp.Kept()
    texts = [
        (0, "takes the next object in the list and draws it"),
        (7, "last of the eight table entries"),
    ]
    assert rp.merge(texts, b, kept) == ("takes the next object in the list and draws it", [
        "(slot 7) last of the eight table entries"])  # fmt: skip


# ---- the macro ------------------------------------------------------------------------------


def test_a_call_that_keeps_the_registers() -> None:
    r = run("kept_calls")
    text = _text(r.ws)
    name = f"sub_{r.sym('play'):04x}_keeping_registers"
    assert text.count(f"    {name}($") == 4 and text.count(f".macro {name}(value_in_x)") == 1
    assert text.index(f".macro {name}") < text.index(f"\nsub_{r.sym('play'):04x}:")
    assert f"jsr sub_{r.sym('other'):04x}" in _code(text)  # (two sites: written out)
    assert _text(r.ws, "build/orig").count("pha") == 4 * 3 + 2 * 2


# ---- the proof ------------------------------------------------------------------------------


def _rendered(name: str) -> tuple[Output, Facts]:
    f = Facts.load(run(name).ws)
    return Renderer(f).render("t"), f


def test_a_block_that_assembles_differently_stays_unrolled() -> None:
    out, f = _rendered("repeats")
    loops = [b for b in out.repeats.blocks if isinstance(b, repeats.Loop)]
    count = len(loops)
    loops[0].bound = str(loops[0].fit.copies - 1)
    out.repeats.apply()
    repeat_proof.prove(out, manifest.source_blobs(out.binaries), f.image)
    assert len(out.repeats.chosen) == count - 1 and loops[0] not in out.repeats.chosen
    assert any("the proof refused it: 1" in x for x in out.repeats.report())
    assert "\n".join(out.files["src/program.asm"]).count(".for (var") == count - 1


def test_a_wrong_operand_is_found_without_the_assembler() -> None:
    where = {"t": 0x40}
    us = _units(["lda t", "lda t+1", "lda t+2"], [0x40, 0x41, 0x42])
    f = repeat_fit.fit(us, 1, where.get, lambda _n: False)
    assert f is not None and repeat_fit.check(f, where.get) is None
    f.operands[0] = "t + 2*\0"
    assert "copy 1" in str(repeat_fit.check(f, where.get))


def test_two_renders_are_the_same() -> None:
    assert _rendered("repeats")[0].files == _rendered("repeats")[0].files


def test_pages_name_the_copies_as_the_source_does(tmp_path: Path) -> None:
    from rc64.render import copies  # noqa: PLC0415

    (tmp_path / "build").mkdir()
    rows = [{"file": "src/a.asm", "line": 3, "label": f"place[{k}].start", "name": f"place_{k}",
             "start": "$1000", "end": "$1000"} for k in range(4)]  # fmt: skip
    rows.append({**rows[0], "label": "place[3].write", "name": "write_3"})
    (tmp_path / "build" / "linemap.json").write_text(json.dumps(rows))
    md = tmp_path / "X.md"
    md.write_text(
        "`place_0`, `place_1`, `place_2`, `place_3` and `write_3`; place_1, place_3; aplace_1"
    )
    copies.write(tmp_path, [md])
    assert md.read_text() == (
        "`place[0]` to `place[3]` and `place[3].write`; place[1], place[3]; aplace_1"
    )


def test_what_is_said_for_every_copy_names_none() -> None:
    b = rp.Binder("slot")
    assert not b.about(0, "straight into the routine for hardware sprite (slot + 1)")
    assert b.about(0, "hardware sprite 0 is the first")

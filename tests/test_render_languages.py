"""Data that is a small language (data-languages): the roles of its commands, the streams found
through cells and address tables, two players on one pointer, and the streams written as commands.
Every build here is byte-identical."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64 import gate, lint, pipeline, toolchain, verify
from rc64.analyze.util import hx
from rc64.facts import Facts
from rc64.render import language_names, manifest, repeat_proof
from rc64.render.source import Renderer
from rc64.store.workspace import Workspace

pytestmark = needs_kickass


def _records(r: Ran) -> list[dict[str, Any]]:
    return [x.data for x in r.of("stream_language")]


def _file(ws: Workspace, name: str = "program", root: str = "") -> str:
    return (ws.root / root / "src" / f"{name}.asm").read_text()


def _at(r: Ran, name: str, ws: Workspace | None = None) -> list[str]:
    """The lines from the label at `name` to the next label."""
    text = _file(ws or r.ws)
    label = Facts.load(ws or r.ws).labels().get(r.sym(name)) or _given(ws or r.ws, r.sym(name))
    body = text[text.index(f"\n{label}:\n") + len(label) + 3 :]
    return [ln.strip() for ln in re.split(r"\n\w+:\n", body)[0].splitlines() if ln.strip()]


def _given(ws: Workspace, a: int) -> str:
    rows = json.loads((ws.root / "build" / "linemap.json").read_text())
    rows = rows if isinstance(rows, list) else rows["lines"]
    return str(next(x["label"] for x in rows if "label" in x and x["start"] == hx(a)))


def _with(tmp_path: Path, name: str, sem: dict[str, Any]) -> tuple[Ran, Workspace]:
    r = run(name)
    shutil.copytree(r.ws.root, tmp_path / "ws")
    ws = Workspace(tmp_path / "ws")
    ws.semantics_path.write_text(json.dumps(sem))
    pipeline.analyze(ws)
    pipeline.build(ws)
    assert pipeline.verify_workspace(ws).result.status is verify.Status.PASS
    return r, ws


def _format(r: Ran, **values: tuple[int, str]) -> dict[str, Any]:
    (t,) = r.of("command_table")
    vals = [{"value": f"${v:02X}", "meaning": m} for v, m in values.values()]
    return {"_formats": {"scene_command": {"object": "d:x", "cites": [t.id], "values": vals}}}


# ---- the facts --------------------------------------------------------------------------------


def test_what_each_handler_does_with_its_bytes() -> None:
    tune, effects = _records(run("data_languages"))
    by = {c.get("value"): c for c in tune["commands"]}
    assert by[None]["opcode"] == "frequency_hi" and by[None]["roles"] == ["frequency_lo"]
    assert by[0xFB]["roles"] == ["duration"] and "waits" not in by[0xFB]
    assert by[0]["does"] == "gate_off" and by[0]["waits"]
    assert by[0xFC]["does"] == "strike"
    by = {c.get("value"): c for c in effects["commands"]}
    assert (by[0xFE]["effect"], by[0xFF]["effect"]) == ("restart", "end")
    assert by[None]["opcode"] == "duration"
    assert by[None]["roles"] == ["attack_decay", "sustain_release", "frequency_lo",
                                 "frequency_hi", "control"]  # fmt: skip


def test_streams_through_cells_tables_and_a_shared_pointer() -> None:
    r = run("data_languages")
    tune, effects = _records(r)
    starts = [s["start"] for s in tune["streams"]]
    assert starts == [hx(r.sym(n)) for n in ("pat1", "pat2", "pat3")]
    # `last` is set by a constant and decodes as a tune too: it stands beside the effects
    want = ("walk", "fly", "crawl", "hit1", "hit2", "last")
    assert [s["start"] for s in effects["streams"]] == [hx(r.sym(n)) for n in want]
    # the word after the third entry is no address
    assert {(t["start"], t["count"]) for t in effects["tables"]} == {
        (hx(r.sym("moves")), 3), (hx(r.sym("hits")), 2), (hx(r.sym("more")), 2)}  # fmt: skip


def test_no_interpreter_no_record() -> None:
    assert not run("repeats").of("stream_language")


# ---- the source -------------------------------------------------------------------------------


def test_a_tune_and_effects_as_commands() -> None:
    r = run("data_languages")
    assert r.gate == "PASS"
    assert _at(r, "pat1") == [
        "tune_set_duration(7); tune_note(CS4); tune_note(C_4); tune_note(B_3); tune_note(AS3)",
        "tune_next_pattern()",
    ]
    assert _at(r, "pat2")[0].startswith("tune_rest(); tune_note(FS4); tune_strike_again();")
    # the same notes detuned; the effects lie in no scale
    assert _at(r, "pat3")[0] == "tune_set_duration(14); tune_note(FS4 + 30); tune_note(A_4 + 36)"
    assert _at(r, "walk") == ["sound_gate_off()", "sound_note(8, $34, $00, $0320, NOISE | GATE)",
                              "sound_start_again()"]  # fmt: skip
    assert _file(r.ws).count("purpose not known") == 1  # (the bytes behind `more`)
    assert not lint.workspace(r.ws)


def test_pointers_and_a_label_inside_a_command() -> None:
    r = run("data_languages")
    text = _file(r.ws)
    names = [_given(r.ws, r.sym(n)) for n in ("walk", "fly", "crawl")]
    assert f"    .word {', '.join(names)}\n" in text
    lab = Facts.load(r.ws).labels()[r.sym("bend")]
    assert f".label {lab} = {_given(r.ws, r.sym('hit1'))} + 5\n" in text
    assert f"lda {lab}\n" in text


def test_bytes_behind_an_address_table_have_their_own_label() -> None:
    r = run("data_languages")
    text = _file(r.ws)
    table, after = _given(r.ws, r.sym("more")), f"u_{r.sym('more') + 4:04x}"
    assert f"lda {table}+1,y\n" in text and f"lda {after},y\n" in text
    assert f"{table}+4" not in text


def test_a_strike_stays_with_its_note() -> None:
    lines = _at(run("data_languages"), "pat2")
    assert lines and not any(ln.startswith("tune_strike_again") for ln in lines)


def test_the_player_compares_the_constants_the_macros_write() -> None:
    r = run("data_languages")
    text, const = _file(r.ws), _file(r.ws, "const")
    assert "cmp #TUNE_NEXT_PATTERN\n" in text and "cmp #SOUND_START_AGAIN\n" in text
    assert ".macro @tune_next_pattern() {\n    .byte TUNE_NEXT_PATTERN\n}" in const


def test_the_macros_refuse_another_command(tmp_path: Path) -> None:
    r = run("data_languages")
    for old, new, said in (
        ("tune_note(CS4)", "tune_note($FE00)", "the high byte of this frequency is another"),
        ("tune_set_duration(7)", "tune_set_duration(256)", "a duration is one byte"),
        ("sound_note(8,", "sound_note(255,", "this duration is another command"),
    ):
        root = tmp_path / str(len(new))
        shutil.copytree(r.ws.root, root)
        p = root / "src" / "program.asm"
        text = p.read_text()
        assert text.count(old)
        p.write_text(text.replace(old, new, 1))
        b = toolchain.assemble(root / "main.asm", root / "out", toolchain.WORKSPACE_IGNORED)
        assert not b.ok and any(said in str(e) for e in b.errors)


def test_the_orig_tree_and_the_static_build_keep_the_bytes() -> None:
    r = run("data_languages")
    orig = _file(r.ws, root="build/orig")
    assert "tune_note" not in orig and ".byte $FB,$07,$11,$C3" in orig.replace("TUNE_SET_DURATION",
                                                                              "$FB")  # fmt: skip
    rep = gate.build_static(r.ws)
    assert rep.result.status is verify.Status.PASS
    assert "tune_note" not in _file(r.ws, root="build/static")


def test_one_command_without_a_name_keeps_the_bytes(tmp_path: Path) -> None:
    r = run("data_script")
    assert "jump_to" not in _file(r.ws) and ".macro" not in _file(r.ws, "const")
    r, ws = _with(tmp_path, "data_script", _format(r, show=(2, "show a colour")))
    tail = _given(ws, r.sym("tail"))
    assert _at(r, "script", ws)[:3] == [
        "show_colour($01); wait(50)", "show_colour($06); wait(50)", f"jump_to({tail})",
    ]  # fmt: skip


def test_a_player_whose_command_only_changes_a_colour_stays_bytes() -> None:
    r = run("int_pattern_player")
    assert ".byte $FD,$32,$12,$00,$FC,$FE" in _file(r.ws)


def test_the_data_stands_with_its_player(tmp_path: Path) -> None:
    base = run("data_languages")
    sem = {f"r:{hx(base.sym(n))}": {"module": m} for n, m in
           (("start", "game"), ("play", "music"), ("effect", "noises"))}  # fmt: skip
    r, ws = _with(tmp_path, "data_languages", sem)
    assert "sound_note(8, $34" in _file(ws, "noises")
    assert "tune_note(CS4)" in _file(ws, "music")
    assert "sound_note" not in _file(ws, "game")


def test_a_refused_proof_puts_the_bytes_back(monkeypatch: pytest.MonkeyPatch) -> None:
    r = run("data_languages")
    facts = Facts.load(r.ws)
    out = Renderer(facts).render("t")
    real = repeat_proof._same

    def same(o: Any, blobs: Any, image: Any) -> bool:
        return not any("tune_note" in ln for ln in o.files["src/program.asm"]) and real(
            o, blobs, image
        )

    monkeypatch.setattr(repeat_proof, "_same", same)
    repeat_proof.prove(out, manifest.source_blobs(out.binaries), facts.image)
    text = "\n".join(out.files["src/program.asm"])
    assert ".byte TUNE_SET_DURATION,$07,$11,$C3" in text or ".byte $FB,$07,$11,$C3" in text
    assert "tune_note" not in text and not out.languages.report()


def test_a_scale_needs_enough_notes_near_it() -> None:
    g = language_names.Language({})
    language_names._scale(g, [0x11C3, 0x10C3, 0x0FD2, 0x0EEF])
    assert not g.notes  # (four distinct)
    language_names._scale(g, [0x11C3, 0x10C3, 0x0FD2, 0x0EEF, 0x17B5, 0x17D3])
    assert g.notes[0x17D3] == g.notes[0x17B5] and "NTSC" in g.tuning
    h = language_names.Language({})
    language_names._scale(h, [0x0320, 0x0120, 0x0860, 0x0A60, 0x04E2, 0x07C0, 0x3BD0])
    assert not h.notes

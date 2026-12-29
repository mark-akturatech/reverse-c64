"""Modules from the routine records (module-render): code pieces cut at routine entries, data
with its accessors, variables grouped by module, namespaces and qualified names, the import
order, labels nothing uses, register notes and mode suffixes; every case byte-identical."""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run, run_snapshot
from rc64 import pipeline, toolchain, verify
from rc64.analyze.util import hx
from rc64.facts import Facts
from rc64.render import fills, manifest, prose, source, tree
from rc64.store.workspace import Workspace

pytestmark = needs_kickass

MODULES = {
    "start": "game", "init": "game", "draw": "display", "play": "sound",
    "island": "game", "isl_two": "display", "isl_three": "sound",
    "reloc_a": "display", "reloc_b": "sound",
}  # fmt: skip
ARCH = [
    {"name": "sound", "title": "Sound", "purpose": "Plays the tune."},
    {"name": "game", "title": "Game flow", "purpose": "Runs the main loop."},
    {"name": "display", "title": "Display", "purpose": "Draws the screen."},
]


def _addr(r: Ran, name: str) -> int:
    return r.sym(name)  # (inside `.pseudopc`, the run address)


def _semantics(r: Ran) -> dict[str, Any]:
    sem: dict[str, Any] = {"_version": 2, "_program": {"architecture": {"modules": ARCH}}}
    for name, m in MODULES.items():
        sem[f"r:{hx(_addr(r, name))}"] = {"module": m}
    return sem


def _split(tmp_path: Path) -> tuple[Ran, Workspace]:
    r = run("modules_split")
    shutil.copytree(r.ws.root, tmp_path / "ws")
    ws = Workspace(tmp_path / "ws")
    ws.semantics_path.write_text(json.dumps(_semantics(r)))
    pipeline.build(ws)
    return r, ws


def _src(ws: Workspace, name: str) -> str:
    return (ws.root / "src" / f"{name}.asm").read_text()


def test_routines_go_to_their_modules_and_data_to_its_accessors(tmp_path: Path) -> None:
    r, ws = _split(tmp_path)
    names = Facts.load(ws).labels()
    game, display, sound, common = (_src(ws, m) for m in ("game", "display", "sound", "common"))
    assert f"{names[_addr(r, 'draw')]}:" in display and f"{names[_addr(r, 'play')]}:" in sound
    assert f"{names[_addr(r, 'init')]}:" in game and f"{names[_addr(r, 'isl_two')]}:" in display
    # a table one module reads is in that module, one two modules read in `common`
    assert f"{names[r.sym('screen_table')]}:" in display
    assert f"{names[r.sym('sound_table')]}:" in sound
    assert f"{names[r.sym('shared_table')]}:" in common
    assert not (ws.root / "src" / "program.asm").exists()
    assert pipeline.verify_workspace(ws).result.status is verify.Status.PASS
    assert (ws.build_dir / "main.prg").read_bytes() == r.prg


def test_names_across_modules_are_qualified(tmp_path: Path) -> None:
    r, ws = _split(tmp_path)
    names = Facts.load(ws).labels()
    draw, play = names[_addr(r, "draw")], names[_addr(r, "play")]
    game, display, sound = (_src(ws, m) for m in ("game", "display", "sound"))
    for text, m in ((game, "game"), (display, "display"), (sound, "sound")):
        assert text.splitlines()[1] == f".filenamespace {m}"
    assert f"jsr display.{draw}" in game and f"jsr sound.{play}" in game
    assert f"jsr {draw}" in display  # (inside its own module: not qualified)
    assert f".word display.{draw}, sound.{play}" in game  # the handler table
    assert f"#<sound.{play}" in game and f"#>sound.{play}" in game  # an address load
    # comments name labels without the module
    assert not re.search(r"//.*\b(game|display|sound)\.\w", game + display + sound)
    var = _src(ws, "variables")
    heads = [ln for ln in var.splitlines() if ln.startswith(("// module ", "// shared"))]
    assert heads == ["// module display", "// module game", "// shared by several modules"]
    shared = var.split("// shared")[1]
    assert ".label zp_fd = $FD" in shared and ".label zp_fc = $FC" in var.split("// module game")[0]
    assert pipeline.verify_workspace(ws).result.status is verify.Status.PASS


def test_main_imports_the_modules_in_the_architects_order(tmp_path: Path) -> None:
    _r, ws = _split(tmp_path)
    main = ws.main_asm.read_text()
    order = re.findall(r'#import "src/(\w+)\.asm"', main)
    assert order == ["layout", "io", "const", "variables", "sound", "game", "display", "common"]
    assert "// Game flow" in main and "$" not in main
    head = _src(ws, "game").splitlines()
    assert (
        head[2] == prose.DIVIDER
        and head[3] == "// Game flow"
        and head[4] == "// Runs the main loop."
    )


def _merged(ws: Workspace, groups: list[list[int]]) -> Facts:
    """The workspace's facts with the code objects starting at each group's addresses merged
    into one (a code object holding several routines, as inferred code often is)."""
    f = Facts.load(ws)
    starts = {hx(a) for g in groups for a in g}
    by = {o.data["start"]: o for o in f.of("object")}
    recs = [x for x in f.records if not (x.type == "object" and x.data["start"] in starts)]
    for g in groups:
        objs = [by[hx(a)] for a in g]
        first = objs[0]
        data = {**first.data, "end": objs[-1].data["end"]}
        recs.append(replace(first, data=data))
    return Facts(recs, f.meta, f.image, f.semantics)


def _assemble(out: Any) -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "tree"
        manifest.write(root, out.files, manifest.source_blobs(out.binaries), out.linemap)
        b = toolchain.assemble(root / "main.asm", Path(tmp) / "out")
        assert b.ok and b.prg is not None and not b.warnings, b.errors[:5] + b.warnings[:5]
        return b.prg.read_bytes()


def test_an_object_holding_routines_of_three_modules_is_cut_at_their_entries(
    tmp_path: Path,
) -> None:
    r, ws = _split(tmp_path)
    store_a = r.sym("payload")
    store_b = store_a + r.sym("reloc_b") - r.sym("reloc_a")
    isl = [r.sym(n) for n in ("island", "isl_two", "isl_three")]
    f = _merged(ws, [isl, [store_a, store_b]])
    out = source.Renderer(f).render("t")
    pieces = {it.id: it.file for it in out.items if it.cls == "code"}
    one, two, three = (hx(a) for a in isl)
    assert pieces[f"c:{one}"] == "src/game.asm"
    assert pieces[f"c:{one}@{two}"] == "src/display.asm"
    assert pieces[f"c:{one}@{three}"] == "src/sound.asm"
    # the relocated block: each piece in its module, under its own .pseudopc
    assert pieces[f"c:{hx(store_a)}@{hx(store_b)}"] == "src/sound.asm"
    assert f".pseudopc {hx(r.sym('reloc_b'))} {{" in "\n".join(out.files["src/sound.asm"])
    assert f".pseudopc {hx(r.sym('reloc_a'))} {{" in "\n".join(out.files["src/display.asm"])
    orig = "\n".join(out.orig["src/display.asm"])
    assert f'.errorif * != {two}, "drift at c:{one}@{two} ({two})"' in orig
    assert _assemble(out) == r.prg
    # no record names a module: one piece, in `program`
    plain = source.Renderer(f.with_semantics({})).render("t")
    assert {it.file for it in plain.items if it.cls == "code"} == {"src/program.asm"}
    assert not any("filenamespace" in ln for v in plain.files.values() for ln in v)
    assert _assemble(plain) == r.prg


def test_room_for_an_inline_comment_ignores_the_module(tmp_path: Path) -> None:
    r, ws = _split(tmp_path)
    f = Facts.load(ws)
    at = _addr(r, "draw") + 2  # (`lda screen_table,x`: a name another module may qualify)
    assert prose.room_at(f, at) == prose.room_at(f.with_semantics({}), at)


@pytest.mark.parametrize("name", ["../x", "io"])
def test_a_module_name_that_is_no_file_is_refused(tmp_path: Path, name: str) -> None:
    r, ws = _split(tmp_path)
    sem = _semantics(r)
    sem[f"r:{hx(r.sym('init'))}"] = {"module": name}
    ws.semantics_path.write_text(json.dumps(sem))
    with pytest.raises(tree.PlanError, match="not a usable file name"):
        pipeline.build(ws)


def test_labels_nothing_uses_are_not_printed() -> None:
    r = run("modules_split")
    f = Facts.load(r.ws)
    labels = f.labels()
    stub = labels[0x0801]  # (the BASIC stub: BasicUpstart2 names no label for it)
    text = r.main_asm()
    orig = (r.ws.root / "build" / "orig" / "src" / "program.asm").read_text()
    assert f"{stub}:" not in text and f"{stub}:" not in orig
    assert source.Renderer(f).plan_only().names[0x0801] == stub  # (the memory map keeps it)
    # a label only a note names stays: the copy loop's source
    payload = labels[r.sym("payload")]
    assert f"{payload}:" in text and f"from {payload}" in text
    lm = json.loads((r.ws.build_dir / "linemap.json").read_text())
    assert stub not in {e.get("label") for e in lm}


def test_register_notes_list_no_guesses_and_suffixes_only_where_needed() -> None:
    r = run("modules_split")
    text = (r.ws.root / "src" / "program.asm").read_text()
    assert "one of $" not in text
    assert "sta.abs zp_fd" in text and "lda zp_10,y" in text and ".absy" not in text
    snap = run_snapshot("modules_split")
    assert snap.gate == "PASS"
    body = "\n".join(p.read_text() for p in sorted((snap.ws.root / "src").glob("*.asm")))
    assert re.search(r"\n    sta zp_fb\b", body) and ".zp " not in body


def _tree_state(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file() and "static" not in p.relative_to(root).parts
    }


def test_the_static_build_renders_the_facts_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from rc64 import gate  # noqa: PLC0415
    from rc64.cli import main  # noqa: PLC0415
    from rc64.semantics import setter  # noqa: PLC0415

    r, ws = _split(tmp_path)
    draw = f"r:{hx(r.sym('draw'))}"
    setter.apply(ws, "label", draw, "draw_screen")
    sem = ws.semantics()
    sem[draw]["header"] = "Draws the screen from the table."
    ws.semantics_path.write_text(json.dumps(sem))
    pipeline.analyze(ws)
    pipeline.build(ws)
    assert "draw_screen:" in _src(ws, "display")
    before = _tree_state(ws.root)
    rep = gate.build_static(ws)
    assert rep.result.status is verify.Status.PASS
    files = sorted(str(p.relative_to(rep.root)) for p in rep.root.rglob("*.asm"))
    assert "src/program.asm" in files and not any(m in str(files) for m in ("game", "display"))
    text = (rep.root / "src" / "program.asm").read_text()
    assert f"sub_{r.sym('draw'):04x}:" in text and "draw_screen" not in text
    assert "Draws the screen" not in text and "filenamespace" not in text
    assert (rep.root / "manifest.json").is_file() and (rep.root / "linemap.json").is_file()
    assert _tree_state(ws.root) == before  # (nothing outside build/static/ changed)
    # bytes that do not match: exit 1 naming the first differing address and its object
    real = gate.reference_bytes

    def off_by_one(w: Workspace, built: bytes) -> tuple[bytes, bytes]:
        exp, act = real(w, built)
        return exp[:20] + bytes([exp[20] ^ 1]) + exp[21:], act

    monkeypatch.setattr(gate, "reference_bytes", off_by_one)
    capsys.readouterr()
    assert main(["build", "--static", str(ws.root)]) == 1
    out = capsys.readouterr().out
    assert "FAIL" in out and f"{hx(0x0801 + 18)} differs: object " in out


def test_a_web_name_of_a_cell_in_a_module_is_qualified_where_it_is_defined(
    tmp_path: Path,
) -> None:
    r, ws = _split(tmp_path)
    cell, site = r.sym("shared_table"), r.sym("play") + 8  # (`lda shared_table,y` in play)
    sem = _semantics(r)
    sem[f"d:{hx(cell)}"] = {"web": [{"web": 1, "label": "wave_list", "sites": [hx(site)]}]}
    ws.semantics_path.write_text(json.dumps(sem))
    pipeline.build(ws)
    name = Facts.load(ws).labels()[cell]
    assert f".label wave_list = common.{name}" in _src(ws, "variables")
    assert "lda wave_list,y" in _src(ws, "sound")
    assert pipeline.verify_workspace(ws).result.status is verify.Status.PASS


def test_the_packets_keep_the_text_they_were_keyed_on() -> None:
    from rc64.cpu.decode import decode  # noqa: PLC0415

    snap = run_snapshot("modules_split")
    f = Facts.load(snap.ws)
    at = snap.sym("init") + 2  # (`sta $fb`: a zero-page label inside the snapshot)
    ins = decode(f.image.read, at)
    assert source.Renderer(f).text(ins) == "sta zp_fb"
    assert source.Renderer(f, packet=True).text(ins) == "sta.zp zp_fb"
    r = run("modules_split")
    f = Facts.load(r.ws)
    ins = decode(f.image.read, r.sym("init") + 7)  # (`lda $0010,y`)
    assert source.Renderer(f, packet=True).text(ins) == "lda.absy zp_10,y"


@pytest.mark.parametrize("name", ["zp_fb", "dloop_like"])
def test_a_module_named_like_a_label_gets_another_namespace(tmp_path: Path, name: str) -> None:
    from rc64.semantics import setter  # noqa: PLC0415

    r, ws = _split(tmp_path)
    if name == "dloop_like":  # (a label inside another module; `zp_fb` is a global one)
        setter.apply(ws, "label", f"r:{hx(r.sym('draw'))}", name)
    sem = ws.semantics()
    for n, m in MODULES.items():
        if m == "sound":
            sem[f"r:{hx(r.sym(n))}"]["module"] = name
    ws.semantics_path.write_text(json.dumps(sem))
    pipeline.analyze(ws)
    pipeline.build(ws)
    assert f".filenamespace {name}_module" in _src(ws, name)
    assert f"jsr {name}_module." in _src(ws, "game")
    assert pipeline.verify_workspace(ws).result.status is verify.Status.PASS


def test_lint_reads_qualified_names(tmp_path: Path) -> None:
    """A clean source over several modules, and a fault written into a qualified operand."""
    from rc64 import lint  # noqa: PLC0415

    r, ws = _split(tmp_path)
    assert lint.workspace(ws) == []
    at = r.sym("shared_table")
    p = ws.root / "src" / "display.asm"
    text = p.read_text()
    tool = Facts.load(ws).labels()[at]
    assert f"common.{tool}" in text
    sem = {**json.loads(ws.semantics_path.read_text()), f"d:{hx(at)}": {"label": "tbl__both"}}
    named = {(x.code, x.text) for x in lint.workspace(ws, Facts.load(ws).with_semantics(sem))}
    assert ("tool_name_answered", tool) in named
    p.write_text(text.replace(f"common.{tool}", f"${at:04X}"))
    assert ("raw_address", f"${at:04X}") in {(x.code, x.text) for x in lint.workspace(ws)}


def test_a_formula_names_a_base_in_another_module_with_its_module() -> None:
    """A computed table (render/fills.py) whose base is a label of another module: the expression
    is written with the qualified name, and checked against the image under it."""
    d = {
        "object": "d:$2000", "form": "words", "family": "stride", "functions": [],
        "params": {"base": 0x3000, "step": 40}, "named_base": "$3000", "comment": "",
    }  # fmt: skip
    image = {0x2000 + k: b for i in range(8) for k, b in ((2 * i, 40 * i), (2 * i + 1, 0x30))}
    image |= {0x200E: 0x18, 0x200F: 0x31}  # (7 * 40 carries)
    named = {0x2000: "rows", 0x3000: "tiles"}
    written: list[str] = []
    r = SimpleNamespace(
        f=SimpleNamespace(memo={"fills": {"d:$2000": (d, "words")}}, of=lambda _t: []),
        internal={0x2000, 0x3000}, named=named, img=SimpleNamespace(read=lambda a: image[a]),
        q=lambda a: f"display.{named[a]}" if a == 0x3000 else named[a],
        label_line=lambda *_: None, line=lambda _o, _f, text, *_: written.append(text),
    )  # fmt: skip
    obj = SimpleNamespace(id="d:$2000", data={"start": "$2000", "end": "$2010"})
    assert fills.write(r, None, "src/game.asm", obj)
    assert written == [".fillword 8, display.tiles + 40*i"]


def _in_modules(name: str, modules: dict[str, str], tmp_path: Path) -> tuple[Ran, Workspace]:
    r = run(name)
    shutil.copytree(r.ws.root, tmp_path / "ws")
    ws = Workspace(tmp_path / "ws")
    arch = [{"name": m, "title": m, "purpose": "x"} for m in dict.fromkeys(modules.values())]
    sem: dict[str, Any] = {"_version": 2, "_program": {"architecture": {"modules": arch}}}
    for routine, m in modules.items():
        sem[f"r:{hx(r.sym(routine))}"] = {"module": m}
    ws.semantics_path.write_text(json.dumps(sem))
    pipeline.build(ws)
    return r, ws


def test_constants_and_address_halves_across_modules(tmp_path: Path) -> None:
    from rc64 import gate, lint  # noqa: PLC0415

    parts = {"start": "game", "by_cell": "messages", "show": "messages", "handler": "raster"}
    r, ws = _in_modules("named_constants", parts, tmp_path)
    handler = Facts.load(ws).labels()[r.sym("handler")]
    game, const = _src(ws, "game"), _src(ws, "const")
    # a constant is global: no module name before it, in either tree
    assert ".const MSG_PRESS_FIRE_WHEN_READY = 1" in const and "filenamespace" not in const
    assert "lda #MSG_PRESS_FIRE_WHEN_READY" in game
    assert "lda #MSG_PRESS_FIRE_WHEN_READY" in _src(ws, "messages")
    assert f"lda #<raster.{handler}" in game and f"ldx #>raster.{handler}" in game
    orig = ws.build_dir / "orig" / "src"
    assert (orig / "const.asm").read_text() == const
    assert "lda #MSG_PRESS_FIRE_WHEN_READY" in (orig / "game.asm").read_text()
    assert pipeline.verify_workspace(ws).result.status is verify.Status.PASS
    assert not lint.workspace(ws)
    # the static build holds no answer, and what a value is called is one
    rep = gate.build_static(ws)
    assert rep.result.status is verify.Status.PASS
    text = "".join(p.read_text() for p in rep.root.rglob("*.asm"))
    assert "MSG_" not in text and ".const" not in text


def test_a_base_below_a_table_of_another_module(tmp_path: Path) -> None:
    r, ws = _in_modules("index_top_bit", {"start": "game", "paint": "display"}, tmp_path)
    table = Facts.load(ws).labels()[r.sym("colours")]
    assert f"lda common.{table} - $80,y" in _src(ws, "display")
    assert pipeline.verify_workspace(ws).result.status is verify.Status.PASS

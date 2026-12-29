"""The export under `docs/assets/`: its place, its scale, the gallery, and the move from the
root `assets/` directory of earlier builds."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64 import pipeline, toolchain, verify
from rc64.facts import Facts
from rc64.render import assets, manifest, png, previews, registry, source
from rc64.store.workspace import Workspace

pytestmark = needs_kickass


def fresh(name: str, tmp_path: Path) -> tuple[Ran, Workspace]:
    r = run(name)
    assert r.gate == "PASS"
    shutil.copytree(r.ws.root, tmp_path / "ws")
    return r, Workspace(tmp_path / "ws")


def test_the_export_lives_under_docs_and_the_source_stands_without_it(tmp_path: Path) -> None:
    r, ws = fresh("sprites_vic", tmp_path)
    assert not (ws.root / "assets").exists()
    assert {p.name for p in ws.root.iterdir() if p.is_file()} == {"main.asm"}
    assert sorted((ws.root / "docs" / "assets").glob("*.png"))
    # without the export the source still assembles to the same bytes; only the asset check
    # has something to say
    shutil.rmtree(ws.root / "docs" / "assets")
    wv = pipeline.verify_workspace(ws)
    assert wv.result.sha256 == verify.sha256(r.prg) and not wv.attributed
    assert wv.assets and all(a["problem"] == "missing" for a in wv.assets)


def test_a_hand_kept_assets_directory_is_assembled(tmp_path: Path) -> None:
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "font.bin").write_bytes(bytes(range(8)))
    (tmp_path / "main.asm").write_text('*= $1000\nlda #0\nrts\n.import binary "assets/font.bin"\n')
    b = toolchain.assemble(tmp_path / "main.asm", tmp_path / "out", toolchain.WORKSPACE_IGNORED)
    assert b.prg is not None and b.prg.read_bytes()[-8:] == bytes(range(8))


def test_a_root_export_of_an_older_build_is_removed_and_docs_are_kept(tmp_path: Path) -> None:
    _r, ws = fresh("sprites_vic", tmp_path)
    man = manifest.load(ws.root)
    assert man is not None
    old = ws.root / "assets" / "old.png"
    old.parent.mkdir()
    old.write_bytes(b"x")
    man["files"].append({"path": "assets/old.png", "sha256": "0" * 64, "kind": "asset"})
    (ws.root / "build" / "manifest.json").write_text(json.dumps(man))
    note = ws.root / "docs" / "notes.md"
    note.write_text("mine\n")
    rep = pipeline.build(ws)
    assert "assets/old.png" in rep.removed and not (ws.root / "assets").exists()
    assert note.read_text() == "mine\n" and (ws.root / "docs" / "ASSETS.md").is_file()


def test_previews_are_drawn_at_a_legible_scale() -> None:
    r = run("sprites_vic")
    facts = Facts.load(r.ws)
    out = source.Renderer(facts).plan_only()
    a = assets.Assets(facts, out.items, out.names)
    it = next(it for it in a.items if a.previews.get(it.id, {}).get("generator") == "sprites")
    p = a.previews[it.id]
    small = previews.sprites(a.bytes_of(it.start, it.end), p)
    pic = a.picture(it)
    assert pic is not None
    w, h, rows = png.read(pic)
    assert (w, h) == (3 * len(small[0]), 3 * len(small))
    for y in range(len(small)):
        for x in range(len(small[0])):
            block = {rows[3 * y + dy][3 * x + dx] for dy in range(3) for dx in range(3)}
            assert block == {small[y][x]}
    k = run("bitmap_koala")
    sizes = {png.read(f.read_bytes())[:2] for f in (k.ws.root / "docs" / "assets").glob("*.png")}
    assert (640, 400) in sizes
    assert "scale 3x" in (r.ws.root / "docs" / "ASSETS.md").read_text()


def test_the_gallery_lists_every_export_in_address_order() -> None:
    r = run("sprites_vic")
    md = (r.ws.root / "docs" / "ASSETS.md").read_text()
    man = manifest.load(r.ws.root)
    assert man is not None
    assert any(f["path"] == "docs/ASSETS.md" and f["kind"] == "doc" for f in man["files"])
    links = re.findall(r"\]\(([^)]+)\)", md)
    assert links and all((r.ws.root / "docs" / lk).exists() for lk in links)
    heads = re.findall(r"^## \S+ `\$([0-9A-F]{4})-", md, re.M)
    assert heads and heads == sorted(heads)
    assert "![" in md and "| colors |" in md
    for f in man["files"]:
        if f["kind"] == "asset":
            assert f["path"].removeprefix("docs/") in links
    assert any(lk.startswith("../src/data/") for lk in links)


def test_the_gallery_for_a_tune_and_for_nothing(tmp_path: Path) -> None:
    m = run("music_known")
    md = (m.ws.root / "docs" / "ASSETS.md").read_text()
    assert "| init | `$" in md and "| play | `$" in md and ".sid)" in md and "![" not in md
    _r, ws = fresh("calls_three", tmp_path)
    assert not (ws.root / "docs" / "ASSETS.md").exists()
    assert not (ws.root / "docs" / "assets").exists()
    man = manifest.load(ws.root)
    assert man is not None
    ws.docs_dir.mkdir(exist_ok=True)
    (ws.docs_dir / "ASSETS.md").write_text("old\n")
    man["files"].append({"path": "docs/ASSETS.md", "sha256": "0" * 64, "kind": "doc"})
    (ws.root / "build" / "manifest.json").write_text(json.dumps(man))
    rep = pipeline.build(ws)
    assert "docs/ASSETS.md" in rep.removed and not (ws.docs_dir / "ASSETS.md").exists()


def test_the_gallery_runs_after_the_assets() -> None:
    def nothing(_ctx: dict[str, object]) -> None:
        return None

    entries = [
        registry.Entry("manifest", 1, frozenset({"doc_files"}), frozenset({"m"}), nothing),
        registry.Entry("gallery_emit", 1, frozenset(), frozenset({"doc_files"}), nothing),
    ]
    with pytest.raises(registry.RegistryError, match="manifest needs 'doc_files'.*gallery_emit"):
        registry.check(entries, frozenset({"facts"}))

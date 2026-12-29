"""The emitters `rc64 build` runs, in order: the source trees (readable at the root, orig under
`build/orig/`), the assets, the proof of the loops and macros, the asset gallery,
the orig `main.asm` header from the memory map, and the manifests that bind them."""

from __future__ import annotations

from typing import Any

from rc64.render import assets, layout, manifest, memory_map, output, repeat_proof, source, tree
from rc64.render.registry import Entry

GIVEN = frozenset({"facts", "workspace"})


def _source_tree(ctx: dict[str, Any]) -> None:
    ctx["output"] = source.Renderer(ctx["facts"]).render(ctx["title"])


def _assets(ctx: dict[str, Any]) -> None:
    out = ctx["output"]
    blobs = manifest.source_blobs(out.binaries)
    a = assets.Assets(ctx["facts"], out.items, out.names)
    blobs.update(a.blobs())
    ctx["assets"] = a
    ctx["blobs"] = blobs


def _repeats(ctx: dict[str, Any]) -> None:
    out = ctx["output"]
    repeat_proof.prove(out, manifest.source_blobs(out.binaries), ctx["facts"].image)


def _gallery(ctx: dict[str, Any]) -> None:
    md = ctx["assets"].gallery(ctx["title"], ctx["blobs"])
    if md is not None:
        ctx["blobs"][assets.GALLERY] = (md.encode(), "doc", {})


def _header(ctx: dict[str, Any]) -> None:
    out = ctx["output"]
    m = memory_map.build(ctx["facts"], out.items, out.names)
    lines = out.orig["main.asm"]
    at = lines.index(output.MAP_MARK)
    lines[at : at + 1] = memory_map.header(ctx["facts"], m, out.names)
    ctx["memory_map"] = m


def _manifest(ctx: dict[str, Any]) -> None:
    out = ctx["output"]
    root = ctx["workspace"].source_root
    clean = ctx["facts"].meta.get("clean")  # (the clean version: `rc64.clean.view`)
    if clean:
        same = output.ASSEMBLES.format(ctx["title"])
        out.files["main.asm"] = [f"// The program of {ctx['title']}, without what docs/REMOVED.md "
                                 "lists." if ln == same else ln
                                 for ln in out.files["main.asm"]]  # fmt: skip
        if tree.RESOURCES in out.files:
            out.files[tree.RESOURCES] = [
                ln.replace(output.PLACED, "") if ln.startswith("// ") else ln
                for ln in out.files[tree.RESOURCES]
            ]
    if clean and clean["close"]:
        ps = layout.close(out.pieces, clean["gone"], clean["unset"])
        out.files[layout.FILE] = layout.text(ctx["title"], ps)
    ctx["written"] = manifest.write(root, out.files, ctx["blobs"], out.linemap)
    orig = root / manifest.ORIG
    blobs = manifest.source_blobs(out.binaries)
    ctx["orig"] = manifest.write(orig, out.orig, blobs, out.orig_linemap, meta=orig)


EMITTERS = [
    Entry("source_tree", 1, frozenset({"facts"}), frozenset({"source_files"}), _source_tree),
    Entry(
        "assets_emit", 1, frozenset({"facts", "source_files"}), frozenset({"asset_files"}), _assets
    ),
    Entry(
        "repeats_proof",
        1,
        frozenset({"facts", "source_files"}),
        frozenset({"proven"}),
        _repeats,
    ),
    Entry("gallery_emit", 1, frozenset({"asset_files"}), frozenset({"doc_files"}), _gallery),
    Entry(
        "memory_map_header",
        1,
        frozenset({"facts", "source_files", "proven"}),
        frozenset({"header"}),
        _header,
    ),
    Entry(
        "manifest",
        1,
        frozenset({"workspace", "source_files", "asset_files", "doc_files", "header"}),
        frozenset({"manifest"}),
        _manifest,
    ),
]

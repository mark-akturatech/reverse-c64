"""The byte gate on a workspace's rendered trees, and the static build.

`rc64 verify` assembles the orig tree (`build/orig/`) and compares it with the reference bytes:
SHA, warnings, drift assertions and attribution through the orig line map, the assets. It then
assembles the readable tree at the root, which must give the same bytes with no warning; a
difference there is attributed through the readable line map. The label files (`build/main.vs`,
`build/main.dbg`, `build/main.sym`) come from the readable assembly, and `build/verify.json`
binds the digests of both trees.
"""

from __future__ import annotations

import json
import shutil
import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from rc64 import toolchain, verify
from rc64.analyze.util import parse_hex
from rc64.facts import Facts
from rc64.load import crt, formats, mondump, sid
from rc64.render import manifest, prose, repeat_proof, source
from rc64.store.workspace import Workspace

LABEL_FILES = ("main.vs", "main.dbg", "main.sym")


@dataclass
class WorkspaceVerify:
    result: verify.VerifyResult
    attributed: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    masked: bool = False
    assets: list[dict[str, Any]] = field(default_factory=list)
    source_changed: list[str] = field(default_factory=list)
    readable: dict[str, Any] = field(default_factory=dict)  # the readable tree's own result


def reference_bytes(ws: Workspace, built: bytes) -> tuple[bytes, bytes]:
    """(expected, actual) for the gate. A PRG compares whole. A snapshot compares all 64 KB of
    RAM: the source emits every byte (the program, then RAM it does not own as it is), so the
    gate proves nothing was lost whatever the classification."""
    proj = ws.project()
    data = ws.input_path.read_bytes()
    if proj["format"] in ("prg",):
        return data, built
    if proj.get("container"):
        return ws.program_path.read_bytes(), built  # a disk or tape image's boot file
    if proj["format"] == "sid":
        return sid.program(data), built  # the data part: the header is not the program
    if proj["format"] == "mondump":
        return mondump.program(data), built  # every byte the dump holds, gaps as zeros
    img = formats.load(ws.input_path, data)
    if img.cart is not None:
        # a cartridge: the assembled bytes go back into the original container (the CRT header
        # and chip packets, or nothing for a raw dump) and the whole file is compared
        mem = bytearray(0x10000)
        if len(built) >= 2:
            base = built[0] | built[1] << 8
            body = built[2 : 2 + 0x10000 - base]
            mem[base : base + len(body)] = body
        return data, crt.rebuild(img.cart, data, bytes(mem))
    exp = bytes([0, 0]) + bytes(img.read(a) for a in range(0x10000))
    return exp, built


def verify_workspace(ws: Workspace) -> WorkspaceVerify:
    if not ws.main_asm.is_file():
        return WorkspaceVerify(
            verify.VerifyResult(verify.Status.ERROR, errors=["no main.asm: run `rc64 build`"])
        )
    orig_main = ws.source_root / manifest.ORIG / "main.asm"
    if not orig_main.is_file():
        return WorkspaceVerify(verify.VerifyResult(verify.Status.ERROR, errors=[
            "no build/orig/main.asm (built before the orig tree): run `rc64 build`"]))  # fmt: skip
    with tempfile.TemporaryDirectory(prefix="rc64-ws-verify-") as tmp:
        try:
            b = toolchain.assemble(orig_main, Path(tmp) / "orig", toolchain.WORKSPACE_IGNORED)
            rb = toolchain.assemble(ws.main_asm, Path(tmp) / "readable",
                                    toolchain.WORKSPACE_IGNORED)  # fmt: skip
        except toolchain.ToolchainError as exc:
            return WorkspaceVerify(verify.VerifyResult(verify.Status.ERROR, errors=[str(exc)]))
        if not b.ok or b.prg is None:
            return WorkspaceVerify(
                verify.VerifyResult(verify.Status.ERROR, errors=b.errors, build=b)
            )
        built = b.prg.read_bytes()
        readable = rb.prg.read_bytes() if rb.ok and rb.prg is not None else None
        ws.build_dir.mkdir(exist_ok=True)
        (ws.build_dir / "main.prg").write_bytes(built)
        for src, name in ((rb.dbg, "main.dbg"), (rb.vs, "main.vs"), (rb.sym, "main.sym")):
            (ws.build_dir / name).unlink(missing_ok=True)
            if src is not None:
                shutil.copyfile(src, ws.build_dir / name)
        _add_local_labels(ws)
    exp, act = reference_bytes(ws, built)
    fmt = ws.project()["format"]
    if fmt in ("crt", "cartrom"):
        # the runnable output of a cartridge is the cartridge: attach it (x64sc -cartcrt)
        (ws.build_dir / ("main.crt" if fmt == "crt" else "main.bin")).write_bytes(act)
    res = verify.compare(exp, act)
    res.build = b
    wv = WorkspaceVerify(res, warnings=list(b.warnings), masked=False)
    if b.warnings and res.status is verify.Status.PASS:
        res.status = verify.Status.FAIL
    if res.diffs:
        wv.attributed = attribute(ws, res.diffs, ws.source_root / manifest.ORIG / "linemap.json")
    wv.readable = _readable(ws, rb, built, readable)
    if wv.readable["status"] != "identical" and res.status is verify.Status.PASS:
        res.status = verify.Status.FAIL
    # the exported assets are copies of image bytes: each is checked besides the source
    wv.assets = bad_assets(ws)
    if wv.assets and res.status is verify.Status.PASS:
        res.status = verify.Status.FAIL
    digest, changed = manifest.current(ws.source_root)
    orig = ws.source_root / manifest.ORIG
    orig_digest, orig_changed = manifest.current(orig, orig)
    man = manifest.load(ws.source_root)
    wv.source_changed = (changed + [f"{manifest.ORIG}/{p}" for p in orig_changed]
                         if man is not None else [])  # fmt: skip
    labels = []
    for name in LABEL_FILES:
        # label files describe the build that passed; after any other result they are removed
        if res.status is verify.Status.PASS and (ws.build_dir / name).is_file():
            labels.append(f"build/{name}")
        else:
            (ws.build_dir / name).unlink(missing_ok=True)
    (ws.build_dir / "verify.json").write_text(
        json.dumps(
            {
                "status": res.status.name,
                "sha256": res.sha256,
                "warnings": b.warnings,
                "diffs": wv.attributed,
                "assets": wv.assets,
                "source_digest": digest,
                "orig_digest": orig_digest,
                "source_changed": wv.source_changed,
                "readable": wv.readable,
                "labels": labels,
            },
            indent=1,
        )
        + "\n"
    )
    return wv


def _add_local_labels(ws: Workspace) -> None:
    """KickAssembler exports no multi-label: each goes to `main.vs` under its flat name, from the
    readable line map."""
    vs, lm = ws.build_dir / "main.vs", ws.build_dir / "linemap.json"
    if vs.is_file() and lm.is_file():
        rows = [m for m in json.loads(lm.read_text()) if m.get("name")]
        text = "".join(f"al C:{m['start'][1:].lower()} .{m['name']}\n" for m in rows)
        old = vs.read_text()
        vs.write_text(old + ("" if not old or old.endswith("\n") else "\n") + text)


def _readable(
    ws: Workspace, rb: toolchain.BuildResult, built: bytes, got: bytes | None
) -> dict[str, Any]:
    """The readable tree against the orig tree's bytes: `identical`, `error`, `warnings` or
    `differs` (with the differences attributed through the readable line map)."""
    if got is None:
        return {"status": "error", "errors": rb.errors[:10]}
    if got != built:
        diffs = verify.compare(built, got).diffs
        return {"status": "differs", "diffs": attribute(ws, diffs, ws.build_dir / "linemap.json")}
    if rb.warnings:
        return {"status": "warnings", "warnings": rb.warnings[:10]}
    return {"status": "identical"}


def bad_assets(ws: Workspace) -> list[dict[str, Any]]:
    """Asset files that no longer hold the image bytes of their object."""
    man = manifest.load(ws.source_root)
    if man is None:
        return []
    img = formats.load(ws.input_path, boot=ws.boot)
    out = []
    for f in man["files"]:
        if f.get("kind") != "asset" or "start" not in f:
            continue
        s, e = parse_hex(f["start"]), parse_hex(f["end"])
        want = bytes(img.read(a) for a in range(s, e))
        p = ws.source_root / f["path"]
        got = p.read_bytes()[int(f.get("skip", 0)) :] if p.is_file() else None
        if got != want:
            out.append(
                {
                    "file": f["path"],
                    "object": f.get("object"),
                    "problem": "missing" if got is None else "differs from the input bytes",
                }
            )
    return out


def source_state(ws: Workspace) -> str | None:
    """None when the tree is the one the last gate assembled, else what differs."""
    p = ws.build_dir / "verify.json"
    if not p.is_file():
        return None
    v = json.loads(p.read_text())
    digest, _changed = manifest.current(ws.source_root)
    if v.get("source_digest") and digest and v["source_digest"] != digest:
        return "source changed since"
    orig = ws.source_root / manifest.ORIG
    digest, _changed = manifest.current(orig, orig)
    if v.get("orig_digest") and digest and v["orig_digest"] != digest:
        return "source changed since"
    return None


def attribute(
    ws: Workspace, diffs: list[verify.Diff], lm_path: Path | None = None
) -> list[dict[str, Any]]:
    """Each differing byte with the object, file and line behind it (a line map's byte entries;
    label entries, whose start equals their end, never match)."""
    lm_path = lm_path or ws.build_dir / "linemap.json"
    lm = json.loads(lm_path.read_text()) if lm_path.is_file() else []
    here = lm_path.parent
    prefix = "" if here == ws.build_dir else f"{here.relative_to(ws.source_root)}/"
    out = []
    for d in diffs:
        if not d.address.startswith("$"):
            out.append(
                {
                    "address": d.address,
                    "expected": d.expected,
                    "actual": d.actual,
                    "object": None,
                    "file": None,
                    "line": None,
                }
            )
            continue
        a = parse_hex(d.address)
        hit = next((m for m in lm if parse_hex(m["start"]) <= a < parse_hex(m["end"])), None)
        out.append(
            {
                "address": d.address,
                "expected": d.expected,
                "actual": d.actual,
                "object": hit and hit["object"],
                "file": hit and prefix + hit["file"],
                "line": hit and hit["line"],
                "dropped": d.actual is None,
                "extra": d.expected is None,
            }
        )
    return out


@dataclass
class StaticReport:
    root: Path
    result: verify.VerifyResult
    attributed: list[dict[str, Any]] = field(default_factory=list)
    files: int = 0


def build_static(ws: Workspace) -> StaticReport:
    """`rc64 build --static`: the facts alone rendered in readable form into `build/static/`
    (no semantics and no named constants: every label a person or model named takes its tool
    name, or is left out when the tools gave none), assembled and compared with the reference
    bytes. Nothing outside `build/static/` changes."""
    facts = Facts.load(ws, moves=True)
    labels = [*facts.of("label"), *facts.of("label_under_io")]
    taken = {str(r.data["name"]).upper() for r in labels if r.data.get("tier") != "human"}
    back = {}  # a name a person or model gave -> the tool name it replaced
    for r in labels:
        if r.data.get("tier") == "human" and r.data.get("tool_name"):
            back[str(r.data["name"])] = str(r.data["tool_name"])
    recs = []
    for r in facts.records:
        if r.type in ("annotation", "note") and back:  # (notes the finish stage wrote with names)
            r = replace(r, data={**r.data, "text": prose.renamed(str(r.data["text"]), back)})
        if r.type in ("label", "label_under_io") and r.data.get("tier") == "human":
            tool = r.data.get("tool_name")
            if not tool:
                continue  # (no tool ever named it: nothing refers to it by name)
            if str(tool).upper() in taken:
                tool = f"{tool}_{r.data['addr'][1:].lower()}"
            taken.add(str(tool).upper())
            r = replace(r, data={**r.data, "name": tool, "tier": "auto"})
        recs.append(r)
    alone = source.Renderer(Facts(recs, facts.meta, facts.image, {}))
    out = alone.render(ws.input_path.name, named=False)  # (what a value is called is an answer)
    repeat_proof.prove(out, manifest.source_blobs(out.binaries), facts.image)
    root = ws.build_dir / "static"
    manifest.write(root, out.files, manifest.source_blobs(out.binaries), out.linemap, meta=root)
    with tempfile.TemporaryDirectory(prefix="rc64-static-") as tmp:
        b = toolchain.assemble(root / "main.asm", Path(tmp), toolchain.WORKSPACE_IGNORED)
        if not b.ok or b.prg is None:
            res = verify.VerifyResult(verify.Status.ERROR, errors=b.errors, build=b)
            return StaticReport(root, res, files=len(out.files))
        exp, act = reference_bytes(ws, b.prg.read_bytes())
    res = verify.compare(exp, act)
    if b.warnings and res.status is verify.Status.PASS:
        res.status = verify.Status.FAIL
    rep = StaticReport(root, res, files=len(out.files))
    if res.diffs:
        rep.attributed = attribute(ws, res.diffs, root / "linemap.json")
    return rep

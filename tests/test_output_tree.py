"""The rendered tree: placement, drift assertions, manifest, gate digest, labels, assets."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64 import audit, pipeline, verify
from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.render import datafiles, manifest, png, registry, source, tree
from rc64.store.workspace import Workspace

pytestmark = needs_kickass


def fresh(name: str, tmp_path: Path) -> tuple[Ran, Workspace]:
    """A private copy of a test program's workspace (the shared one is never edited)."""
    r = run(name)
    assert r.gate == "PASS"
    shutil.copytree(r.ws.root, tmp_path / "ws")
    return r, Workspace(tmp_path / "ws")


def test_registry_names_both_entries_when_the_order_is_wrong() -> None:
    def nothing(_ctx: dict[str, object]) -> None:
        return None

    entries = [
        registry.Entry("manifest", 1, frozenset({"asset_files"}), frozenset({"m"}), nothing),
        registry.Entry("assets_emit", 1, frozenset(), frozenset({"asset_files"}), nothing),
    ]
    with pytest.raises(registry.RegistryError, match="manifest needs 'asset_files'.*assets_emit"):
        registry.check(entries, frozenset({"facts"}))
    registry.check(entries[::-1], frozenset({"facts"}))


def test_the_plan_covers_every_loaded_byte_once() -> None:
    r = run("detectors")
    facts = Facts.load(r.ws)
    out = source.Renderer(facts).plan_only()
    assert sum(it.end - it.start for it in out.items) == len(r.prg) - 2
    files = {it.file for it in out.items}
    assert "src/program.asm" in files and not any(f.startswith("unprocessed/") for f in files)
    cut = [it for it in out.items if it.id != out.items[3].id]
    with pytest.raises(tree.PlanError, match="is in no object"):
        tree.check(facts, cut)
    out.items[3].end += 1
    want = re.escape(f"{out.items[4].id} at ") + ".*" + re.escape(f"overlaps {out.items[3].id}")
    with pytest.raises(tree.PlanError, match=want):
        tree.check(facts, out.items)


def _lines(lines: list[str], drop: tuple[str, ...]) -> list[str]:
    return [ln for ln in lines if ln and not ln.startswith(drop)]


def test_every_object_has_a_drift_assertion_and_lines_carry_addresses() -> None:
    r = run("two_callers_01")
    text = (r.ws.root / "build" / "orig" / "src" / "program.asm").read_text()
    for o in r.of("object"):
        if o.data["class"] in ("code", "data"):
            assert f'.errorif * != {o.data["start"]}, "drift at {o.id}' in text
    start = r.sym("start")
    line = next(
        ln
        for ln in text.splitlines()
        if ln.rstrip().endswith(tuple("0123456789ABCDEF")) and f"{hx(start)}: " in ln
    )
    assert line.startswith("    ") and "//" in line
    # the readable tree is the orig tree without the audit lines and columns
    readable = (r.ws.root / "src" / "program.asm").read_text().splitlines()
    want = []
    for ln in text.splitlines():
        if ln.startswith(".errorif") or re.fullmatch(r"// \$[0-9A-F]{4}", ln):
            continue
        ln = re.sub(r"^// \$[0-9A-F]{4}(-\$[0-9A-F]{4})?: ", "// ", ln)
        if ln.startswith("    ") and "//" in ln:
            ln = re.sub(r"\s*\$[0-9A-F]{4}(: [0-9A-F]{2}( [0-9A-F]{2})*)?$", "", ln)
            ln = ln.removesuffix("//").rstrip()
        want.append(ln)
    # (the orig tree places its runs by address, the readable tree by the pieces of its layout)
    layout = (r.ws.root / "src" / "layout.asm").read_text()
    pieces = [ln for ln in readable if ln.startswith(".segment ")]
    assert all(f".segmentdef {ln.split()[1]} [" in layout for ln in pieces) and len(pieces) == 2
    assert not any(ln.startswith("*=") for ln in readable)
    drop = ("*=", ".segment ")
    assert _lines(readable, drop) == _lines(want, drop)
    assert ".errorif" not in "\n".join(readable)
    main = r.ws.main_asm.read_text()
    assert '#import "src/io.asm"' in main and '#import "src/program.asm"' in main
    assert main.index("src/variables.asm") < main.index("src/program.asm")


def test_a_shifted_object_fails_at_assembly_naming_it(tmp_path: Path) -> None:
    _r, ws = fresh("two_callers_01", tmp_path)
    for p in (ws.root / "src" / "program.asm", ws.root / "build" / "orig" / "src" / "program.asm"):
        lines = p.read_text().splitlines()
        at = next(i for i, ln in enumerate(lines) if ln.startswith("    ") and "rts" in ln)
        lines.insert(at, "    nop")
        p.write_text("\n".join(lines) + "\n")
    wv = pipeline.verify_workspace(ws)
    assert wv.result.status is verify.Status.ERROR  # (the orig tree's drift assertion)
    assert any("drift at" in e for e in wv.result.errors)


def test_an_edit_to_the_readable_tree_fails_naming_its_line(tmp_path: Path) -> None:
    _r, ws = fresh("two_callers_01", tmp_path)
    p = ws.root / "src" / "program.asm"
    lines = p.read_text().splitlines()
    at = next(i for i, ln in enumerate(lines) if re.match(r"    (lda|ldx|ldy) #\$", ln))
    first = lines[at].split("#$", 1)[1][:2]
    lines[at] = lines[at].replace(f"#${first}", "#$00" if first != "00" else "#$01", 1)
    p.write_text("\n".join(lines) + "\n")
    wv = pipeline.verify_workspace(ws)
    assert wv.result.status is verify.Status.FAIL and not wv.attributed  # (the orig tree passes)
    assert wv.readable["status"] == "differs"
    (d,) = wv.readable["diffs"]
    assert (d["file"], d["line"]) == ("src/program.asm", at + 1) and d["object"]
    assert not (ws.build_dir / "main.vs").exists()


def test_an_old_build_without_the_orig_tree_asks_for_a_build(tmp_path: Path) -> None:
    _r, ws = fresh("two_callers_01", tmp_path)
    shutil.rmtree(ws.root / "build" / "orig")
    wv = pipeline.verify_workspace(ws)
    assert wv.result.status is verify.Status.ERROR and "rc64 build" in wv.result.errors[0]


def test_externals_go_to_io_and_variables_and_zero_page_is_a_label() -> None:
    r = run("call_rom")
    io = (r.ws.root / "src" / "io.asm").read_text()
    assert ".label CHROUT = $FFD2" in io and "//" in io.split("CHROUT = $FFD2")[1].splitlines()[0]
    r = run("paged_copy")
    var = (r.ws.root / "src" / "variables.asm").read_text()
    zp = [
        ln
        for ln in var.splitlines()
        if ln.startswith(".label")
        and ln.split("= $")[1][:2].isalnum()
        and len(ln.split("= $")[1].split()[0]) == 2
    ]
    assert zp, var
    const = (r.ws.root / "src" / "const.asm").read_text()
    assert const.count("no value of this program has a name") == 1


def test_a_module_in_semantics_moves_the_routine_and_not_a_byte(tmp_path: Path) -> None:
    r, ws = fresh("calls_three", tmp_path)
    rid = sorted(x.id for x in r.of("routine"))[-1]
    ws.semantics_path.write_text(json.dumps({"_version": 2, rid: {"module": "irq"}}))
    pipeline.build(ws)
    assert (ws.root / "src" / "irq.asm").is_file()
    assert rid.split(":")[1] in (ws.root / "build" / "orig" / "src" / "irq.asm").read_text()
    # the code no record places is in `common`; with two modules each is a namespace
    assert not (ws.root / "src" / "program.asm").exists()
    common = (ws.root / "src" / "common.asm").read_text()
    assert ".filenamespace common" in common and "jsr irq." in common
    wv = pipeline.verify_workspace(ws)
    assert wv.result.status is verify.Status.PASS
    assert (ws.build_dir / "main.prg").read_bytes() == r.prg
    # unassigning removes the file this build no longer writes, and nothing else
    (ws.root / "notes.txt").write_text("mine")
    ws.semantics_path.write_text("{}")
    rep = pipeline.build(ws)
    assert "src/irq.asm" in rep.removed and not (ws.root / "src" / "irq.asm").exists()
    assert "src/common.asm" in rep.removed and (ws.root / "src" / "program.asm").is_file()
    assert (ws.root / "notes.txt").read_text() == "mine"
    ws.semantics_path.write_text(json.dumps({"_version": 2, rid: {"module": "variables"}}))
    with pytest.raises(tree.PlanError, match="not a usable file name"):
        pipeline.build(ws)


def test_the_gate_is_bound_to_the_source_digest(tmp_path: Path) -> None:
    _r, ws = fresh("two_callers_01", tmp_path)
    assert pipeline.verify_workspace(ws).result.status is verify.Status.PASS
    v = json.loads((ws.build_dir / "verify.json").read_text())
    man = manifest.load(ws.root)
    assert man is not None and v["source_digest"] == man["digest"] and v["source_changed"] == []
    assert pipeline.source_state(ws) is None
    assert audit.ledger(ws)["totals"]["open"]["reproduces"] == 0
    orig = manifest.load(ws.root / "build/orig", ws.root / "build/orig")
    assert orig is not None and v["orig_digest"] == orig["digest"]
    p = ws.root / "src" / "program.asm"
    p.write_text(p.read_text() + "// a note\n")
    assert pipeline.source_state(ws) == "source changed since"
    led = audit.ledger(ws)
    assert led["totals"]["open"]["reproduces"] == led["totals"]["objects"]
    assert "digest changed" in next(iter(led["obligations"].values()))["reproduces"]["reason"]
    wv = pipeline.verify_workspace(ws)
    assert wv.result.status is verify.Status.PASS and wv.source_changed == ["src/program.asm"]


def test_label_files_come_from_the_passing_assembly(tmp_path: Path) -> None:
    r, ws = fresh("calls_three", tmp_path)
    assert pipeline.verify_workspace(ws).result.status is verify.Status.PASS
    vs = (ws.build_dir / "main.vs").read_text()
    at = {}
    for ln in vs.splitlines():
        _al, addr, name = ln.split()
        at[name.lstrip(".")] = int(addr.split(":")[1], 16)
    lm = json.loads((ws.build_dir / "linemap.json").read_text())
    defined = {e["label"]: parse_hex(e["start"]) for e in lm if "label" in e}
    assert defined and all(e["start"] == e["end"] for e in lm if "label" in e)
    for lab in r.of("label"):
        if lab.data["internal"] and parse_hex(lab.data["addr"]) > 0xFF:
            name = lab.data["name"]
            if name in defined:  # (a label nothing uses is not printed)
                assert at.get(name) == parse_hex(lab.data["addr"]) == defined[name], lab.data
    dbg = (ws.build_dir / "main.dbg").read_text()
    paths = [
        ln.split(",", 1)[1] for ln in dbg.splitlines() if ln.strip()[:1].isdigit() and ".asm" in ln
    ]
    assert paths and all(p.startswith(str(ws.root)) or p.startswith("KickAss.jar") for p in paths)
    v = json.loads((ws.build_dir / "verify.json").read_text())
    assert v["labels"] == ["build/main.vs", "build/main.dbg", "build/main.sym"]
    assert ".label" in (ws.build_dir / "main.sym").read_text()
    p = ws.root / "src" / "program.asm"
    p.write_text(p.read_text().replace("rts", "rti", 1))
    assert pipeline.verify_workspace(ws).result.status is verify.Status.FAIL
    assert not (ws.build_dir / "main.vs").exists() and not (ws.build_dir / "main.dbg").exists()


def test_graphics_leave_the_modules_and_come_back_byte_identical(tmp_path: Path) -> None:
    r, ws = fresh("bitmap_koala", tmp_path)
    man = manifest.load(ws.root)
    assert man is not None
    bins = [
        f for f in man["files"] if f["path"].startswith("src/data/") and f["path"].endswith(".bin")
    ]
    assert bins and all(f["kind"] == "source" for f in bins)
    res = (ws.root / "src" / "resources.asm").read_text()
    orig = (ws.root / "build" / "orig" / "src" / "resources.asm").read_text()
    assert '.import binary "data/' in res and ".errorif * !=" in orig and ".errorif" not in res
    assert (ws.root / "build" / "orig" / "src" / "data").is_dir()
    assets_ = [f for f in man["files"] if f["kind"] == "asset"]
    img = Facts.load(ws).image
    for f in assets_:
        data = (ws.root / f["path"]).read_bytes()
        if f["path"].endswith(".bin"):
            s, e = parse_hex(f["start"]), parse_hex(f["end"])
            assert data == bytes(img.read(a) for a in range(s, e))
        elif f["path"].endswith(".png"):
            w, h, _rows = png.read(data)
            assert w > 0 and h > 0
    assert any(f["path"].endswith(".png") for f in assets_)
    before = {f["path"]: f["sha256"] for f in man["files"]}
    pipeline.build(ws)
    again = manifest.load(ws.root)
    assert again is not None and {f["path"]: f["sha256"] for f in again["files"]} == before
    # an asset altered by hand fails the gate by name although the source still matches
    victim = next(ws.root / f["path"] for f in assets_ if f["path"].endswith(".bin"))
    victim.write_bytes(b"\xff" + victim.read_bytes()[1:])
    wv = pipeline.verify_workspace(ws)
    assert wv.result.status is verify.Status.FAIL and not wv.attributed
    assert wv.assets[0]["file"] == str(victim.relative_to(ws.root)) and wv.assets[0]["object"]
    assert r.gate == "PASS"


def test_sprites_are_binary_rows_with_their_picture() -> None:
    r = run("sprites_stride54")
    files = sorted((r.ws.root / "src" / "data").glob("*.asm"))
    text = "\n".join(p.read_text() for p in files)
    rows = [ln for ln in text.splitlines() if ln.strip().startswith(".byte %")]
    assert rows and all(ln.count("%") == 3 for ln in rows)
    first = rows[0]
    bits = "".join(first.split(".byte ")[1].split()[0].replace("%", "").split(","))
    picture = first.split("// ")[1].split()[0]
    assert picture == bits.replace("0", ".").replace("1", "#") and "frame 0 (+0)" in first
    frames = [ln for ln in rows if "frame " in ln]
    assert len(rows) == 18 * len(frames)  # 54 bytes are 18 lines of 3


def test_text_is_text_only_where_it_maps_back() -> None:
    data = bytes([0xC1, 0xC2, 0x00, 0x41, 0xFF])
    units = list(datafiles.text_units(lambda a: data[a], 0, 5, "petscii_mixed"))
    assert units[0][:3] == (0, 2, '.text "AB"')
    assert units[1][:3] == (2, 3, ".byte $00")
    assert units[2][2] == '.text "a"' and units[3][2] == ".byte $FF"
    r = run("text_table")
    strings = sorted((r.ws.root / "src" / "data").glob("*_strings.asm"))
    assert (
        strings and '.encoding "' in strings[0].read_text() and ".text " in strings[0].read_text()
    )


def test_a_known_tune_is_exported_as_a_sid() -> None:
    r = run("music_known")
    sids = sorted((r.ws.root / "docs" / "assets").glob("*.sid"))
    assert len(sids) == 1
    data = sids[0].read_bytes()
    (m,) = r.of("signature_match")
    init, play = (parse_hex(m.data["entries"][k]) for k in ("init", "play"))
    assert data[:4] == b"PSID" and int.from_bytes(data[10:12], "big") == init
    assert int.from_bytes(data[12:14], "big") == play
    load = int.from_bytes(data[0x7C:0x7E], "little")
    body = data[0x7E:]
    assert body == r.prg[2 + load - 0x0801 :][: len(body)] and len(body) > 16
    sound = sorted((r.ws.root / "src" / "data").glob("sound_*.asm"))
    assert sound and ".byte " in sound[0].read_text()


def test_the_header_lists_raster_slots_when_there_is_a_chain() -> None:
    r = run("irq_chain_two")
    head = (r.ws.root / "build" / "orig" / "main.asm").read_text()
    assert "// Loaded: $0801-" in head and "// Raster interrupt slots" in head
    assert head.count("//   0  ") >= 1 and "#import" in head
    readable = r.ws.main_asm.read_text()
    assert "docs/MEMORY_MAP.md" in readable and "$0801" not in readable
    assert '#import "src/program.asm"' in readable


def test_an_exact_upstart_stub_is_the_macro_call() -> None:
    r = run("two_callers_01")
    text = (r.ws.root / "src" / "program.asm").read_text()
    start = r.sym("start")
    name = next(x.data["name"] for x in r.of("label") if parse_hex(x.data["addr"]) == start)
    assert f"    BasicUpstart2({name})" in text and r.gate == "PASS"
    # a stub the macro would not write byte for byte stays bytes
    r = run("basic_sys_expr")
    assert "BasicUpstart2(" not in r.main_asm() and r.gate == "PASS"
    # the digits behind SYS follow the label they name
    r = run("local_labels")
    assert (
        re.search(r"\.byte sys_digit\(\w+, 4, 0\), sys_digit\(", r.main_asm()) and r.gate == "PASS"
    )
    # and the assembler can work them out with a piece behind it that has a start address
    r = run("stub_digits_pinned")
    assert "sys_digit(" in r.main_asm() and "[start=$2000]" in (
        r.ws.root / "src" / "layout.asm").read_text() and r.gate == "PASS"  # fmt: skip


def test_gfx2png_draws_what_the_build_draws(tmp_path: Path) -> None:
    import subprocess  # noqa: PLC0415
    import sys  # noqa: PLC0415

    r = run("sprites_vic")
    pngs = sorted((r.ws.root / "docs" / "assets").glob("*.png"))
    assert pngs
    man = manifest.load(r.ws.root)
    assert man is not None
    oid = next(f["object"] for f in man["files"] if f["path"] == f"docs/assets/{pngs[0].name}")
    tool = Path(__file__).parents[1] / "tools" / "gfx2png.py"
    out = tmp_path / "x.png"
    cmd = [
        sys.executable,
        str(tool),
        "--workspace",
        str(r.ws.root),
        "--object",
        oid,
        "-o",
        str(out),
    ]
    subprocess.run(cmd, check=True)
    assert out.read_bytes() == pngs[0].read_bytes()


def test_the_adapter_reports_a_layout_that_does_not_sum() -> None:
    from rc64.render import splits  # noqa: PLC0415
    from rc64.store.records import Record  # noqa: PLC0415

    r = run("sprites_stride54")
    facts = Facts.load(r.ws)
    good = splits.read(facts)
    assert good.problems == [] and any(lay.has("sprite") for lay in good.layouts.values())
    victim = next(x for x in facts.of("layout") if x.data["source"] != "none")
    rows = [*victim.data["rows"], {"bytes": 2, "repeat": 1, "format": "hex"}]
    bad = Record(
        victim.id, victim.type, victim.authority, {**victim.data, "rows": rows}, victim.supports
    )
    facts._by_type["layout"] = [bad if x.id == victim.id else x for x in facts.of("layout")]
    got = splits.read(facts)
    assert victim.data["object"] not in got.layouts
    assert len(got.problems) == 1 and victim.data["object"] in got.problems[0]
    # the object then stays in its module as bytes
    items = tree.plan(facts, {})
    assert next(it for it in items if it.id == victim.data["object"]).form == "inline"


def test_computed_tables_are_listed_without_any_asset() -> None:
    r = run("table_formulas")
    md = (r.ws.root / "docs" / "ASSETS.md").read_text()
    part = md.split("## Computed tables")[1]
    rows = [ln for ln in part.splitlines() if ln.startswith("| `")]
    assert any("<noteFreqPal(i)" in ln and "low bytes" in ln for ln in rows)
    assert any("differ" in ln for ln in rows) == bool(r.of("table_near"))
    # a run of one value is no computed table
    assert not any("`$00`" in ln for ln in rows)

"""The parts of a disk (disk-parts): a workspace per file analysed, a code part over the program
that loads it (its bytes as `context`), calls into that program with its labels and summaries,
the entries the parts give back, the outer rounds, data parts never decoded, a separate program,
the gate per part and the container rebuilt byte for byte."""

from __future__ import annotations

import functools
import json
import shutil
import tempfile
from pathlib import Path

import pytest

from conftest import needs_kickass
from disk_writer import F, image, t64
from programs import assembled
from rc64 import pipeline
from rc64.analyze.load.context import Context
from rc64.analyze.state.summaries import Summary, after_call, describe_cell, from_record
from rc64.cli import main
from rc64.cpu import domain_abstract as d
from rc64.cpu.state import AState, Env
from rc64.load import disk, formats, roms
from rc64.store.records import Record
from rc64.store.workspace import Workspace


def facts(root: Path) -> list[Record]:
    return Workspace(root).read_facts()[0]


def get(root: Path, rid: str) -> Record | None:
    return next((r for r in facts(root) if r.id == rid), None)


@functools.cache
def _disk() -> tuple[Path, dict[str, int]]:
    """The test disk: a loader, two parts at $0950 it runs as its interrupt handler, a data file
    it loads to $C000, a separate program nothing loads and a SEQ file."""
    syms: dict[str, int] = {}
    files = []
    for name, kind, what in (
        ("loader", "PRG", "parts_loader"),
        ("part1", "PRG", "parts_one"),
        ("part2", "PRG", "parts_two"),
        ("data1", "PRG", bytes([0, 0xC0]) + bytes(range(64))),
        ("extra", "PRG", "parts_extra"),
        ("scores", "SEQ", b"12345"),
    ):
        if isinstance(what, str):
            data, got = assembled(what)
            syms.update({f"{name}.{k}": v for k, v in got.items()})
        else:
            data = what
        files.append(F(name, data, kind))
    tmp = Path(tempfile.mkdtemp(prefix="rc64-parts-"))
    path = tmp / "parts.d64"
    path.write_bytes(image(files))
    return path, syms


@functools.cache
def analysed() -> Path:
    """The test disk's container workspace after `rc64 analyze`, `build` and `verify`."""
    path, _syms = _disk()
    root = path.parent / "ws"
    saved = roms.search_dirs
    roms.search_dirs = list
    try:
        assert main(["init", str(root), str(path)]) == 0
        assert main(["analyze", str(root)]) == 0
        assert main(["build", str(root)]) == 0
        assert main(["verify", str(root)]) == 0
    finally:
        roms.search_dirs = saved
    return root


@pytest.fixture(scope="module", autouse=True)
def _clean() -> object:
    yield
    if _disk.cache_info().currsize:
        shutil.rmtree(_disk()[0].parent, ignore_errors=True)


# ---- a workspace per loaded part ------------------------------------------------------------


@needs_kickass
def test_a_workspace_per_part_and_what_nothing_loads() -> None:
    root = analysed()
    got = {p.name for p in (root / "parts").iterdir()}
    assert got == {"part1", "part2", "data1", "extra"}
    for name, role in (("part1", "code_part"), ("part2", "code_part"), ("data1", "data_part")):
        proj = Workspace(root / "parts" / name).project()
        assert proj["part_of"]["role"] == role and proj["part_of"]["loaded_by"] == "loader"
        assert proj["part_of"]["sites"] and proj["format"] == "prg"
    extra = Workspace(root / "parts" / "extra").project()["part_of"]
    assert extra["role"] == "program" and extra["loaded_by"] is None
    assert extra["authority"] == "inferred"
    # run as the loader's interrupt handler: a code part (the vector is the transfer)
    rec = get(root, "disk_file:001")
    assert rec is not None and rec.data["role"] == "code_part"
    assert "$0950 ($0314)" in rec.data["why"]
    summary = json.loads((root / ".rc64" / "parts.json").read_text())
    scores = next(f for f in summary["files"] if f["file"] == "scores")
    assert scores["dir"] is None and scores["role"] == "not_program"


@needs_kickass
def test_a_part_over_the_program_that_loads_it(capsys: pytest.CaptureFixture[str]) -> None:
    root = analysed()
    p1 = root / "parts" / "part1"
    recs = facts(p1)
    ctx = [r for r in recs if r.type == "region_class" and r.data["class"] == "context"]
    loader = assembled("parts_loader")[0]
    assert [(c.data["start"], c.data["end"]) for c in ctx] == [
        ("$0801", f"${0x0801 + len(loader) - 2:04X}")
    ]
    assert all(c.authority == "inferred" for c in ctx)
    lo, hi = 0x0950, 0x0950 + len(Workspace(p1).input_path.read_bytes()) - 2
    for r in recs:
        if r.type in ("ins", "object"):
            a = int((r.data.get("addr") or r.data["start"])[1:], 16)
            assert lo <= a < hi, r.id  # nothing decoded or owned in the context
    # the part starts where the loader enters it: its interrupt vector into the part's range
    e = get(p1, "entry:$0950")
    assert e is not None and e.data["kind"] == "handler" and e.authority == "derived"


@needs_kickass
def test_no_context_for_a_program_that_is_not_a_part() -> None:
    root = analysed()
    recs = facts(root)
    assert not [r for r in recs if r.type == "region_class" and r.data["class"] == "context"]
    assert not [r for r in facts(root / "parts" / "extra") if r.type == "part_context"]


# ---- calls into the loading program ---------------------------------------------------------


@needs_kickass
def test_a_call_into_the_loader_is_external_and_keeps_what_its_summary_keeps() -> None:
    root = analysed()
    p1 = root / "parts" / "part1"
    edge = next(
        r
        for r in facts(p1)
        if r.type == "edge" and r.data["dst"] == "$0900" and r.data["kind"] == "call"
    )
    assert edge.data["external"] and edge.data["rom"] == "context"
    labels = json.loads((p1 / ".rc64" / "context.json").read_text())["labels"]
    assert edge.data["symbol"] == labels["$0900"]
    # `helper` writes only $D020 and keeps X and Y: after the call X and Y are as before
    src = int(edge.data["src"][1:], 16)
    st = get(p1, f"state:${src + 3:04X}")
    assert st is not None and st.data["state"]["X"] == "$05" and st.data["state"]["Y"] == "$07"
    # the label is the loader's, defined by a `.label` line in the part's source
    io = (p1 / "src" / "io.asm").read_text()
    assert f".label {labels['$0900']} = $0900" in io


@needs_kickass
def test_a_handler_installed_through_a_loader_routine_is_found() -> None:
    root = analysed()
    _path, syms = _disk()
    irq = syms["part1.irq"]
    v = get(root / "parts" / "part1", f"vector_value:$0314>${irq:04X}")
    assert v is not None and v.authority == "derived"
    e = get(root / "parts" / "part1", f"entry:${irq:04X}")
    assert e is not None and e.data["kind"] == "handler"


def test_no_summary_is_the_unknown_and_a_summary_reads_back() -> None:
    ctx = Context(part={"file": "p"}, ranges=[(0x0801, 0x0900)])
    s = ctx.summary(0x0840)
    assert s.havoc and s.returns
    st = AState()
    st.x, st.mem[0x02] = d.const(5), d.const(7)
    after = after_call(st, s, Env(), False)
    assert after is not None and after.x.is_top and after.mem[0x02].is_top and after.havoc
    # a register stored into a cell, masked, reads back exactly
    v = d.AV(8, "sym", sym=("X", 0x0F, 0, 0, 0))
    text = describe_cell(v, "$0314")
    assert text == "copies X and $0F"
    rec = {"cells": {"$0314": text, "$0315": "copies Y"}, "regs": {"X": "preserves"}}
    got = from_record(rec)
    st.x, st.y = d.const(0x6B), d.const(0x09)
    after = after_call(st, got, Env(), False)
    assert after is not None and after.mem[0x0314] == d.const(0x0B)
    assert after.mem[0x0315] == d.const(0x09) and after.x == d.const(0x6B)
    assert from_record({**rec, "weak": True}).havoc  # (bounded stores it cannot list)
    assert isinstance(from_record(None), Summary)


# ---- entries the parts give back and the rounds ---------------------------------------------


@needs_kickass
def test_the_parts_calls_are_loader_entries() -> None:
    root = analysed()
    _path, syms = _disk()
    exit_at = syms["loader.exit_part"]
    pe = get(root, f"part_entry:${exit_at:04X}")
    assert pe is not None and pe.authority == "derived" and pe.data["reason"] == "part_call"
    assert any(x.startswith("part1:") for x in pe.data["from"])
    e = get(root, f"entry:${exit_at:04X}")
    assert e is not None and e.data["sources"] == ["part_call"]
    assert get(root, f"ins:${exit_at:04X}") is not None  # walked: only the parts reach it
    # `install` is jumped to only from the parts' interrupt handlers: it runs as their tail,
    # so its summary says what it stores (`copies X`), which the parts read back
    install = syms["loader.install"]
    assert get(root, f"part_entry:${install:04X}").data["kind"] == "handler"  # type: ignore[union-attr]
    s = get(root, f"summary:${install:04X}")
    assert s is not None and s.data["cells"]["$0314"] == "copies X"
    summary = json.loads((root / ".rc64" / "parts.json").read_text())
    assert 2 <= summary["rounds"] <= 3 and summary["still_changing"] == []


def test_a_prg_writes_no_part_entry(tmp_path: Path) -> None:
    from programs import run  # noqa: PLC0415

    r = run("disk_load_const")
    assert not r.of("part_entry") and not r.of("part_context")
    assert all("part_call" not in e.data["sources"] for e in r.of("entry"))


# ---- data parts, render, gate and the container --------------------------------------------


@needs_kickass
def test_a_data_part_is_never_decoded() -> None:
    root = analysed()
    recs = facts(root / "parts" / "data1")
    assert not [r for r in recs if r.type in ("ins", "entry")]
    objs = [r for r in recs if r.type == "object"]
    assert objs and all(o.data["class"] != "code" for o in objs)


@needs_kickass
def test_the_container_round_trip(capsys: pytest.CaptureFixture[str]) -> None:
    root = analysed()
    for name in ("part1", "part2", "data1", "extra"):
        v = json.loads((root / "parts" / name / "build" / "verify.json").read_text())
        assert v["status"] == "PASS", name
    rebuilt = root / "build" / "container.d64"
    assert rebuilt.read_bytes() == Workspace(root).input_path.read_bytes()
    capsys.readouterr()
    assert main(["status", str(root)]) == 0
    out = capsys.readouterr().out
    assert "parts: " in out and "part1" in out and "gate PASS" in out and "not_program" in out


@needs_kickass
def test_one_part_differs(capsys: pytest.CaptureFixture[str]) -> None:
    root = analysed()
    work = Path(tempfile.mkdtemp(prefix="rc64-parts-differ-")) / "ws"
    try:
        shutil.copytree(root, work)
        prog = work / "parts" / "part2" / "src" / "program.asm"
        text = prog.read_text()
        prog.write_text(text.replace("inc VICIRQ", "dec VICIRQ", 1))
        capsys.readouterr()
        assert main(["verify", str(work)]) != 0
        out = capsys.readouterr().out
        assert "part2  $0950  code_part  FAIL" in out and "not rebuilt" in out
        # inside a part: that part's gate alone
        assert main(["verify", str(work / "parts" / "part1")]) == 0
        out = capsys.readouterr().out
        assert "rebuilt" not in out and "part2" not in out
    finally:
        shutil.rmtree(work.parent, ignore_errors=True)


# ---- the container rebuild ------------------------------------------------------------------


def test_rebuild_writes_files_back_along_their_chains() -> None:
    big = bytes([0x00, 0x10]) + bytes(i * 7 & 0xFF for i in range(600))
    data = image([F("one", big), F("two", bytes([0x00, 0x20, 1, 2, 3])), F("s", b"x" * 300, "SEQ")])
    assert disk.rebuild(data, {}) == data
    c = disk.read(data)
    assert disk.rebuild(data, {0: c.entries[0].data, 1: c.entries[1].data}) == data  # type: ignore[dict-item]
    changed = big[:-1] + b"\x99"
    out = disk.rebuild(data, {0: changed})
    assert out != data and disk.read(out).entries[0].data == changed
    assert disk.read(out).entries[1].data == c.entries[1].data
    with pytest.raises(disk.DiskError, match="not 602 bytes"):
        disk.rebuild(data, {0: big + b"\x00"})
    tape = t64([("game", bytes([0x01, 0x08]) + b"abc"), ("more", bytes([0, 0xC0]) + b"xy")])
    assert disk.rebuild(tape, {1: bytes([0, 0xC0]) + b"xy"}) == tape
    assert (
        formats.container(disk.rebuild(tape, {1: bytes([0, 0xC0]) + b"zz"})).entries[1].data
        == b"zz"
    )


def test_a_part_workspace_name_is_a_safe_slug() -> None:
    from rc64.parts import slug  # noqa: PLC0415

    assert slug("joe gunn (eng)") == "joe_gunn_eng"
    assert slug("-{$C0}-") == "c0"
    assert slug("PART1") == "part1"


@needs_kickass
def test_pipeline_runs_the_rounds() -> None:
    path, _syms = _disk()
    root = Workspace(Path(tempfile.mkdtemp(prefix="rc64-parts-pipe-")) / "ws")
    try:
        img = formats.load(path)
        assert img.container is not None
        root.init(path, "d64", img.load_address, [], False, img.container, img.raw)
        res, cr = pipeline.analyze_container(root)
        assert res.converged and not cr.still_changing and cr.rounds <= 3
        assert {p.dir for p in cr.parts if p.dir} == {"part1", "part2", "data1", "extra"}
    finally:
        shutil.rmtree(root.root.parent, ignore_errors=True)


@needs_kickass
def test_a_rerun_never_keeps_an_earlier_runs_part_facts() -> None:
    """Facts an earlier run left in a part workspace (an older rc64, other settings) are not
    kept because the part's bytes and context are the same: every container run analyses each
    part, so the same input gives the same facts every time (determinism)."""
    path, _syms = _disk()
    root = Workspace(Path(tempfile.mkdtemp(prefix="rc64-parts-again-")) / "ws")
    try:
        img = formats.load(path)
        assert img.container is not None
        root.init(path, "d64", img.load_address, [], False, img.container, img.raw)
        pipeline.analyze_container(root)
        part = Workspace(root.parts_dir / "part1")
        recs, meta = part.read_facts()
        # what an earlier rc64 might have left: other records, a run that did not converge
        old = Record("entry:$0950", "entry", "inferred", {"addr": "$0950", "kind": "stale"})
        part.write_facts(
            [r for r in recs if r.type != "entry"] + [old],
            {**meta, "converged": False, "rounds": 32},
        )
        _res, cr = pipeline.analyze_container(root)
        assert "part1" in cr.results
        again, meta2 = part.read_facts()
        assert meta2["converged"] and meta2["rounds"] == meta["rounds"]
        assert sorted(r.to_json().__repr__() for r in again) == sorted(
            r.to_json().__repr__() for r in recs
        )
    finally:
        shutil.rmtree(root.root.parent, ignore_errors=True)

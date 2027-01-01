"""The relocatable source (relocate): addresses found where a run uses them, halves written as
labels, the layout file, and the proof that catches an address the source missed."""

from __future__ import annotations

import contextlib
import json
import shutil
from array import array
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from conftest import needs_kickass
from programs import assembled
from rc64 import pipeline, toolchain, verify
from rc64.analyze.base import StoreView
from rc64.analyze.finish.address_bytes import AddressBytes
from rc64.analyze.finish.placement import Placement
from rc64.analyze.util import hx
from rc64.cli import main
from rc64.cli_relocate import _scripts
from rc64.facts import Facts
from rc64.load.image import Image
from rc64.relocate import evidence, move, on_vice, prove, resolve, step
from rc64.render import layout, source, tree
from rc64.render.layout import Piece
from rc64.semantics import tables
from rc64.store.records import Record
from rc64.store.workspace import Workspace
from rc64.trace import compare_vice, origins, recorder, shown
from rc64.trace.compare import CompareError, State
from rc64.trace.origins import Use
from rc64.trace.profile import script

FRAMES = 25
SCRIPTS = [("idle", script("idle", FRAMES))]


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Workspace:
    root = tmp_path_factory.mktemp("relocate")
    prg = root / "relocate_tables.prg"
    prg.write_bytes(assembled("relocate_tables")[0])
    assert main(["init", str(root / "ws"), str(prg)]) == 0
    ws = Workspace(root / "ws")
    assert (
        main(["relocate", "find", str(ws.root), "--script", "idle", "--frames", str(FRAMES)]) == 0
    )
    pipeline.analyze(ws)
    pipeline.build(ws)
    assert pipeline.verify_workspace(ws).result.status is verify.Status.PASS
    return ws


@pytest.fixture
def ws(built: Workspace, tmp_path: Path) -> Workspace:
    shutil.copytree(built.root, tmp_path / "ws")
    return Workspace(tmp_path / "ws")


def _program(ws: Workspace) -> str:
    return (ws.root / "src" / "program.asm").read_text()


def _layout(ws: Workspace) -> str:
    return (ws.root / layout.FILE).read_text()


def _names(ws: Workspace) -> dict[int, str]:
    return Facts.load(ws, moves=True).labels()


def _at(name: str) -> int:
    return assembled("relocate_tables")[1][name]


def _pieces(ws: Workspace) -> list[Piece]:
    from rc64.render import source  # noqa: PLC0415

    return source.Renderer(Facts.load(ws, moves=True)).render(ws.input_path.name).pieces


@needs_kickass
def test_every_half_the_program_uses_is_a_label(built: Workspace) -> None:
    n, text = _names(built), _program(built)
    rows, buffer = n[_at("rows")], n[_at("buffer")]
    # halves set in different routines
    assert f"lda #>{rows}" in text and f"lda #<{rows}" in text
    # the second time in code no run reached, known from the same page in the same cell
    assert text.count(f"lda #>{rows}") == 2
    basis = {r.data["basis"] for r in Facts.load(built, moves=True).of("address_byte")}
    assert {"run", "table", "pointer"} <= basis
    # the step added to the pointer is no address
    assert "adc #$08" in text and "adc #$20" in text
    # a table of rows in two columns, a table of handlers: the entries no run used as well
    for r in (n[_at("rows") + 8 * i] for i in range(4)):
        assert f"<{r}" in text and f">{r}" in text
    assert f".word {n[_at('one')]}, {n[_at('two')]}" in text
    assert f".word {n[_at('three')]} " in text
    # pushed bytes hold the address less one
    four, five = n[_at("four")], n[_at("five")]
    assert f".byte <{four}-1, <{five}-1" in text and f".byte >{four}-1, >{five}-1" in text
    # the end of the buffer, compared by page
    assert f"cmp #>{buffer}+$200" in text


@needs_kickass
def test_the_facts_say_why(built: Workspace) -> None:
    f = Facts.load(built, moves=True)
    pins = {(p.data["reason"], p.data["start"]): p.data["end"] for p in f.of("pin")}
    assert pins[("stub", "$0801")] == "$080D"
    assert pins[("vic", "$2000")] == "$2800"
    assert pins[("page", "$0B00")] == "$0D00"
    free = {r.data["start"]: r.data["end"] for r in f.of("free_space")}
    # not the buffer, though it holds zeros and the program fills only part of it
    assert free["$0D00"] == "$1000" and not any("$0B00" <= a < "$0D00" for a in free)


@needs_kickass
def test_the_layout_gives_addresses_only_where_they_must_be(built: Workspace) -> None:
    text = _layout(built)
    fixed = [ln for ln in text.splitlines() if "start=" in ln]
    assert len(fixed) == 2 and "BASIC" in fixed[0] and "the VIC reads characters" in fixed[1]
    assert "align=$100" in text and "free bytes" in text
    for p in (built.root / "src").rglob("*.asm"):
        assert p.name == "layout.asm" or "*=" not in p.read_text()
    assert "*=" not in built.main_asm.read_text()
    orig = (built.root / "build" / "orig" / "src" / "program.asm").read_text()
    assert "*=$0801" in orig and ".segment" not in orig


@needs_kickass
def test_both_distances_run_in_step(ws: Workspace) -> None:
    got = prove.prove(ws, SCRIPTS, FRAMES)
    assert got["ok"] and [m["by"] for m in got["moves"]] == [0x100, 0x25]
    assert got["code"]["moved"] - got["code"]["ran"] == 2 and got["code"]["ran"] > 80
    assert got["suspects"] == []
    said = "\n".join(prove.report(got))
    assert "cannot move: $2000-$2800" in said and "never run (not proven) 2" in said
    assert json.loads(prove.path(ws).read_text())["ok"] is True
    assert "NOT PROVEN for 2 of" in prove.verdict(got)  # (never a bare PASS)


@needs_kickass
def test_nothing_moved_is_nothing_proven(ws: Workspace, capsys: pytest.CaptureFixture[str]) -> None:
    args = ["relocate", "prove", str(ws.root), "--script", "idle", "--frames", "2"]
    assert main([*args, "--by", "$7000"]) == 2
    assert "NOT PROVEN - nothing can move this far" in capsys.readouterr().out


@needs_kickass
def test_a_missed_high_byte_fails_and_is_named(
    ws: Workspace, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = _names(ws)[_at("rows")]
    p = ws.root / "src" / "program.asm"
    text = p.read_text()
    p.write_text(text.replace(f"lda #>{rows}", f"lda #${_at('rows') >> 8:02X}"))
    # the byte gate cannot see it
    assert pipeline.verify_workspace(ws).result.status is verify.Status.PASS
    got = prove.prove(ws, SCRIPTS, FRAMES)
    assert not got["ok"]
    miss = got["moves"][0]["runs"][0]["missed"]
    assert miss["address"] == f"${_at('rows'):04X}" and miss["what"] == "reads"
    f = Facts.load(ws, moves=True)
    high = next(r.data["at"] for r in f.of("address_byte")
                if r.data["half"] == "hi" and r.data["target"] == miss["address"])  # fmt: skip
    assert high in [c["at"] for c in miss["made_from"]]
    args = ["relocate", "prove", str(ws.root), "--script", "idle", "--frames", str(FRAMES)]
    assert main(args) == 1
    assert "LEFT the original" in capsys.readouterr().out


@needs_kickass
def test_code_that_grows_moves_what_is_behind_it_and_no_more(ws: Workspace, tmp_path: Path) -> None:
    p = ws.root / "src" / "program.asm"
    text = p.read_text()

    def grown(n: int) -> toolchain.BuildResult:
        p.write_text(text.replace("    rts\n", f"    .fill {n}, $EA\n    rts\n", 1))
        size = next(x for x in _pieces(ws) if x.size and x.length > 0x100)
        lay = _layout(ws).replace(
            f"{size.size} = {size.length}", f"{size.size} = {size.length - n}"
        )
        (ws.root / layout.FILE).write_text(lay)
        return toolchain.assemble(ws.main_asm, tmp_path / f"out{n}", toolchain.WORKSPACE_IGNORED)

    b = grown(10)
    assert b.ok and b.sym is not None and b.prg is not None
    sym = b.sym.read_text()
    n = _names(ws)
    assert f"{n[_at('rows')]}=${_at('rows') + 10:x}" in sym
    assert f"{n[_at('buffer')]}=${_at('buffer'):x}" in sym
    # more than there is room for in front of the pinned characters
    p.write_text(text.replace("    rts\n", "    .fill 6000, $EA\n    rts\n", 1))
    b = toolchain.assemble(ws.main_asm, tmp_path / "big", toolchain.WORKSPACE_IGNORED)
    assert not b.ok and any("overlap" in e.lower() for e in b.errors)


@needs_kickass
def test_runs_of_another_input_are_not_used(ws: Workspace) -> None:
    p = ws.dir / evidence.NAME
    p.write_text(json.dumps(json.loads(p.read_text()) | {"input_sha256": "0" * 64}))
    pipeline.analyze(ws)
    f = Facts.load(ws, moves=True)
    assert not f.of("free_space") and not [r for r in f.of("address_byte")
                                           if r.data["basis"] == "run"]  # fmt: skip
    assert any("rc64 relocate find" in str(u.data.get("settle")) for u in f.records
               if u.type.startswith("unknown"))  # fmt: skip


@needs_kickass
def test_an_unbuilt_source_is_refused(ws: Workspace, capsys: pytest.CaptureFixture[str]) -> None:
    (ws.root / layout.FILE).write_text("// old\n")
    assert main(["relocate", "prove", str(ws.root), "--frames", "2"]) == 2
    assert "rc64 build" in capsys.readouterr().err
    (ws.dir / evidence.NAME).touch()  # (`find` has run again and `analyze` has not)
    assert main(["relocate", "prove", str(ws.root), "--frames", "2"]) == 2
    assert "rc64 analyze" in capsys.readouterr().err


# ---- without the assembler ----------------------------------------------------------------------


def _entries(bases: set[int], last: int | None = None) -> list[int]:
    """The low halves found beside the word at $1008, in one object nobody explained: six words,
    each an address inside it, read where the program's indexed instructions start counting."""
    p = AddressBytes()
    p.img = Image()
    for a in range(0x1000, 0x100C, 2):
        p.img.data[a : a + 2] = (0x1000 + (a & 7)).to_bytes(2, "little")
    if last is not None:
        p.img.data[0x100A:0x100C] = last.to_bytes(2, "little")
    p.mask = bytearray(b"\x01" * 0x10000)
    p.ins, p.code, p.bases, p.out = {}, {}, bases, {}
    data = {"class": "unknown", "start": "$1000", "end": "$100C"}
    p.objects = [(0x1000, 0x100C, Record("d:$1000", "object", "inferred", data))]
    p.objects.append(
        (0x0300, 0x0400, Record("d:$0300", "object", "inferred", {"class": "unknown"}))
    )
    p.owner = dict.fromkeys(range(0x1000, 0x100C), 0) | dict.fromkeys(range(0x0300, 0x0400), 1)
    p._pair(0x1008, 0x1009, p._word(0x1008, 0x1009), "run", [])
    p._table(0x1008, 0x1009, [], 0, (0x10, 0x10))
    return sorted(a for a, d in p.out.items() if d["half"] == "lo")


def test_a_table_of_addresses_ends_where_another_table_starts() -> None:
    assert _entries(set()) == list(range(0x1000, 0x100C, 2))  # (nothing says otherwise)
    # the loads of the halves count from $1006, a load of numbers from $1000
    assert _entries({0x1000, 0x1006, 0x1007}) == [0x1006, 0x1008, 0x100A]
    # another table behind it
    assert _entries({0x1006, 0x1007, 0x100A}) == [0x1006, 0x1008]
    # two small numbers behind it (the head of a sound) are no address
    assert _entries(set(), 0x030C) == list(range(0x1000, 0x100A, 2))


def test_words_among_other_things_are_no_table() -> None:
    p = AddressBytes()
    p.code, p.owner = {}, dict.fromkeys(range(0x1000, 0x1100), 0)

    def mixed(*lows: int) -> set[int]:
        return p._mixed([(a, a + 1, 0x0478, ["$8000"], 0) for a in lows])

    # `1`, an address, letters: at an odd distance, or never two side by side
    assert mixed(0x1000, 0x101B) == {0x1000, 0x101B}
    assert mixed(0x1000, 0x1008, 0x1012) == {0x1000, 0x1008, 0x1012}
    # entries of a table some of which a run used
    assert mixed(0x1000, 0x1002, 0x100A) == set() == mixed(0x1000, 0x1008) == mixed(0x1000)


def _loaded(
    cells: tuple[int, int],
    also: dict[int, dict[str, Any]],
    cut: int = 0x1000,
    words: list[int] | None = None,
) -> dict[int, str]:
    """`lda $1000,y / sta $3d,y / lda $1001,y / sta $3e,y`, code no run reached; the table is two
    words, and another load counts from $1004. `cut`: where a second object starts in the table.
    `words`: a table of these, no other load behind it."""
    p = AddressBytes()
    p.img = Image()
    for i, w in enumerate(words or [0x2008, 0x2000, 0x2004, 0x2006]):
        p.img.data[0x1000 + 2 * i : 0x1002 + 2 * i] = w.to_bytes(2, "little")
    p.mask = bytearray(b"\x01" * 0x10000)
    ins = [("lda", "aby", 0x1000), ("sta", "aby", cells[0]), ("lda", "aby", 0x1001),
           ("sta", "aby", cells[1]), ("ldx", "aby", 0x1004)]  # fmt: skip
    p.ins = {0x3000 + 3 * i: {"mn": m, "mode": a, "op": o, "len": 3}
             for i, (m, a, o) in enumerate(ins)} | also  # fmt: skip
    p.code, p.out = {}, {}
    p.bases = {0x1000, 0x1001} | (set() if words else {0x1004})
    rows = [(0x1000, cut), (cut, 0x1008), (0x2000, 0x2010), (0x0300, 0x0400)]
    p.objects = [(s, e, Record(hx(s), "object", "inferred", {"class": "data"})) for s, e in rows]
    p.owner = {a: i for i, (s, e) in enumerate(rows) for a in range(s, e)}
    p._into_pointers({(0x3D, 0x3E)})
    return {a: d["target"] for a, d in p.out.items() if d["half"] == "lo"}


def test_a_table_loaded_into_a_pointer_holds_addresses_run_or_not() -> None:
    assert _loaded((0x3D, 0x3E), {}) == {0x1000: "$2008", 0x1002: "$2000"}
    # the load of the high halves cuts an object of its own out of the table
    assert _loaded((0x3D, 0x3E), {}, 0x1001) == {0x1000: "$2008", 0x1002: "$2000"}
    # nothing says how long it is: it ends at the first thing it points at, and at small numbers
    assert _loaded((0x3D, 0x3E), {}, words=[0x1004, 0x2004, 0x2006, 0x2008]) == {
        0x1000: "$1004", 0x1002: "$2004"}  # fmt: skip
    assert _loaded((0x3D, 0x3E), {}, words=[0x2008, 0x0303, 0x2006, 0x2008]) == {0x1000: "$2008"}
    # into other cells, and a table the program writes: nothing is known
    assert _loaded((0x40, 0x41), {}) == {}
    store = {0x3100: {"mn": "sta", "mode": "abx", "op": 0x1000, "len": 3}}
    assert _loaded((0x3D, 0x3E), store) == {}


@needs_kickass
def test_questions_to_a_model_do_not_see_what_a_move_needs(ws: Workspace) -> None:
    whole, less = Facts.load(ws, moves=True), Facts.load(ws)
    kinds = ("address_byte", "pin", "free_space")
    assert all(whole.of(k) for k in kinds) and not any(less.of(k) for k in kinds)
    gone = {r.id: r for r in whole.records if r.type not in kinds}.keys() - less.by_id().keys()
    assert all(str(whole.by_id()[i].data["for"]).startswith("address_byte:") for i in gone)
    # (the text a packet quotes: no segment and no layout file)
    flat = source.Renderer(less).render(ws.input_path.name, flat=True)
    assert layout.FILE not in flat.files
    assert not any(ln.startswith(".segment") for ls in flat.files.values() for ln in ls)


def test_a_place_only_an_address_names_is_an_offset_from_a_named_one() -> None:
    def label(a: int, name: str, tier: str, why: str) -> Record:
        data = {"addr": hx(a), "name": name, "tier": tier, "for": why, "internal": True}
        return Record(f"label:{hx(a)}", "label", "derived", data)

    img = Image()
    img.put(0x1000, bytes(0x100))
    rows = [(0x1000, 0x1040), (0x1040, 0x1100)]
    recs = [Record(f"d:{hx(s)}", "object", "derived",
                   {"class": "data", "start": hx(s), "end": hx(e)}) for s, e in rows]  # fmt: skip
    recs += [Record("r:$1000", "routine", "derived", {"entry": "$1000", "blocks": []}),
             label(0x1040, "data__maps", "human", "d:$1040"),
             label(0x1010, "dat_1010", "auto", "address_byte:$1080"),
             label(0x1048, "dat_1048", "auto", "address_byte:$1082")]  # fmt: skip
    done = {"r:$1000": {"label": "run"}}
    got = tables.joined(Facts(recs, {}, img, done))
    assert tables.inside(got) == {0x1048: (0x1040, 8), 0x1010: (0x1040, -0x30)}
    assert got.labels() == {0x1040: "data__maps"}
    # a program only partly asked about keeps the tool's name where the object has none
    assert tables.inside(tables.joined(Facts(recs, {}, img, {}))) == {0x1048: (0x1040, 8)}


def _vic(ram: dict[int, int], **regs: int) -> list[shown.Span]:
    mem = bytearray(0x10000)
    for a, v in ram.items():
        mem[a] = v
    io = {0xDD02: 0x3F} | {int(k[1:], 16): v for k, v in regs.items()}
    return shown.spans(mem, lambda a: io.get(a, 0))


def test_what_the_vic_reads() -> None:
    # bank 1, screen $4400, characters $6000 of which the highest used is 31, sprites 0 and 2
    # (4 is on as well, below the screen: what its pointer names nobody sees)
    seen = {"xD000": 100, "xD001": 100, "xD004": 44, "xD005": 45, "xD010": 4, "xD009": 251}
    got = _vic({0x4410: 5, 0x4500: 31, 0x47F8: 0x40, 0x47FA: 0x7C},
               xD011=0x1B, xD018=0x18, xDD00=2, xD015=0x15, **seen)  # fmt: skip
    assert got == [(0x4400, 0x47E8, "a screen"), (0x47F8, 0x47FB, "a screen"),
                   (0x5000, 0x503F, "sprites"), (0x5F00, 0x5F3F, "sprites"),
                   (0x6000, 0x6100, "characters")]  # fmt: skip
    # what is on the screen alone: not the characters between those used
    mem = bytearray(0x10000)
    mem[0x4500] = 31
    io = {0xDD02: 0x3F, 0xDD00: 2, 0xD011: 0x1B, 0xD018: 0x18}
    got = shown.spans(mem, lambda a: io.get(a, 0), only=True)
    assert got[1:] == [(0x6000, 0x6008, "characters"), (0x60F8, 0x6100, "characters")]
    # a bitmap; the character ROM lies over the program; the display switched off
    assert _vic({}, xD011=0x3B, xD018=0x18, xDD00=2)[1] == (0x6000, 0x7F40, "a bitmap")
    assert _vic({}, xD011=0x1B, xD018=0x14, xDD00=3) == [(0x0400, 0x07E8, "a screen")]
    assert _vic({}, xD011=0x0B, xD018=0x18, xDD00=2) == []


# sei / lda #2 / sta $dd00 / lda #$18 / sta $d018 / lda #$1b / sta $d011 / jmp *
SHOWS = "78 A9 3F 8D 02 DD A9 02 8D 00 DD A9 18 8D 18 D0 A9 1B 8D 11 D0 4C {jmp}"


def test_graphics_that_moved_are_a_difference() -> None:
    """Characters at $6000 behind which the program goes on: no address in it is wrong."""

    FR = shown.STAYS + 2  # noqa: N806

    def at(n: int) -> bytes:
        code = SHOWS.format(jmp=f"{0x15 + n & 0xFF:02X} {0x5015 + n >> 8:02X}")
        body = bytearray(0x1200)
        body[n : n + 24] = bytes.fromhex(code)
        body[0x1000 + n : 0x1008 + n] = b"\x3c" * 8  # the character 0, moved along
        return b"\x00\x50" + bytes(body)

    s = ("idle", script("idle", FR))
    one = recorder.start(step.Logged, at(0), "prg", {}, s[1], 0x5000)
    one.log = array("I")
    stop = one.run_frames(FR)[0]

    def to(a: int) -> int:
        return a + 0x100 if 0x5000 <= a < 0x6200 else a

    two = recorder.start(step.Followed, at(0x100), "prg", {}, s[1], 0x5100)
    two.want, two.to, two.log = one.log, [to(a) for a in range(0x10000)], one.log
    with pytest.raises(step._Differs):
        two.run_frames(FR)
    d = step._difference(one.log, two, to)
    assert stop == "frames" and d["what"] == "has the VIC show"
    assert (d["address"], d["wanted"]) == (0x6000, 0x6100)
    # for less than that it is what the program is just drawing over
    few = recorder.start(step.Followed, at(0x100), "prg", {}, s[1], 0x5100)
    few.want, few.to, few.log = one.log, two.to, one.log
    few.run_frames(shown.STAYS - 1)
    assert few.brief == shown.STAYS - 2


def test_a_layout_whose_bank_nobody_knows_pins_nothing() -> None:
    keys = ("bank", "screen", "charset", "bitmap")
    facts = [
        Record(f"v:{i}", "vic_layout_fact", "derived", dict(zip(keys, row, strict=True)))
        for i, row in enumerate([(None,) * 4, ("$4000", "$4400", None, None)])
    ]
    p = Placement()
    p.objects = []
    view = StoreView()
    view._by_type["vic_layout_fact"] = {r.id: r for r in facts}
    got = list(p._vic(view, None))
    assert got == [(0x4400, 0x4800, "vic", "the VIC reads a screen here", ["v:1"])]


def test_a_view_over_code_for_a_moment_is_no_picture() -> None:
    chars, shape = (0x6000, 0x6100, "characters"), (0x7FC0, 0x7FFF, "sprites")
    looks = Counter({chars: 900, (0x6000, 0x6800, "characters"): 2, shape: 1})
    code = {0x6100, 0x7FD0}
    assert evidence.widest(looks, code) == [["$6000", "$6100", "characters"]]
    # where nothing ran, one look is enough
    assert ["$7FC0", "$7FFF", "sprites"] in evidence.widest(looks, {0x6100})


def _use(kind: str, site: int, lo: set[int], hi: set[int], bases: set[int]) -> Use:
    return Use(kind, site, frozenset(lo), frozenset(hi), bases, min(bases), max(bases), 1)


def _resolve(uses: list[Use], mem: dict[int, int]) -> resolve.Found:
    return resolve.pairs(uses, lambda a: mem.get(a, 0), lambda a: 0x1000 <= a < 0x3000)


def test_the_step_added_to_a_pointer_is_not_its_address() -> None:
    # `lda #$00 / adc #$28`: both bytes feed the low half, only one pair gives the first address
    mem = {0x1001: 0x00, 0x1005: 0x28, 0x1009: 0x20}
    got = _resolve([_use("pointer", 0x1100, {0x1001, 0x1005}, {0x1009}, {0x2000, 0x2028})], mem)
    assert set(got.pairs) == {(0x1001, 0x1009, 0x2000)}
    assert set(got.halves) == {0x1001, 0x1009}


def test_a_low_byte_changed_alone_keeps_its_page() -> None:
    # `sta jump+1 / jmp (table)`: the counter that gives the low byte is no half of an address
    mem = {0x1200: 0, 0x1102: 0x20}
    got = _resolve([_use("operand", 0x1100, {0x1200}, {0x1102}, {0x2000, 0x2004})], mem)
    assert list(got.pairs) == [(-1, 0x1102, 0x2000)] and got.last[-1, 0x1102, 0x2000] == 0x2004


def test_an_address_no_byte_of_the_program_gives_stays_unresolved() -> None:
    got = _resolve([_use("pointer", 0x1100, {0x1001}, set(), {0x2000})], {0x1001: 0})
    assert not got.pairs and len(got.unresolved) == 1


def test_an_address_that_did_not_move_with_its_byte_differs() -> None:
    two = object.__new__(step.Followed)
    two.to = [a + 0x100 if 0x1000 <= a < 0x2000 else a for a in range(0x10000)]
    two.want = array("I", [step.READ | 0x1010] * 2 + [step.READ | step.FIXED | 0x1010])
    two.note(step.READ | 0x1110)
    with pytest.raises(step._Differs):
        two.note(step.READ | 0x1010)  # (the same address in both runs is the fault)
    two.i = 2  # what a ROM or a chip answers stays where it is
    two.note(step.READ | step.FIXED | 0x1010)


def _walks(body: str, by: int, highs: set[int]) -> step.Lockstep:
    """A program at $1000 that walks `$FB/$FC` over data, held against itself moved by `by`."""

    def at(n: int) -> bytes:
        code = body.format(lo=f"{0xF0 + n & 0xFF:02X}", hi=f"{0x10F0 + n >> 8:02X}",
                           top=f"{n & 0xFF:02X} {0x1000 + n >> 8:02X}")  # fmt: skip
        return (0x1000 + n).to_bytes(2, "little") + bytes.fromhex(code).ljust(0x400, b"\x07")

    s = ("idle", script("idle", 2))
    one, stop = step.write_down(at(0), "prg", {}, s[1], 2)

    def to(a: int) -> int:
        return a + by if 0x1000 <= a < 0x1400 else a

    return step.follow(one, stop, at(by), "prg", {}, s, 2, to, highs)


# sei / ldx #$80 / fb = data / ldy #0, and a loop of $80 reads behind it
START = "78 A2 80 A9 {lo} 85 FB A9 {hi} 85 FC A0 00 "


def test_a_pointer_may_cross_its_page_at_another_moment() -> None:
    # lda (fb),y / inc fb / bne + / inc fc / + dex / bne loop / jmp top
    walk = START + "B1 FB E6 FB D0 02 E6 FC CA D0 F5 4C {top}"
    for by in (0x100, 0x25):
        got = _walks(walk, by, {0xFC})
        assert got.same and bool(got.carries) == (by == 0x25)
    # stepping what no pointer goes through is a difference
    assert not _walks(walk, 0x25, set()).same


def test_a_branch_on_a_missed_address_still_differs() -> None:
    # lda (fb),y / inc fb / lda fb / cmp #$F8 / bne + / inc fc / + dex / bne loop / jmp top
    # (the end written as a number: the page is stepped at the wrong place)
    walk = START + "B1 FB E6 FB A5 FB C9 F8 D0 02 E6 FC CA D0 F1 4C {top}"
    assert _walks(walk, 0x100, {0xFC}).same
    assert not _walks(walk, 0x25, {0xFC}).same


def _chain(*rows: tuple[str, int, int, str]) -> list[Piece]:
    out = [Piece(n, s, e, k, size=f"{n}_SIZE" if k == "free" else None) for n, s, e, k in rows]
    return out


def test_the_last_free_bytes_are_given_up_first() -> None:
    ps = _chain(("A", 0x1000, 0x1100, "move"), ("F", 0x1100, 0x1180, "free"),
                ("B", 0x1180, 0x1200, "move"), ("G", 0x1200, 0x1210, "free"),
                ("C", 0x1210, 0x1300, "move"), ("P", 0x1300, 0x1400, "pin"))  # fmt: skip
    mv = move.solve(ps, 0x25)
    assert mv.sizes == {"G": 0, "F": 0x80 - 0x15}
    assert [mv.to(a) - a for a in (0x1000, 0x1180, 0x1210, 0x1300)] == [0x25, 0x10, 0, 0]
    assert mv.to(0x9000) == 0x9000
    # not by a page: no free piece holds one
    mv = move.solve(ps, 0x100)
    assert not mv.moved() and "too few" in mv.chains[0].why


def test_a_moved_snapshot_goes_over_spare_bytes() -> None:
    ps = _chain(("A", 0x1000, 0x1100, "move"), ("S", 0x1100, 0x1300, "spare"),
                ("B", 0x1300, 0x1380, "move"), ("P", 0x1380, 0x1400, "pin"))  # fmt: skip
    mv = move.solve(ps, 0x100)
    assert [p.name for p in mv.moved()] == ["A"] and mv.sizes == {"S": 0x100}
    lines = layout.text("t", ps, mv.shift, mv.sizes)
    assert any(ln.startswith(".segmentdef S [start=$1200, virtual]") for ln in lines)
    assert any(ln.startswith(".segmentdef B [start=$1300]") for ln in lines)
    assert '.eval SEGMENTS += "A,B,P"' in lines
    # where nothing moves the bytes stay in the program
    assert '.eval SEGMENTS += "A,S,B,P"' in layout.text("t", ps)


def test_a_paged_piece_goes_to_the_next_page() -> None:
    ps = _chain(("A", 0x1000, 0x1080, "move"), ("F", 0x1080, 0x1100, "free"),
                ("T", 0x1100, 0x1200, "page"), ("G", 0x1200, 0x1400, "free"),
                ("P", 0x1400, 0x1500, "pin"))  # fmt: skip
    mv = move.solve(ps, 0x100)
    assert (mv.at["A"], mv.at["T"]) == (0x1100, 0x1200)
    mv = move.solve(ps, 0x25)
    assert mv.at["A"] == 0x1025 and mv.at["T"] % 0x100 == 0
    lines = layout.text("t", ps, mv.shift, mv.sizes)
    assert any(ln.startswith(".segmentdef A [start=$1025]") for ln in lines)


def _state(ram: dict[int, int], regs: dict[int, int], stop: str = "frames") -> State:
    mem = bytearray(0x10000)
    for a, v in ram.items():
        mem[a] = v
    return State(bytes(mem), (0x2F, 0x35), regs, 0x1000, {}, (stop, 0x1000, ""), 10,
                 {a: ("", "", False) for a in ram})  # type: ignore[misc]  # fmt: skip


NOTHING = (bytes(0x10000), bytes(0x10000))  # memories before a run that hold none of it


def test_what_vice_must_show() -> None:
    ps = _chain(("A", 0x1000, 0x1100, "move"), ("F", 0x1100, 0x1200, "free"),
                ("P", 0x1200, 0x1300, "pin"))  # fmt: skip
    paged, odd = move.solve(ps, 0x100), move.solve(ps, 0x25)
    one: dict[str, Any] = {"ram": {0xFB: 0x10, 0x1000: 7, 0x1200: 9}, "regs": {1: 5}}
    # the pointer's page moved with its target: explained
    two = _state({0xFB: 0x11, 0x1100: 7, 0x1200: 9}, {1: 5})
    assert on_vice.judge(_state(**one), two, paged, {0x1200}, NOTHING)["same"]
    # another picture, another register
    bad = _state({0xFB: 0x11, 0x1100: 7, 0x1200: 1}, {1: 6})
    got = on_vice.judge(_state(**one), bad, paged, {0x1200}, NOTHING)
    assert not got["ok"] and (got["picture"], got["registers"]) == (1, 1)
    # breaking pages costs other cycles: reported, and only a run that ends early fails
    assert on_vice.judge(_state(**one), bad, odd, {0x1200}, NOTHING)["ok"]
    # the high half's carry, at a distance that has one; a byte the assembler made, unchanged
    carry = _state({0xFB: 0x11, 0x1025: 7, 0x1200: 9}, {1: 5})
    assert on_vice.judge(_state(**one), carry, odd, {0x1200}, NOTHING)["same"]
    two = _state({0xFB: 0x12, 0x1100: 7, 0x1200: 9}, {1: 5})
    assert on_vice.judge(_state(**one), two, paged, set(), NOTHING)["memory"] == 1
    made = _state(**one).ram, two.ram
    assert on_vice.judge(_state(**one), two, paged, set(), made)["same"]
    jam = _state({}, {1: 5}, "jam")
    assert not on_vice.judge(_state(**one), jam, odd, set(), NOTHING)["ok"]


def test_a_run_vice_does_not_finish_costs_only_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    tries = []

    def side(*_args: Any, step: int | None = None) -> State:
        tries.append(step)
        if len(tries) in (1, 4, 5):  # once in the first script, twice in the second
            raise CompareError("vice_run", "the monitor did not answer in time")
        return _state({}, {})

    monkeypatch.setattr(compare_vice, "side", side)
    ps = _chain(("A", 0x1000, 0x1100, "move"), ("F", 0x1100, 0x1300, "free"))
    prg = b"\x00\x10" + bytes(0x300)
    two = [SCRIPTS[0], ("again", script("idle", FRAMES)), ("third", script("idle", FRAMES))]
    got = on_vice.run(prg, prg, "prg", {}, two, 5, move.solve(ps, 0x100), Facts([], {}, Image()),
                      lambda _s: None, lambda _c: contextlib.nullcontext())  # type: ignore[arg-type, return-value]  # fmt: skip
    assert [g["ok"] for g in got] == [True, None, True]
    assert [n for n, step in enumerate(tries, 1) if step] == [2, 5]  # the second tries
    assert "not compared, the original program" in got[1]["said"]
    assert prove._all([True, None]) is None and prove._all([None, False]) is False


def test_a_script_file_is_called_by_its_name(tmp_path: Path) -> None:
    p = tmp_path / "play.json"
    p.write_text(json.dumps(script("fire", 5).to_json()))
    assert [n for n, _ in _scripts([str(p), "idle"], 5)] == ["play", "idle"]
    assert [n for n, _ in _scripts(None, 5)] == ["idle", "joystick", "fire", "keys"]


def test_what_an_answer_named_is_not_cut_at_a_stretch_no_run_reached() -> None:
    """The rest of a tune no run played: its own bytes, not some that nothing explains."""
    free = SimpleNamespace(data={"start": "$1040", "end": "$1080", "spare": True})
    obj = SimpleNamespace(id="d:$1000", data={"kind": "music"})
    it = tree.Item(0x1000, 0x1100, "d:$1000", "data", "src/sound.asm", "src/sound.asm", obj=obj)

    def parts(sem: dict[str, Any]) -> list[tuple[int, int]]:
        facts = SimpleNamespace(of=lambda t: [free] if t == "free_space" else [],
                                semantics=sem, memo={})  # fmt: skip
        return [(p.start, p.end) for p in layout.cut(facts, [it], {0x1000: "snd__tune"})]

    assert parts({}) == [(0x1000, 0x1040), (0x1040, 0x1080), (0x1080, 0x1100)]
    assert parts({"d:$1000": {"label": "snd__tune"}}) == [(0x1000, 0x1100)]


def test_code_above_the_chips_is_not_closed_up_to_below_them() -> None:
    ps = _chain(("A", 0xA000, 0xC000, "move"), ("B", 0xE000, 0xE100, "move"),
                ("C", 0xE200, 0xE300, "move"))  # fmt: skip
    gone = set(range(0xC000, 0xD800)) | set(range(0xE100, 0xE200))
    got = layout.close(ps, gone, set(range(0xD800, 0xE000)))
    assert layout.order(got, {}, {}) == {"A": 0xA000, "B": 0xE000, "C": 0xE100}


def test_what_is_added_to_a_sum_of_many_bytes_is_no_address() -> None:
    tag = origins.NONE
    for i in range(origins.MOST):
        tag = origins.join(tag, frozenset((0x1000 + i,)))
    assert len(tag) == origins.MOST
    for i in range(3):  # (each length adds to the sum and never stands for it)
        tag = origins.join(tag, frozenset((0x2000 + i,)))
        assert tag == origins.SUM


@needs_kickass
def test_a_step_added_row_after_row_is_no_half_of_an_address() -> None:
    from rc64.load import roms

    data, sym = assembled("row_table_step")
    end = 0x801 + len(data) - 2
    got = evidence.run(
        data,
        "prg",
        roms.locate().images,
        SCRIPTS[:1],
        300,
        lambda a: 0x801 <= a < end,
        lambda a: data[2 + a - 0x801] if 0x801 <= a < end else 0,
    )
    halves = {x[k] for x in got["pairs"] for k in ("lo", "hi") if x[k]}
    assert hx(sym["base"] + 1) in halves
    assert not halves & {hx(sym[n] + 1) for n in ("steplo", "stephi", "mask")}

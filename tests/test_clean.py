"""The clean source (clean-source): what a crack left and what nothing uses goes, what is used
stays, the program runs as before, and nothing in the source speaks of what went."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from conftest import needs_kickass
from programs import assembled
from rc64 import cli, lint, pipeline, verify
from rc64.clean import proof, report, run, runs, scrub, view, words
from rc64.clean.candidates import Unit
from rc64.load import roms, vsf
from rc64.publish import start_state
from rc64.store.workspace import Workspace
from rc64.trace import inputs

FRAMES = 20  # (the last byte of `odd` is read in the sixteenth)
CREW = "CRACKED BY THE TESTING CREW"


def _snapshot(prg: bytes, syms: dict[str, int]) -> tuple[bytes, list[dict[str, str]]]:
    """The program in a running machine, the crack's hook in place, and what it changed."""
    load = prg[0] | prg[1] << 8
    ram = bytearray(0x10000)
    ram[load : load + len(prg) - 2] = prg[2:]
    ram[0x21] = 5
    at = syms["call"]
    pokes = [{"addr": f"${at + i:04X}", "before": f"${b:02X}", "after": f"${ram[at + i]:02X}",
              "by": "$0100"} for i, b in enumerate((0x8D, 0x20, 0xD0))]  # fmt: skip
    vic = bytes(0x11) + b"\x1b" + bytes(6) + b"\x14" + bytes(64 - 0x19)
    data = vsf.build(bytes(ram), {"pc": syms["start"], "sp": 0xF6}, port=(0x37, 0x2F), vic=vic)
    origin = {"tool": "rc64 start", "changes": pokes}
    return data + vsf.module(vsf.ORIGIN, 1, 0, json.dumps(origin).encode()), pokes


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> Workspace:
    if shutil.which("kickass") is None or not roms.locate().images:
        pytest.skip("KickAssembler or the C64's ROMs are not installed")
    root = tmp_path_factory.mktemp("clean")
    prg, syms = assembled("cracked")
    data, pokes = _snapshot(prg, syms)
    (root / "c.vsf").write_bytes(data)
    ws = Workspace(root / "ws")
    ws.init(root / "c.vsf", "vsf", None, [])
    proj = ws.project()
    proj["provenance"] = {
        "route": "program_start", "stages": [{"id": "h1", "what": "intro"}],
        "screens": [{"id": "s1", "what": "intro", "before_start": True, "text": [CREW]}],
        "changes": {"pokes": pokes},
    }  # fmt: skip
    ws.write_json(ws.project_path, proj, "project")
    pipeline.analyze(ws)
    pipeline.build(ws)
    assert pipeline.verify_workspace(ws).result.status is verify.Status.PASS
    return ws


@pytest.fixture
def few(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two scripts are enough for a program that reads no key."""
    every = runs.scripts
    monkeypatch.setattr(runs, "scripts", lambda ws, n: every(ws, n)[:2])


def _source(root: Path) -> str:
    files = [root / "main.asm", *sorted((root / "src").rglob("*.asm"))]
    return "\n".join(p.read_text() for p in files)


@needs_kickass
@pytest.mark.usefixtures("few")
def test_without_deep_only_the_crack_goes_and_all_can_be_undone(made: Workspace) -> None:
    syms = assembled("cracked")[1]
    before = _source(made.root)
    got = run.make(made, False, FRAMES, vice=False)
    assert got.done and {u["kind"] for u in got.state["units"]} == {"crack"}
    assert got.state["changed"][0]["was"] == ["sta $D020"]
    text = _source(made.root)
    assert "CRACKED" not in text and "GREETINGS" not in text and "Changed by" not in text
    gone = view.cells(got.state["gone"])
    assert set(range(syms["hook"], syms["more"] + 26)) <= gone and syms["loose"] not in gone
    assert "CRACKED" in _source(made.root / "exact")
    run.revert(made)
    assert _source(made.root) == before and not (made.root / "exact").exists()


@needs_kickass
@pytest.mark.usefixtures("few")
def test_the_deep_clean_source(made: Workspace) -> None:
    syms = assembled("cracked")[1]
    got = run.make(made, True, FRAMES, vice=False)
    s = got.state
    gone = view.cells(s["gone"])
    kinds = {u["kind"] for u in s["units"]}
    assert {"crack", "filler", "unexplained"} <= kinds and all(r["same"] for r in s["tests"][-2:])
    assert syms["last"] not in gone and syms["odd"] not in gone
    assert syms["loose"] in gone and syms["unused"] in gone
    assert s["program"]["moved"] > 0 and s["program"]["bytes"] < s["program"]["was"]
    # the exact source is the original still, and both are checked
    assert cli.main(["verify", str(made.root)]) == 0
    assert made.source_root == made.root / "exact"
    page = (made.docs_dir / report.PAGE).read_text()
    assert "crack" in page and "`exact/`" in page
    shown = view.shown(made)
    assert not [f for f in lint.workspace(shown) if f.code == "removed"]
    # tested again: nothing moved, nothing is asked twice
    again = run.make(made, True, FRAMES, vice=False)
    assert again.state["program"] == s["program"]
    # an edit of the clean source is noticed
    assert run.tested(made)
    res = made.root / "src" / "program.asm"
    res.write_text(res.read_text().replace("and #$07", "and #$03"))
    assert not run.tested(made)
    run.revert(made)


def test_a_group_that_fails_is_split_until_the_one_at_fault_stands_alone() -> None:
    units = [Unit(i, i + 1, "filler", "") for i in range(9)]
    asked = []

    def good(us: list[Unit]) -> bool:
        asked.append(len(us))
        return all(u.start not in (3, 7) for u in us)

    ok, bad = proof.sift(units, good)
    assert [u.start for u in bad] == [3, 7] and len(ok) == 7 and len(asked) < 20


def test_the_two_fills_differ_from_the_program_everywhere() -> None:
    data = b"\x00\x10" + bytes((0x02, 0x00, 0xEA))
    a, b = (proof.memory(v.data, "prg")[0x1000:0x1003] for v in
            proof.fills(data, "prg", {0x1000, 0x1001, 0x1002}))  # fmt: skip
    assert all(x != y != z != x for x, y, z in zip(data[2:], a, b, strict=True))


STATE: dict[str, Any] = {"gone": [["$1000", "$1010"]], "unset": [], "names": ["txt__credit"],
                         "crack": True}  # fmt: skip


def test_sentences_about_what_went_go_and_no_other() -> None:
    s = scrub.Scrub(STATE)
    assert s.text("Draws the screen. The crack hooks it. Then waits.") == \
        "Draws the screen. Then waits."  # fmt: skip
    assert s.text("Ice that is crackling stays.") == "Ice that is crackling stays."
    assert s.text("Head:\n- reads txt__credit\nMore.") == "More."
    sem = {"d:$1000": {"purpose": "x"}, "r:$2000": {"purpose": "Reads txt__credit."},
           "_program": {"docs": {"workings": {"sections": [{"title": "T", "claims": [
               {"text": "The trainer menu is left."}, {"text": "It ticks."}]}]}}}}  # fmt: skip
    got = scrub.semantics(sem, STATE)
    assert "d:$1000" not in got and got["r:$2000"]["purpose"] == ""
    (sec,) = got["_program"]["docs"]["workings"]["sections"]
    assert [c["text"] for c in sec["claims"]] == ["It ticks."]


def test_lint_finds_what_the_clean_source_may_not_say(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "docs").mkdir()
    (tmp_path / "src/a.asm").write_text("    lda txt__credit\n    rts    // the crack's\n")
    (tmp_path / "docs/WORKINGS.md").write_text("It has a trainer.\n")
    (tmp_path / "docs/start.md").write_text("A crack ran first.\n")
    got = words.found(tmp_path, STATE)
    assert [(f, n) for f, n, _w in got] == [("docs/WORKINGS.md", 1), ("src/a.asm", 1),
                                            ("src/a.asm", 2)]  # fmt: skip
    assert words.found(tmp_path, {}) == []


def test_the_start_state_as_lines() -> None:
    cells = {"$0021": 5, **{f"$03{i:02X}": 0 for i in range(20)}}
    state = {"cells": cells, "chips": {"$D020": 6}, "colors": {}, "irq_mask": 0,
             "regs": {"sp": 0xF0, "i": 1}}  # fmt: skip
    got = "\n".join(start_state.before(state, {0xD020: "VIC_BORDER", 0x21: "data__level"}))
    assert "sta VIC_BORDER" in got and "sta data__level" in got and "$0300,x" in got
    last = "\n".join(start_state.last(state))
    assert "ldx #$f0" in last and "cli" not in last


def test_play_presses_the_keys_a_title_waits_for() -> None:
    s = runs.play_script(400, 1)
    assert {k for e in s.events for k in e.keys_down or ()} >= {"space", "return", "f1"}
    assert any(e.joy2 for e in s.events if e.frame > runs.PLAY)


def test_what_follows_a_buffer_closes_up_behind_it() -> None:
    from rc64.render import layout  # noqa: PLC0415

    def piece(name: str, s: int, e: int) -> layout.Piece:
        return layout.Piece(name, s, e)

    ps = [piece("A", 0x1000, 0x1100), piece("B", 0x2000, 0x2010), piece("C", 0x3000, 0x3010)]
    buffer = set(range(0x1180, 0x1200))
    gone = set(range(0x1100, 0x3000)) - buffer - set(range(0x2000, 0x2010))
    at = layout.order(layout.close(ps, gone, buffer), {}, {})
    assert at == {"A": 0x1000, "B": 0x1200, "C": 0x1210}
    # one byte between them that is neither: nothing moves over it
    at = layout.order(layout.close(ps, gone - {0x1150}, buffer), {}, {})
    assert at["B"] == 0x2000


@needs_kickass
def test_an_address_into_a_table_that_went_is_still_written(
    made: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    from rc64.facts import Facts  # noqa: PLC0415
    from rc64.render import addresses, layout, source  # noqa: PLC0415
    from rc64.semantics import tables  # noqa: PLC0415

    facts = Facts.load(made)
    there = min(a for a in source.Renderer(facts).named if a > 0xFF)
    lo = {"half": "lo", "target": "$0302"}
    halves = {1: lo, 2: lo | {"target": f"${there + 1:04X}"}}
    monkeypatch.setattr(tables, "inside", lambda _f: {0x0302: (0x0300, 2), there + 1: (there, 1)})
    monkeypatch.setattr(addresses, "of", lambda _f: halves)
    monkeypatch.setattr(layout, "stays", lambda _f, _a: False)
    r = source.Renderer(facts)
    monkeypatch.setattr(r, "homes", SimpleNamespace(name=lambda a, _cur: r.named[a]), raising=False)
    assert 0x0302 not in r.inside
    addresses.half(r, 1)  # (was a KeyError)
    assert addresses.half(r, 2) == f"<{r.named[there]}+$1"


def test_the_programs_code_in_a_cracks_routine_keeps_what_was_said_about_it() -> None:
    sem = {
        "r:$A000": {"label": "restart", "header": "The crack's.", "status": "final",
                    "comments": {"$8010": "ours", "$A004": "theirs"},
                    "blocks": {"$8000": "Sets the game up. Then waits.", "$8020": "Draws."}},
        "l:$8000": {"label": "start_program"},
        "_program": {"architecture": {"modules": [{"routines": ["r:$A000", "r:$9000"]}]}},
    }  # fmt: skip
    homes = {"r:$8000": {"from": "r:$A000", "spans": [["$8000", "$8100"]]}}
    got = scrub.rehomed(sem, homes)
    r = got["r:$8000"]
    assert (r["label"], r["purpose"]) == ("start_program", "Sets the game up.")
    assert r["header"] == "Sets the game up. Then waits."
    assert (r["comments"], r["blocks"]) == ({"$8010": "ours"}, {"$8020": "Draws."})
    mods = got["_program"]["architecture"]["modules"]
    assert mods[0]["routines"] == ["r:$A000", "r:$9000", "r:$8000"]
    assert "r:$8000" not in sem  # (the stored answers never change)


def test_a_name_only_a_comment_uses_stays_in_a_clean_source() -> None:
    from rc64.render import system_files  # noqa: PLC0415

    row = SimpleNamespace(text="    rts  // see data__second", said=None)
    r = SimpleNamespace(
        f=SimpleNamespace(meta={"clean": {"gone": set()}}), used_external={0x10}, zero_page=set(),
        internal=set(), prose=SimpleNamespace(headers={0x11: "Beside data__third."}),
        labels={0x10: "data__first", 0x11: "data__second", 0x12: "data__third", 0x13: "data__no"},
    )  # fmt: skip
    out = SimpleNamespace(rows={"a.asm": [row]})
    assert system_files.spoken(r, out) == {0x11, 0x12}
    r.f.meta = {}
    assert system_files.spoken(r, out) == set()


def test_code_with_a_header_and_no_purpose_is_explained() -> None:
    from rc64.clean.candidates import Finder  # noqa: PLC0415

    f = Finder.__new__(Finder)
    f.called, f.names = set(), {0x8055: "handle_third_row"}
    f._dead = lambda s, e: set(range(s, e))  # type: ignore[method-assign]
    span, cells = (0x8055, 0x8064), set(range(0x8055, 0x8064))

    def unit(rec: dict[str, str]) -> Unit:
        f.sem = {"c:$8055": rec}
        (u,) = f._code(*span, None, cells)
        return u

    told = unit({"label": "handle_third_row", "header": "Shows the third row.\nMutates:\n- CINV"})
    assert told.refused and told.what == "Shows the third row."
    assert not unit({"label": "unused_copy", "header": "Not used: a second copy."}).refused
    assert not unit({"header": "Never reached: would copy a row."}).refused
    assert not unit({}).refused


def test_scenes_the_documents_forced_are_run_too() -> None:
    def claim(verdict: str, frames: int, *sets: tuple[str, str]) -> dict[str, Any]:
        test = {"script": "joystick", "frames": frames,
                "overrides": [{"addr": a, "value": v} for a, v in sets]}  # fmt: skip
        return {"test": test, "result": {"verdict": verdict}}

    water = ("$9434", "$00")
    docs = {"WORKINGS.md": {"sections": [{"claims": [
        claim("confirmed", 300, water), claim("confirmed", 900, water), claim("confirmed", 500),
        claim("refuted", 400, ("$81E0", "$F0")), {"text": "no test"}]}]},
        "BUGS.md": {"bugs": [claim("confirmed", 200, ("$A3CF", "$01"))]}}  # fmt: skip
    ws = SimpleNamespace(semantics=lambda: {"_program": {"docs": docs}})
    got = runs.forced(ws)  # type: ignore[arg-type]
    assert [(x.name, x.frames) for x in got] == [
        ("joystick with $9434=$00", 900), ("joystick with $A3CF=$01", 200)]  # fmt: skip


def test_a_scene_is_proven_only_as_long_as_it_shows_something_new() -> None:
    def ran(name: str, **at: int) -> dict[str, Any]:
        return {"script": name, "at": {int(k[1:], 16): f for k, f in at.items()}}

    got = runs._telling([ran("idle", c1000=1)], [
        ran("a", c1000=5, c2000=40, c2001=900), ran("b", c2000=7), ran("c", c3000=0)])  # fmt: skip
    assert got == {"a": 901, "b": 0, "c": 1}
    more = [runs.Forced(n, (), inputs.Script([], n), 6000) for n in "abc"]
    told = runs.telling(more, runs.Use(scenes=got))
    assert [(x.name, x.frames) for x in told] == [("a", 901 + runs.AFTER), ("c", 1 + runs.AFTER)]


@needs_kickass
@pytest.mark.usefixtures("few")
def test_code_in_low_memory_stays_whole(tmp_path: Path) -> None:
    """A main loop below `$0400`, a part of it that no run reaches: no byte of an instruction is a
    value the program starts with."""
    if not roms.locate().images:
        pytest.skip("the C64's ROMs are not installed")
    code = bytes.fromhex(
        "78"  # $0340 sei
        "AD01DC"  # lda $DC01
        "C912"  # cmp #$12 (keys no script presses together)
        "D0F9"  # bne $0341
        "200510"  # jsr $1005
        "4C4003"  # jmp $0340
    )
    ram = bytearray(0x10000)
    ram[0x0340 : 0x0340 + len(code)] = code
    ram[0x1005:0x1009] = bytes.fromhex("EE20D060")  # $1005 inc $D020, rts
    vic = bytes(0x11) + b"\x1b" + bytes(6) + b"\x14" + bytes(64 - 0x19)
    data = vsf.build(bytes(ram), {"pc": 0x0340, "sp": 0xF6}, port=(0x37, 0x2F), vic=vic)
    (tmp_path / "low.vsf").write_bytes(data)
    ws = Workspace(tmp_path / "ws")
    ws.init(tmp_path / "low.vsf", "vsf", None, [])
    pipeline.analyze(ws)
    pipeline.build(ws)
    assert pipeline.verify_workspace(ws).result.status is verify.Status.PASS
    got = run.make(ws, True, FRAMES, vice=False)
    assert got.done
    lost = view.cells(got.state["unset"]) | view.cells(got.state["gone"])
    assert not lost & set(range(0x0340, 0x0340 + len(code)))
    assert got.state["program"]["span"][0] == "$0340"  # (the file that is opened brings it)
    assert not {f"${a:04X}" for a in range(0x0340, 0x034E)} & set(got.state["start"]["cells"])


def test_a_named_table_in_low_memory_stays_with_the_entries_no_run_read() -> None:
    """The level tables below `$0400`: a run reads the first levels' entries only."""
    from rc64.clean.candidates import Finder  # noqa: PLC0415

    def obj(s: str, e: str, kind: str) -> Any:
        return SimpleNamespace(id=f"d:{s}", data={"start": s, "end": e, "class": "data",
                                                  "kind": kind})  # fmt: skip

    objects = [obj("$033A", "$034A", "table"), obj("$034A", "$035A", "buffer"),
               obj("$035A", "$036A", "table"), obj("$036A", "$037A", "table")]  # fmt: skip
    f: Any = SimpleNamespace(
        stored=lambda: {0x394}, reach=lambda: (set(range(0x33A, 0x37A)), set(), set()),
        objects=[(int(o.data["start"][1:], 16), int(o.data["end"][1:], 16), o) for o in objects],
        sem={o.id: {"label": "data__x"} for o in objects[:3]}, _idle=lambda _k: False,
        use=SimpleNamespace(written={0x35B}))  # fmt: skip
    assert Finder.standing(f) == {0x394, *range(0x33A, 0x34A)}


def test_an_address_a_scene_sets_moves_with_the_program() -> None:
    ram = bytearray(0x10000)
    ram[0x1000:0x1005] = bytes.fromhex("6D0CDCC91E")  # adc $DC0C, cmp #$1E
    to = {a: a - 0x100 for a in range(0x1000, 0x1100)}
    got = proof.follow(
        ((0x1001, 0x04), (0x1002, 0x10), (0x1004, 0x00)), bytes(ram), to, {0x1000, 0x1003}
    )
    assert got == [(0x1001, 0x04), (0x1002, 0x0F), (0x1004, 0x00)]
    # two bytes that are no address stay as they are
    assert proof.follow(((0x1004, 0x04), (0x1005, 0x10)), bytes(ram), to, {0x1000, 0x1003})[1] == (
        0x1005,
        0x10,
    )
    new = ((0x1000, 0xA9), (0x1001, 0x04), (0x1002, 0x10))  # (another instruction)
    assert proof.follow(new, bytes(ram), to, {0x1000, 0x1003}) == list(new)


def test_what_a_program_finds_in_the_shift_register_is_set_at_its_start(tmp_path: Path) -> None:
    """`LDA $DC0C` in a loop until a loader's value is there: the file that is opened sets it."""
    from rc64.clean import start  # noqa: PLC0415

    images = roms.locate().images
    if not images:
        pytest.skip("the C64's ROMs are not installed")
    ram = bytearray(0x10000)
    ram[0x1000:0x1006] = bytes.fromhex("78AD0CDCD0FB")  # sei; lda $DC0C; bne
    vic = bytes(0x11) + b"\x1b" + bytes(6) + b"\x14" + bytes(64 - 0x19)
    data = vsf.build(bytes(ram), {"pc": 0x1000, "sp": 0xF6}, port=(0x37, 0x2F), vic=vic,
                     cia1=b"\x7f\xff\xff\x00" + bytes(8) + b"\x20" + bytes(11))  # fmt: skip
    todo = [("idle", inputs.Script([], "idle"))]
    use = runs.use(data, "vsf", images, todo, 3)
    got = start.needed(data, images, use, todo, set(range(0x1000, 0x1006)), lambda _a: True)
    assert got["chips"]["$DC0C"] == 0x20

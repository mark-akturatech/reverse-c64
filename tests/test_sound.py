"""The sound export (sound-export): the multi-song PSID writer, the runs and their comparison,
the free checks (schema, order, imports, the isolated converter, the proof), the packet and the
silent case, and the files `write` puts down. Small data only (tests/data/programs/sound_small,
tests/data/sound/converter_small.py.in)."""

from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64.facts import Facts
from rc64.load import sid
from rc64.sound import check, live, machine, packet, psid, tune, vice, write
from rc64.store.workspace import Workspace
from rc64.trace import inputs

DATA = Path(__file__).parent / "data" / "sound"


def test_psid_round_trip_many_songs() -> None:
    data = psid.write(0x1000, 0x1000, 0x1003, b"\x60\x00\x00\x60", songs=5, title="T",
                      author="A", released="1984", clock="PAL", model="6581")  # fmt: skip
    tune, load, body = sid.parse(data)
    assert (tune["songs"], load, body) == (5, 0x1000, b"\x60\x00\x00\x60")
    assert psid.flags(tune) == {"clock": "PAL", "model": "6581"}
    assert (tune["name"], tune["author"], tune["released"]) == ("T", "A", "1984")
    r = sid.parse(psid.write(0x1000, 0x1000, 0, b"\x60", rsid=True, clock="NTSC",
                             model="8580"))[0]  # fmt: skip
    assert r["kind"] == "rsid" and psid.flags(r) == {"clock": "NTSC", "model": "8580"}
    with pytest.raises(psid.PsidError):
        psid.write(0x1000, 0x1000, 0x1003, b"", rsid=True)


def _a(r: Ran, name: str) -> str:
    return f"${r.sym(name):04X}"


def converter(r: Ran, first: int = 0, second: int = 1) -> str:
    end = max(r.sym(n) for n in ("sfx1",)) + 3
    src = (DATA / "converter_small.py.in").read_text()
    for k, v in {"START": "0x0810", "END": hex(end), "INIT": hex(r.sym("snd_init")),
                 "SFX": hex(r.sym("sfx_start")), "PLAY": hex(r.sym("snd_play")),
                 "FIRST": str(first), "SECOND": str(second)}.items():  # fmt: skip
        src = src.replace("{" + k + "}", v)
    return src


def answer(r: Ran) -> dict[str, Any]:
    init, sfx, play = _a(r, "snd_init"), _a(r, "sfx_start"), _a(r, "snd_play")
    site = f"${r.sym('loop') + 10:04X}"  # (the JSR sfx_start in the main loop)

    def ref(*start: dict[str, Any]) -> dict[str, Any]:
        return {"port": None, "harness": None, "setup": [{"call": init, "a": 0}],
                "start": list(start), "play": [{"call": play}]}  # fmt: skip

    return {
        "player": {"kind": "own", "init": init, "play": play, "rate": "frame",
                   "about": "A note list on voice 1, effects on voice 2.",
                   "format": "Notes are frequency high bytes; an effect ends at 0.",
                   "cites": [f"r:{play}"]},
        "sid": {"title": "Sound Small", "author": "rc64 tests", "released": "2026",
                "clock": "PAL", "model": "6581", "rsid": False},
        "sounds": [
            {"id": "s01", "name": "tune", "kind": "music", "group": "ingame",
             "trigger": "the game starts", "sites": [f"${r.sym('start') + 3:04X}"],
             "voices": [1], "loops": True, "frames": 4, "phase": "game",
             "status": "exported", "cites": [f"r:{init}"]},
            {"id": "s02", "name": "low_blip", "kind": "effect", "group": "player",
             "trigger": "never started", "sites": [], "voices": [2], "loops": False,
             "frames": 5, "phase": "game", "status": "exported", "cites": [f"r:{sfx}"]},
            {"id": "s03", "name": "fire_blip", "kind": "effect", "group": "player",
             "trigger": "fire is pressed", "sites": [site], "voices": [2], "loops": False,
             "frames": 4, "phase": "game", "status": "exported", "cites": [f"r:{sfx}"]},
        ],
        "tracks": [
            {"song": 1, "sound": "s01", "frames": 12, "expect": None, "reference": ref()},
            {"song": 2, "sound": "s02", "frames": 8, "expect": None,
             "reference": ref({"call": sfx, "x": 0})},
            {"song": 3, "sound": "s03", "frames": 8, "expect": None,
             "reference": ref({"call": sfx, "x": 1})},
        ],
        "notes": [], "open_questions": [],
    }  # fmt: skip


@needs_kickass
def test_good_answer_passes_every_check_and_proof() -> None:
    r = run("sound_small")
    facts = Facts.load(r.ws)
    found, data, rows = check.check(answer(r), facts, converter(r), {})
    assert found == [] and data is not None
    assert [x["matched"] for x in rows] == [12, 8, 8] and all(x["match"] for x in rows)
    assert sid.parse(data)[0]["songs"] == 3


@needs_kickass
def test_wrong_effect_is_refused_by_the_proof() -> None:
    r = run("sound_small")
    found, _data, rows = check.check(answer(r), Facts.load(r.ws), converter(r, 1, 0), {})
    assert {f.code for f in found} == {"proof"}
    assert "song 2" in found[0].text() and not rows[1]["match"] and rows[0]["match"]
    a = answer(r)
    a["tracks"][1]["expect"] = {"why": "stated on purpose", "registers": ["$D408", "$D40B"]}
    found, _d, _r = check.check(a, Facts.load(r.ws), converter(r, 1, 0), {})
    assert [f.path for f in found] == ["song 3"]


@needs_kickass
@pytest.mark.parametrize(("rule", "edit"), [
    ("order", lambda a: a["tracks"].reverse()),
    ("track_missing", lambda a: a["tracks"].pop()),
    ("schema", lambda a: a["sounds"][0].update(group="player")),
    ("call_unknown", lambda a: a["tracks"][0]["reference"]["play"][0].update(call="$0812")),
])  # fmt: skip
def test_each_check_refuses(rule: str, edit: Any) -> None:
    r = run("sound_small")
    a = copy.deepcopy(answer(r))
    edit(a)
    found, _d, _r = check.check(a, Facts.load(r.ws), converter(r), {}, prove=False)
    assert rule in {f.code for f in found}


def test_converter_imports_are_limited() -> None:
    assert check.imports("import struct, sys\nfrom pathlib import Path\n") == []
    assert {f.code for f in check.imports("import subprocess\n")} == {"converter_import"}
    assert check.imports("from os import system\n") and check.imports("eval('1')\n")
    data, why = check.run_converter("import sys\nraise SystemExit(3)\n", bytes(0x10000))
    assert data is None and why.startswith("exit 3")


@needs_kickass
def test_song_count_against_tracks() -> None:
    r = run("sound_small")
    a = answer(r)
    a["tracks"].pop()
    a["sounds"][2]["status"] = "unused"
    found, _d, _r = check.check(a, Facts.load(r.ws), converter(r), {}, prove=False)
    assert [f.code for f in found] == ["song_count"]


@needs_kickass
def test_packet_and_silent() -> None:
    r = run("sound_small")
    facts = Facts.load(r.ws)
    assert not packet.silent(facts)
    text = packet.build(r.ws, facts)
    assert text == packet.build(r.ws, facts)
    snd = _a(r, "snd_play")
    assert f"### r:{snd}" in text and "writes $D401 at" in text
    assert f"r:{_a(r, 'sfx_start')}" in text  # (it stores into the player's state)
    assert "free for the proof's driver" in text
    assert packet.silent(Facts.load(run("calls_three").ws))


@needs_kickass
def test_write_puts_the_files_down(tmp_path: Path) -> None:
    r = run("sound_small")
    dest = tmp_path / "w"
    shutil.copytree(r.ws.root, dest)
    ws = Workspace(dest)
    facts = Facts.load(ws)
    a = answer(r)
    found, data, rows = check.check(a, facts, converter(r), {})
    assert not found and data is not None
    a["converter_source"] = converter(r)
    rec = write.write(ws, a, data, "sha256:" + "b" * 64, facts, rows)
    name = rec["name"]
    assert (dest / "resources" / f"{name}.sid").read_bytes() == data
    tracks = json.loads((dest / "resources" / f"{name}.tracks.json").read_text())
    assert [t["name"] for t in tracks["tracks"]] == ["tune", "low_blip", "fire_blip"]
    sl = (dest / "resources" / f"{name}.songlengths").read_text()
    assert sl.splitlines()[1].endswith("=0:03.990 0:01.097 0:01.077")
    assert "| fire_blip | effect | player |" in (dest / "docs" / "SOUND.md").read_text()
    assert (dest / "resources" / f"{name}_sid.py").read_text().startswith("# Rebuilds")
    cur = write.current(ws.semantics())
    assert cur is not None and cur["tracks"] == 3
    # a run on another file (an answer being tried) leaves the written file's docs alone
    doc = dest / "docs" / "SOUND.md"
    doc.write_text("as it was")
    write.refresh(ws, a, ws.semantics(), "0" * 32)
    assert doc.read_text() == "as it was"
    write.refresh(ws, a, ws.semantics(), cur["sid_md5"])
    assert "| fire_blip | effect | player |" in doc.read_text()


def test_compare_lists_the_first_difference() -> None:
    a = machine.Run([(0, 0x18, 15), (1, 1, 10), (2, 1, 20)], "", 2)
    b = machine.Run([(0, 0x18, 15), (1, 1, 10), (2, 1, 21)], "", 2)
    c = machine.compare(a, b, 2)
    assert (c["matched"], c["match"], c["differences"][0]["frame"]) == (1, False, 2)
    assert c["registers"] == {"$D401": 1}


@needs_kickass
def test_a_step_sets_a_cell_only_where_the_program_stores() -> None:
    """A sound started inline: the recipe sets the player's cells as the cited stores do."""
    r = run("sound_small")
    facts = Facts.load(r.ws)
    a = answer(r)
    sfx = r.sym("sfx_start")
    lo, hi = r.sym("sfx1") & 0xFF, r.sym("sfx1") >> 8
    steps = [
        {"set": "$FB", "value": lo, "site": f"${sfx + 3:04X}"},
        {"set": "$FC", "value": hi, "site": f"${sfx + 8:04X}"},
        {"set": _a(r, "sfx_pos"), "value": 0, "site": f"${sfx + 12:04X}"},
        {"set": _a(r, "sfx_on"), "value": 1, "site": f"${sfx + 17:04X}"},
    ]
    a["tracks"][2]["reference"]["start"] = steps
    found, _d, rows = check.check(a, facts, converter(r), {})
    assert found == [] and rows[2]["match"]
    steps[0]["site"] = f"${sfx:04X}"  # (a load, no store)
    steps[3]["set"] = _a(r, "pos")  # (that store writes another cell)
    found, _d, _r = check.check(a, facts, converter(r), {}, prove=False)
    assert [f.code for f in found] == ["set_unknown", "set_unknown"]


def test_calls_return_by_rti_as_well() -> None:
    """A handler ending in RTI, and one that pulls Y, X and A first, are calls too."""
    rti = bytes.fromhex("8d01d440")  # STA $D401 / RTI
    irq = bytes.fromhex("8d08d468a868aa6840")  # STA $D408 / PLA TAY PLA TAX PLA RTI
    t = tune.Tune([(0x1000, rti), (0x1100, irq)], [tune.Set(0xD418, 15)],
                  [tune.Call(0x1000, 7, returns="rti"), tune.Call(0x1100, 9, returns="irq")],
                  2)  # fmt: skip
    got = machine.run(t, {})
    assert got.stop == ""
    assert got.writes == [(0, 0x18, 15), (1, 1, 7), (1, 8, 9), (2, 1, 7), (2, 8, 9)]


def test_a_silent_track_is_refused_and_an_excuse_covers_only_its_registers() -> None:
    row: dict[str, Any] = {"song": 1, "match": True, "silent": True}
    assert [f.code for f in check.proof_findings({"tracks": [{"song": 1}]}, [row])] == [
        "silent_track"
    ]
    row = {"song": 1, "registers": {"$D401": 2, "$D404": 1}}
    assert not check.excused(row, {"why": "noise", "registers": ["$D401"]})
    assert check.excused(row, {"why": "noise", "registers": ["$D401", "$D404"]})


@needs_kickass
def test_the_program_on_its_own_plays_the_songs() -> None:
    r = run("sound_small")
    a = answer(r)
    _f, data, _r = check.check(a, Facts.load(r.ws), converter(r), {}, prove=False)
    assert data is not None
    play = r.sym("snd_play")
    sc = inputs.from_json({"events": [{"frame": 0, "joy2": ["fire"]}, {"frame": 1, "joy2": []}]})
    stream = live.Stream({play, 0x0002})
    assert live.on_machine(r.prg, "prg", {}, 3, sc, stream) == ""
    assert stream.groups(0x0002) == []  # never entered
    groups = stream.groups(play)
    songs = [machine.run(tune.export_tune(data, n, 8), {}) for n in (1, 2, 3)]
    got = [live.align(s, 8, groups) for s in songs]
    assert got[0]["heard"] and not got[1]["heard"]  # (effect 0 is never started)
    # the run ends at the first look that finds the wanted song heard whole
    early = live.Stream({play})
    early.enough = live.until(early, [(songs[0], 8, play, None)])
    assert live.on_machine(r.prg, "prg", {}, 900, sc, early) == ""
    assert early.ended == live.ASK
    never = live.Stream({play})
    never.enough = live.until(never, [(songs[1], 8, play, None)])
    assert live.on_machine(r.prg, "prg", {}, 300, sc, never) == "" and never.ended is None


def test_align_hears_a_song_to_its_last_store() -> None:
    song = machine.Run([(1, 4, 0x81), (2, 1, 5), (3, 1, 6), (4, 4, 0x80)], "", 7)
    groups: list[tuple[int, live.Group]]
    groups = [(9, [(4, 0x81)]), (10, [(1, 5)]), (11, [(1, 6)]), (12, [(4, 0x80)])]
    # silent frames after the last store need not follow: another sound may start there
    got = live.align(song, 7, [*groups, (13, []), (14, [(4, 0x41)]), (15, [])])
    assert got["heard"] and got["matched"] == 5 and got["then"]["program"] == "04=41"
    # after the player's last call the program's own stores follow in the same group
    long: tuple[int, live.Group] = (12, [(4, 0x80), *[(1, n) for n in range(40)]])
    assert live.align(song, 7, [*groups[:3], long])["heard"]
    got = live.align(song, 7, [*groups[:3], long, (13, [])])
    assert not got["heard"] and got["then"]["program"].endswith("and 29 more stores")
    # a loop is heard when it was seen twice round
    loop = machine.Run([(f, 4, f % 2) for f in range(1, 9)], "", 8)
    part: list[tuple[int, live.Group]]
    part = [(6, [(1, 9)]), (7, [])]
    part[:0] = [(f, [(4, f % 2)]) for f in range(1, 6)]
    assert live.align(loop, 8, part, 2)["heard"] and not live.align(loop, 8, part)["heard"]

    # another sound on a voice the song only silences does not hide it
    song.writes = sorted([*song.writes, (1, 0x0B, 0), (2, 0x0B, 0)])
    other = [(f, [(0x0B, 0x41), *g]) for f, g in groups]
    assert live.align(song, 7, other)["heard"]


def test_live_lines_give_each_song_its_best_run() -> None:
    def row(song: int, matched: int, heard: bool) -> dict[str, Any]:
        return {"song": song, "matched": matched, "frames": 9, "heard": heard, "at_frame": 7,
                "then": {"song": "", "program": "04=00"}}  # fmt: skip

    a, b = [row(1, 5, False), row(2, 0, False)], [row(1, 9, True), row(2, 0, False)]
    runs = [{"script": s, "backend": m, "frames": 50, "stop": "", "rows": rows}
            for s, m, rows in (("a", "VICE", a), ("b", "rc64's machine", b))]  # fmt: skip
    text = write.live_lines(runs)
    assert "- song 1: heard whole (b, rc64's machine, frame 7)" in text
    assert "- song 2: not heard" in text
    assert any("5 of 9 frames alike; then" in x for x in write.live_lines(runs[:1]))


def test_a_track_that_differs_without_the_waits_is_played_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A player that looks at the raster line may differ at full speed: that is no verdict."""
    from types import SimpleNamespace  # noqa: PLC0415

    t = tune.Tune([], [], [], 1)
    monkeypatch.setattr(tune, "export_tune", lambda *_a: t)
    monkeypatch.setattr(tune, "reference_tune", lambda *_a: t)
    facts: Any = SimpleNamespace(image=SimpleNamespace(data=b"", mask=b""))
    good, bad = [machine.Run([(1, 4, v)], "", 1) for v in (0x11, 0x21)]
    asked: list[int] = []

    def again(ts: list[tune.Tune]) -> list[machine.Run]:
        asked.append(len(ts))
        return [good, good]

    answer: dict[str, Any] = {"tracks": [{"song": n, "frames": 1, "reference": {}} for n in (1, 2)]}
    rows = check.proof(answer, facts, b"", {}, lambda _ts: [good, good, good, bad], again)
    assert [r["match"] for r in rows] == [True, True] and asked == [2]


def test_the_driver_waits_for_a_frame_only_when_asked() -> None:
    t = tune.Tune([], [], [], 1)
    slow, fast = vice.driver(t, 0xC000), vice.driver(t, 0xC000, wait=False)
    assert bytes.fromhex("2c11d0") in slow[0] and bytes.fromhex("2c11d0") not in fast[0]


def test_a_difference_that_stays_is_not_played_to_the_end() -> None:
    good, bad = [machine.Run([(3, 4, v)], "", 9000) for v in (0x11, 0x21)]
    t = tune.Tune([], [], [], 9000)
    played: list[int] = []

    def again(ts: list[tune.Tune]) -> list[machine.Run]:
        played.append(ts[0].frames)
        return [good, bad]

    first = machine.compare(good, bad, 9000)
    assert check._again(t, t, first, again) == first and played == [3 + check.AGAIN]

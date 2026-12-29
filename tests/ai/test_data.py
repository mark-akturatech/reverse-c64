"""The data pass: groups, packet, answer checks, records with the settled view
and versions, `_formats`, game-variable tables as poke candidates, cut content, triage of data
packets, batches, the post-tool hook and previews redrawn from the settled view, on the test
program `data_game` (a per-side energy table, a step table read at two of its four entries, a
title, an unread string, a sprite frame and an own charset). Answers are synthetic: no model is
called."""

from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64.ai import (
    data_check,
    data_cut,
    data_groups,
    data_packet,
    data_write,
    poke_candidates,
    pokes,
    triage,
)
from rc64.ai.overview import Finding
from rc64.cli import main
from rc64.facts import Facts
from rc64.render import png
from rc64.store.workspace import Workspace
from tracehelp import with_profile

pytestmark = needs_kickass
KEY1, KEY2, KEY3 = ("sha256:" + c * 64 for c in "123")


def _ran() -> Ran:
    r = run("data_game")
    assert r.gate == "PASS"
    return r


def _copy(r: Ran, tmp: Path, name: str = "bilbyprog") -> Workspace:
    dest = tmp / name
    shutil.copytree(r.ws.root, dest)
    return Workspace(dest)


def _a(r: Ran, sym: str, off: int = 0) -> str:
    return f"${r.sym(sym) + off:04X}"


def _site(r: Ran, start: str, end: str, opcode: int) -> str:
    """The first instruction with `opcode` between two symbols."""
    for a in range(r.sym(start), r.sym(end)):
        if r.prg[a - 0x0801 + 2] == opcode:
            return f"${a:04X}"
    raise AssertionError(f"no ${opcode:02X} between {start} and {end}")


def gid(r: Ran, sym: str) -> str:
    return data_groups.group_of(Facts.load(r.ws), _a(r, sym)).gid


def tables_answer(r: Ran) -> dict[str, Any]:
    """The group of `energy` and `steps` (three objects the static pass cut)."""
    f = Facts.load(r.ws)
    g = data_groups.group_of(f, _a(r, "energy"))
    objs = []
    for o in g.objects:
        a = f"${o.start:04X}"
        if o.start == r.sym("energy"):
            objs.append({"object": a, "label": "data__side_energy_list", "purpose": "Energy.",
                         "header": "Energy left for each side (0 or 1); 0 ends the game.",
                         "kind": "state",
                         "elements": {"count": 2, "stride": 1, "index": "side",
                                      "meaning": "energy left",
                                      "game_variable": {"role": "energy", "text": "9 at start."}},
                         "cites": [o.oid]})  # fmt: skip
        else:
            objs.append({"object": a, "label": f"data__step_{o.start:04x}_list",
                         "purpose": "Steps.", "header": "Energy taken per tick.",
                         "kind": "table", "cites": [o.oid]})  # fmt: skip
    return {"objects": objs, "open_questions": [], "findings": []}


def gfx_answer(r: Ran) -> dict[str, Any]:
    d021 = _site(r, "start", "init", 0x8D)  # the first `STA abs` is `sta $d021`
    return {"objects": [
        {"object": "$2000", "label": "data__ball_sprite", "purpose": "The ball.",
         "header": "One multicolour sprite frame.", "kind": "sprites", "mode": "multicolour",
         "colours": {"background": {"value": 6, "cites": [f"ins:{d021}"]}},
         "frames": [{"label": "ball", "first": 0, "count": 1}], "cites": ["d:$2000"]},
        {"object": "$3000", "label": "data__font", "purpose": "The font.",
         "header": "Eight glyphs.", "kind": "charset", "mode": "hires", "cites": ["d:$3000"]},
    ], "open_questions": [], "findings": []}  # fmt: skip


def test_groups() -> None:
    r = _ran()
    f = Facts.load(r.ws)
    gs = {g.gid: g for g in data_groups.groups(f)}
    # energy (two objects) and steps: one family, one accessor, neighbours
    assert len(gs[gid(r, "energy")].objects) >= 2
    # the BASIC stub and the padding are in no group; neither is the sprite pointer cell
    assert not any(o.kind in ("basic_stub", "padding") for g in gs.values() for o in g.objects)
    assert "data:$2000" in gs and {o.start for o in gs["data:$2000"].objects} == {0x2000, 0x3000}
    with pytest.raises(KeyError):
        data_groups.group_of(f, "$0801")


def test_packet_same_on_copies(tmp_path: Path) -> None:
    r = _ran()
    a, b = _copy(r, tmp_path, "quokkaone"), _copy(r, tmp_path, "quokkatwo")
    ta = data_packet.build(a, Facts.load(a), "data:$2000")
    tb = data_packet.build(b, Facts.load(b), "data:$2000")
    assert ta == tb and data_packet.key(ta) == data_packet.key(tb)
    assert "quokka" not in ta
    assert "frame 0 at $2000:" in ta and "glyphs 0-7 at $3000:" in ta
    assert "sta $D021 value $06" in ta.replace("sta $D021  value", "sta $D021 value")
    t = data_packet.build(a, Facts.load(a), gid(r, "energy"))
    assert "index x in {$00,$01}" in t or "index x in {$01,$00}" in t
    assert "## object" in t and "accessed at" in t


def test_checks(tmp_path: Path) -> None:
    r = _ran()
    ws = _copy(r, tmp_path)
    f = Facts.load(ws)
    g = gid(r, "energy")
    assert data_check.check(tables_answer(r), f, ws, g) == []
    assert data_check.check(gfx_answer(r), f, ws, "data:$2000") == []

    def codes(a: dict[str, Any], group: str = "data:$2000") -> list[str]:
        return [x.code for x in data_check.check(a, f, ws, group)]

    bad = gfx_answer(r)
    bad["objects"].pop()
    assert codes(bad) == ["missing_object"]
    bad = gfx_answer(r)
    bad["objects"][1]["mode"] = None
    assert codes(bad) == ["mode_missing"]
    bad = gfx_answer(r)
    bad["objects"][0]["colours"]["background"]["value"] = 7
    assert codes(bad) == ["colour_value"]
    bad = gfx_answer(r)
    bad["objects"][0]["colours"]["sprite"] = {"value": 1, "cites": ["d:$2000"]}
    assert codes(bad) == ["colour_not_stored"]
    bad = gfx_answer(r)
    bad["objects"][0]["frames"] = [{"label": "x", "first": 0, "count": 2}]
    assert codes(bad) == ["frames_bad"]
    bad = gfx_answer(r)
    bad["objects"][0]["cites"] = ["overview"]
    assert codes(bad) == ["no_cite"]
    bad = tables_answer(r)
    bad["objects"][0]["elements"]["count"] = 9
    assert codes(bad, g) == ["elements_bad"]
    bad = tables_answer(r)
    bad["objects"][-1]["format"] = {"name": "Bad Name", "values": []}
    assert codes(bad, g) == ["format_bad"]
    bad = tables_answer(r)
    bad["objects"][-1]["cut"] = [{"kind": "lost", "text": "x", "cites": []}]
    assert codes(bad, g) == ["cut_bad"]
    bad = tables_answer(r)
    bad["objects"][0]["kind"] = "sprites"
    bad["objects"][0]["mode"] = "hires"
    bad["objects"][0]["elements"] = None
    assert codes(bad, g) == ["kind_size"]
    text = gid(r, "unused_text")
    t = {
        "objects": [
            {
                "object": _a(r, "unused_text"),
                "label": "txt__secret_level",
                "purpose": "Unshown.",
                "header": "Never printed.",
                "kind": "text",
                "text": {"shown": False},
                "cites": [f"d:{_a(r, 'unused_text')}"],
            }
        ]
    }
    assert codes(t, text) == ["text_bad"]


def test_colour_copies_show_and_check_their_bytes(tmp_path: Path) -> None:
    from rc64.store.records import Record

    r = _ran()
    ws = _copy(r, tmp_path)
    real = Facts.load(ws)
    # a copy of three bytes from the sprite frame ($00 $7E $00) into $D021-$D023
    cp = Record("copy:$2000>$D021", "copy", "derived", {"src": "$2000", "src_end": "$2003",
                "dst": "$D021", "dst_end": "$D024", "len": 3, "sites": ["$0900"]})  # fmt: skip
    f = Facts([*real.records, cp], real.meta, real.image)
    got = data_packet.copied_bytes(f, cp)
    assert got == {0xD021: 0, 0xD022: 0x7E, 0xD023: 0}
    a = gfx_answer(r)
    a["objects"][0]["colours"]["background"] = {"value": 0, "cites": [cp.id]}
    assert data_check.check(a, f, ws, "data:$2000") == []
    a["objects"][0]["colours"]["background"]["value"] = 6
    assert [x.code for x in data_check.check(a, f, ws, "data:$2000")] == ["colour_value"]


def test_write_versions_formats_and_game_variable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    r = _ran()
    ws = _copy(r, tmp_path)
    g = gid(r, "energy")
    ans = tables_answer(r)
    ans["objects"][-1]["format"] = {"name": "step_size", "values": [
        {"value": "$02", "meaning": "a slow step"}], "cites": []}  # fmt: skip
    got = data_write.write(ws, ans, KEY1, Facts.load(ws), g)
    assert not got["unchanged"] and got["game_variables"] == 1 and got["formats"] == ["step_size"]
    sem = ws.semantics()
    key = f"d:{_a(r, 'energy')}"
    assert sem[key]["asset"]["kind"] == "state" and sem[key]["asset"]["by"] == "ai-data"
    assert sem[key]["ai"]["game_variable"]["table"] is True
    assert sem["_formats"]["step_size"]["values"][0]["value"] == "$02"
    again = copy.deepcopy(ans)
    again["objects"][0]["label"] = "data__energy_by_side_list"
    data_write.write(ws, again, KEY2, Facts.load(ws), g)
    rec = ws.semantics()[key]
    assert (
        rec["ai"]["version"] == 2 and rec["ai"]["history"][-1]["label"] == "data__side_energy_list"
    )
    with pytest.raises(data_write.DataError) as e:
        data_write.write(ws, ans, KEY3, Facts.load(ws), g)
    assert e.value.findings[0].code == "flip_back"
    assert main(["ai", "data", "show", str(ws.root)]) == 0
    assert "energy" in capsys.readouterr().out


def test_record_and_replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = _ran()
    ws = _copy(r, tmp_path)
    ans = tmp_path / "a.json"
    ans.write_text(json.dumps(gfx_answer(r)))
    store = tmp_path / "store.jsonl"
    args = ["--store", str(store)]
    assert main(["ai", "data", "record", "data:$2000", str(ws.root), "--answer", str(ans),
                 *args]) == 0  # fmt: skip
    rec = json.loads(store.read_text().splitlines()[-1])
    assert rec["actions"] == [["ai", "data", "write", "data:$2000"]] and rec["task"] == "data"
    fresh = _copy(r, tmp_path, "fresh")
    monkeypatch.setenv("RC64_AI_MODE", "replay")
    assert main(["ai", "data", "write", "data:$2000", str(fresh.root), *args]) == 0
    assert fresh.semantics()["d:$2000"]["label"] == "data__ball_sprite"
    assert main(["ai", "data", "write", gid(r, "energy"), str(fresh.root), *args]) == 11


def _pixels(path: Path) -> list[bytearray]:
    return png.read(path.read_bytes())[2]


def test_previews_from_the_settled_view(tmp_path: Path) -> None:
    r = _ran()
    plain = _copy(r, tmp_path, "plain")
    assert main(["build", str(plain.root)]) == 0
    before = {p.name: p.read_bytes() for p in (plain.root / "docs" / "assets").iterdir()}
    again = _copy(r, tmp_path, "again")
    assert main(["build", str(again.root)]) == 0  # no settled view: the same files
    assert {p.name: p.read_bytes() for p in (again.root / "docs" / "assets").iterdir()} == before
    ws = _copy(r, tmp_path)
    data_write.write(ws, gfx_answer(r), KEY1, Facts.load(ws), "data:$2000")
    assert main(["analyze", str(ws.root)]) == 0
    assert main(["build", str(ws.root)]) == 0
    assert main(["verify", str(ws.root)]) == 0
    pic = _pixels(ws.root / "docs" / "assets" / "data__ball_sprite.png")
    # multicolour: pixels two wide, the background the program's own colour 6 (scale 3)
    # (multicolour0 is the program's $D025 store, 2: observed by the static pass)
    assert pic[0][0] == 6 and set(pic[0]) <= {6, 2, 1, 11}
    assert any(v == 11 for row in pic for v in row)  # (pair 11 in $FF: multicolour1)
    gallery = (ws.root / "docs" / "ASSETS.md").read_text()
    assert "background 6 (from ins:" in gallery and "frames | ball: 0-0" in gallery
    # a charset settled as a table loses its picture
    t = gfx_answer(r)
    t["objects"][1] = {"object": "$3000", "label": "data__glyph_table_list",
                       "purpose": "Bytes.", "header": "A table.", "kind": "table",
                       "cites": ["d:$3000"]}  # fmt: skip
    data_write.write(ws, t, KEY2, Facts.load(ws), "data:$2000")
    assert main(["analyze", str(ws.root)]) == 0
    assert main(["build", str(ws.root)]) == 0
    names = {p.name for p in (ws.root / "docs" / "assets").iterdir()}
    assert not any("3000" in n or "glyph_table" in n for n in names)


def test_frames_counted_at_the_sheets_own_stride() -> None:
    """Four frames of 54 bytes: 216 bytes hold three VIC blocks, the sheet four frames."""
    r = with_profile(run("gfx_shown"), 60)
    f = Facts.load(r.ws)

    def bad(count: int) -> bool:
        o = {"object": _a(r, "frames"), "kind": "sprites",
             "frames": [{"label": "turn", "first": 0, "count": count}]}  # fmt: skip
        out: list[Finding] = []
        data_check._frames(o, 0, 216, f, out)
        return bool(out)

    assert not bad(4)
    assert bad(5)


def test_blank_bytes_settled_as_a_screen_get_no_picture(tmp_path: Path) -> None:
    """Bytes of one value are filled at run time: a settled graphics kind draws nothing."""
    r = _ran()
    ws = _copy(r, tmp_path)
    ans = tables_answer(r)
    one = next(o for o in ans["objects"] if o["object"] == _a(r, "energy"))
    one |= {"kind": "screen", "mode": "hires"}
    del one["elements"]
    assert data_check.check(ans, Facts.load(ws), ws, gid(r, "energy")) == []
    data_write.write(ws, ans, KEY1, Facts.load(ws), gid(r, "energy"))
    assert main(["analyze", str(ws.root)]) == 0
    assert main(["build", str(ws.root)]) == 0
    gallery = (ws.root / "docs" / "ASSETS.md").read_text()
    assert f"{one['label']}.png" not in gallery


def test_cites_of_an_object_merged_into_another(tmp_path: Path) -> None:
    """A stored answer cites an object of an earlier analysis whose bytes today's lies over: the
    write cites the object that holds them; a fresh answer's check still refuses the id."""
    r = _ran()
    ws = _copy(r, tmp_path)
    f = Facts.load(ws)
    ans = gfx_answer(r)
    ans["objects"][1]["cites"] = ["d:$3000", "d:$3010"]
    assert [x.code for x in data_check.check(ans, f, ws, "data:$2000")] == ["unknown_cite"]
    data_write.write(ws, ans, KEY1, f, "data:$2000")
    assert "d:$3010" not in json.dumps(ws.semantics())
    ans["objects"][1]["cites"] = ["d:$0002"]  # (no object holds it)
    with pytest.raises(data_write.DataError):
        data_write.write(ws, ans, KEY2, f, "data:$2000")


def test_strings_as_text_and_cut_content(tmp_path: Path) -> None:
    r = _ran()
    ws = _copy(r, tmp_path)
    f = Facts.load(ws)
    items = data_cut.gather(f, ws.semantics())
    # the title loop's index is unknown, so the tool cannot say the text is never read
    assert not any(i["start"] == _a(r, "unused_text") for i in items)
    g = gid(r, "unused_text")
    t = {"objects": [{"object": _a(r, "unused_text"), "label": "txt__secret_level",
                      "purpose": "Never shown.", "header": "A level name nothing prints.",
                      "kind": "text",
                      "text": {"shown": False, "cites": [f"d:{_a(r, 'unused_text')}"]},
                      "cites": [f"d:{_a(r, 'unused_text')}"]}]}  # fmt: skip
    data_write.write(ws, t, KEY1, Facts.load(ws), g)
    assert main(["ai", "data", "cut", str(ws.root), "--run", "t"]) == 0
    cut = ws.semantics()["_program"]["cut_content"]
    kinds = {(i["kind"], i["status"]) for i in cut["items"]}
    assert ("text_never_shown", "draft") in kinds
    assert (ws.root / "docs" / "CUT-CONTENT.md").read_text().count("Text never shown") == 1
    assert main(["analyze", str(ws.root)]) == 0
    assert main(["build", str(ws.root)]) == 0
    gallery = (ws.root / "docs" / "ASSETS.md").read_text()
    assert "SECRET LEVEL" in gallery and "never shown" in gallery


def test_entries_never_indexed() -> None:
    r = _ran()
    f = Facts.load(r.ws)
    # the static pass bounds `steps` to the entry it sees read (index 0); the three bytes after
    # it are unclassified, and the packet shows them; over all four, entries 1-3 are never read
    s = r.sym("steps")
    ob = data_groups.Obj(f"d:${s:04X}", s, s + 4, "table", frozenset())
    got = data_cut.never_indexed(f, ob)
    assert got is not None and got[0] == [1, 2, 3]
    text = data_packet.build(r.ws, f, gid(r, "steps"))
    assert f"followed by unclassified bytes ${s + 1:04X}-${s + 3:04X}: 03 04 05" in text


def test_island_that_lost_to_data_is_no_cut_code() -> None:
    from rc64.store.records import Record

    def isl(a: str, prov: dict[str, Any] | None) -> list[Record]:
        return [
            Record(f"island:${a}", "island", "inferred", {"start": f"${a}", "end": "$2000",
                   "instructions": 4}, prov=prov),
            Record(f"dead_code_class:${a}", "dead_code_class", "inferred",
                   {"island": f"island:${a}", "class": "unused_routine", "why": "w"}),
        ]  # fmt: skip

    f = _ran()
    real = Facts.load(f.ws)
    recs = isl("1000", None) + isl("1800", {"rejected": {"by": "resolve", "why": "lost"}})
    fake = Facts(recs, real.meta, real.image)
    assert [i["start"] for i in data_cut.islands(fake, {})] == ["$1000"]


def test_table_pokes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = _ran()
    ws = _copy(r, tmp_path)
    data_write.write(ws, tables_answer(r), KEY1, Facts.load(ws), gid(r, "energy"))
    f = Facts.load(ws)
    energy = _a(r, "energy")
    c = next(x for x in poke_candidates.candidates(f) if x["cell"] == energy)
    assert c["table"]["count"] == 2 and c["init"][0]["value"] == "$09"
    assert {s["mn"] for s in c["steps"]} >= {"dec", "sbc/sta"}
    monkeypatch.setattr(pokes, "scripts", lambda _ws: {"idle": {"events": [], "frames": 500}})
    test = {
        "script": "idle",
        "frames": 300,
        "watch": [energy, _a(r, "energy", 1)],
        "expect": {"kind": "value", "cell": _a(r, "energy", 1), "value": "$63"},
    }
    good: dict[str, Any] = {"pokes": [
        {"id": "energy_99", "kind": "set", "variable": energy,
         "bytes": [{"addr": c["init"][0]["operand"], "value": "$63"}], "effect": "99 energy.",
         "test": test, "cites": [f"d:{energy}"]},
        {"id": "energy_side1", "kind": "set", "variable": energy,
         "bytes": [{"addr": _a(r, "energy", 1), "value": "$63"}], "effect": "Side 1 at 99.",
         "test": test, "cites": [f"d:{energy}"]},
        {"id": "no_drain", "kind": "patch", "variable": energy,
         "bytes": [{"addr": c["steps"][0]["site"], "value": "$EA"},
                   {"addr": f"${int(c['steps'][0]['site'][1:], 16) + 1:04X}", "value": "$EA"},
                   {"addr": f"${int(c['steps'][0]['site'][1:], 16) + 2:04X}", "value": "$EA"}],
         "effect": "Side 0 keeps its energy.",
         "test": {**test, "expect": {"kind": "steady", "cell": energy, "direction": "down"}},
         "cites": [f"d:{energy}"]},
    ], "not_poked": [], "open_questions": [], "findings": []}  # fmt: skip
    assert pokes.check(good, f, ws) == []
    out = copy.deepcopy(good)
    out["pokes"][1]["bytes"][0]["addr"] = _a(r, "steps")
    assert [x.code for x in pokes.check(out, f, ws)] == ["set_not_init"]


def test_triage_of_data_packets(tmp_path: Path) -> None:
    r = _ran()
    ws = _copy(r, tmp_path)
    text = data_packet.build(ws, Facts.load(ws), "data:$2000")
    ans = gfx_answer(r)
    d021 = ans["objects"][0]["colours"]["background"]["cites"][0][4:]
    # a byte of the sprite changed: its own facts, re-asked
    moved = text.replace("frame 0 at $2000:\n  +00 ......", "frame 0 at $2000:\n  +00 #.....", 1)
    assert moved != text and triage.decide(text, moved, ans).decision == triage.REASK
    # a line about the colour store the answer cites: the cheap question
    lines = text.splitlines()
    at = next(i for i, ln in enumerate(lines) if ln.startswith(f"{d021} sta"))
    lines[at] += " (reworded)"
    assert triage.decide(text, "\n".join(lines), ans).decision == triage.QUESTION
    # a colour store the answer does not cite: carried
    lines = text.splitlines()
    at = next(i for i, ln in enumerate(lines) if " sta $D025" in ln)
    lines[at] += " (reworded)"
    assert triage.decide(text, "\n".join(lines), ans).decision == triage.CARRY


def test_batches_and_hook(tmp_path: Path) -> None:
    from rc64 import hooks
    from rc64.ai import batch, plan

    r = _ran()
    ws = _copy(r, tmp_path)
    cfg = plan.load_tiers(None)
    st = batch.variable_status(ws, cfg, None, {"data:$2000"}, "data")
    assert [x["subject"] for x in st["left"]] == ["data:$2000"]
    assert batch.prompt(ws, ["data:$2000"], "t", None, None, "data").startswith(
        f"/re-data {ws.root} data:$2000"
    )
    f = Facts.load(ws)
    data_write.write(ws, gfx_answer(r), data_packet.key(data_packet.build(ws, f, "data:$2000")),
                     f, "data:$2000")  # fmt: skip
    assert batch.variable_status(ws, cfg, None, {"data:$2000"}, "data")["fixpoint"]
    d = ws.dir / "ai" / "data" / "data_2000"
    d.mkdir(parents=True)
    bad = gfx_answer(r)
    bad["objects"].pop()
    (d / "answer.json").write_text(json.dumps(bad))
    got = hooks.post_tool({"tool_input": {"file_path": str(d / "answer.json")}})
    assert got is not None and got["decision"] == "block" and "missing_object" in got["reason"]


def test_moved_key_goes_through_the_triage(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    r = _ran()
    ws = _copy(r, tmp_path)
    ans = tmp_path / "a.json"
    ans.write_text(json.dumps(tables_answer(r)))
    g = gid(r, "energy")
    assert main(["ai", "data", "record", g, str(ws.root), "--answer", str(ans)]) == 0
    assert main(["ai", "data", "write", g, str(ws.root)]) == 0
    # the accessor routine gets a draft name: the packet's key moves
    assert main(["set", "-w", str(ws.root), "label", "r:$080E", "start_duel"]) == 0
    capsys.readouterr()
    assert main(["ai", "data", "packet", g, str(ws.root), "--json"]) == 0
    info = json.loads(capsys.readouterr().out)
    assert info["triage"] is not None and info["triage"]["from"] != info["key"]
    assert info["triage"]["do"] in ("carry", "ask", "reask")


def test_recorded_not_written_and_left_by_a_limit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An answer file naming the group's objects is
    pending; a recorded answer is left to write, not given up."""
    from rc64.ai import batch, plan

    r = _ran()
    ws = _copy(r, tmp_path)
    capsys.readouterr()

    def packet() -> dict[str, Any]:
        assert main(["ai", "data", "packet", "data:$2000", str(ws.root), "--json"]) == 0
        out: dict[str, Any] = json.loads(capsys.readouterr().out)
        return out

    f = Path(packet()["answer_file"])
    part = gfx_answer(r)
    part["objects"].pop()
    f.write_text(json.dumps(part))
    assert packet()["pending_answer"] is None  # one of two objects
    f.write_text(json.dumps(gfx_answer(r)))
    assert packet()["pending_answer"] == str(f)
    assert main(["ai", "data", "record", "data:$2000", str(ws.root), "--answer", str(f)]) == 0
    st = batch.variable_status(ws, plan.load_tiers(None), None, {"data:$2000"}, "data")
    assert st["left"] == [{"subject": "data:$2000", "write_only": True}] and not st["fixpoint"]

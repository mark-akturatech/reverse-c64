"""`split_music` on a player written for the tests (static-splitters group 7)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64.analyze.split import replay as replay_mod
from rc64.analyze.split.common import row
from rc64.analyze.split.music import ROLES, check_template
from rc64.analyze.split.replay import replay
from rc64.analyze.util import hx
from rc64.trace import sandbox as sandbox_mod

pytestmark = needs_kickass
TABLE = Path(__file__).parent.parent / "data" / "kb" / "tables" / "player_layouts.json"


def ok(name: str) -> Ran:
    r = run(name)
    assert r.gate == "PASS", f"{name}: the rebuilt program is not byte-identical"
    assert r.res.converged, f"{name}: did not converge ({r.res.still_changing})"
    return r


def test_template_checks() -> None:
    t = json.loads(TABLE.read_text())["players"]["Music_Test"]
    assert check_template("Music_Test", t, sig_len=17) == []
    assert "song_table" in ROLES
    bad = json.loads(json.dumps(t))
    bad["structures"][0]["role"] = "lyrics"
    bad["structures"][1]["anchor"] = {"at": 40, "operand": True}
    bad["structures"][3]["anchor"] = {"find": "BD ?? ??", "operand": 0}
    bad["structures"][2]["anchor"] = {"targets": {"lo": "nope", "hi": "songs_hi"}}
    got = check_template("Music_Test", bad, sig_len=17)
    assert any("unknown role 'lyrics'" in g for g in got)
    assert any("outside the signature" in g for g in got)
    assert any("3 fixed bytes" in g for g in got)
    assert any("unknown structure 'nope'" in g for g in got)


def test_every_structure_is_a_piece_with_its_rows() -> None:
    r = ok("music_known")
    assert r.unknowns("anchor") == [] and r.unknowns("stray_read") == []
    pieces = {p.data["start"]: p for p in r.of("piece.music")}
    want = {
        "songs_lo": ("song_table", 1),
        "songs_hi": ("song_table", 1),
        "patt_lo": ("pattern_table", 2),
        "patt_hi": ("pattern_table", 2),
        "freq_lo": ("freq_table", 8),
        "freq_hi": ("freq_table", 8),
        "ins_ad": ("instrument", 2),
        "ins_sr": ("instrument", 2),
        "order0": ("order_list", 4),
        "patt0": ("pattern", 7),
        "patt1": ("pattern", 9),
    }
    assert len(pieces) == len(want)
    for label, (role, size) in want.items():
        a = r.sym(label)
        p = pieces[hx(a)]
        assert (p.data["end"], p.data["role"], p.data["basis"]) == (hx(a + size), role, "template")
        assert (p.data["kind"], p.authority, p.data["player"]) == ("music", "derived", "Music_Test")
        o = r.obj(a)
        assert (o.data["start"], o.data["end"], o.data["kind"]) == (hx(a), hx(a + size), "music")
        lay = r.get(f"layout:{o.id}")
        assert lay is not None and lay.data["source"] == f"split.music:{hx(a)}"
    sp = r.get(f"split.music:{hx(r.sym('patt1'))}")
    assert sp is not None
    assert sp.data["rows"] == [row(2, 4, "hex", comment="note, instrument"), row(1)]
    lo = r.get(f"split.music:{hx(r.sym('patt_lo'))}")
    assert lo is not None and lo.data["rows"] == [row(1, 2, "address", part="lo")]


def test_a_read_outside_the_template_demotes_the_match() -> None:
    r = ok("music_stray")
    (q,) = r.unknowns("stray_read")
    vol = r.sym("volume")
    assert hx(vol + 2) in q.data["why"]  # the first frame reads volume[2]
    pieces = r.of("piece.music")
    assert len(pieces) == 11 and {p.authority for p in pieces} == {"inferred"}
    assert {s.authority for s in r.of("split.music")} == {"inferred"}
    # a guess is weighed like any other inferred claim, and says so on the object
    assert r.obj(r.sym("freq_lo")).authority == "inferred"


def test_a_player_with_no_template_is_one_open_question() -> None:
    r = ok("sig_player")
    (q,) = r.unknowns("no_template")
    assert "Test_Player" in q.data["why"]
    assert r.of("piece.music") == [] and r.of("split.music") == []


def test_the_replay_runs_once_per_image(monkeypatch: pytest.MonkeyPatch) -> None:
    r = ok("music_known")
    view = r.res.view
    init, play = r.sym("player"), r.sym("player") + 3
    calls = [(init, 1), (play, 50)]
    first = replay(view, calls, {"A": 0})
    assert first.ok and first.calls == 51
    assert r.sym("order0") in first.reads and r.sym("pos") in first.writes
    made = []
    real = sandbox_mod.Sandbox

    def counting(*a: Any, **k: Any) -> Any:
        made.append(1)
        return real(*a, **k)

    monkeypatch.setattr(replay_mod, "Sandbox", counting)
    assert replay(view, calls, {"A": 0}) is first and made == []
    other = replay(view, [(init, 1), (play, 3)], {"A": 0})
    assert other.calls == 4 and made == [1]

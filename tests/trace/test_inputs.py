"""Input scripts: round trip, seeded random scripts, refusals, the player."""

from __future__ import annotations

from pathlib import Path

import pytest

from rc64.trace import inputs


def test_a_script_round_trips(tmp_path: Path) -> None:
    obj = {
        "format": 1,
        "events": [
            {"frame": 0, "phase": "title"},
            {"frame": 50, "joy2": ["up", "fire"]},
            {"frame": 52, "joy2": []},
            {"frame": 200, "phase": "play", "keys": ["space", "f1"], "joy1": ["left"]},
        ],
    }
    sc = inputs.from_json(obj)
    p = tmp_path / "s.json"
    inputs.save(sc, p)
    back = inputs.load(p)
    assert back.events == sc.events
    assert back.to_json()["events"] == obj["events"]
    assert sc.phases() == [(0, "title"), (200, "play")]
    assert inputs.from_json({"events": []}).phases() == [(0, "run")]


def test_the_same_seed_gives_the_same_script() -> None:
    a, b = inputs.random_script(7, 500), inputs.random_script(7, 500)
    assert a.to_json() == b.to_json() and a.source == "random:7"
    assert a.to_json() != inputs.random_script(8, 500).to_json()
    assert all(e.frame < 500 for e in a.events)
    assert any("fire" in (e.joy2 or ()) for e in a.events)


def test_frames_going_backwards_are_refused() -> None:
    with pytest.raises(inputs.ScriptError, match="frame 10 comes after frame 20"):
        inputs.from_json({"events": [{"frame": 20}, {"frame": 10}]})
    with pytest.raises(inputs.ScriptError, match="unknown direction sideways"):
        inputs.from_json({"events": [{"frame": 0, "joy2": ["sideways"]}]})
    with pytest.raises(inputs.ScriptError, match="unknown key"):
        inputs.from_json({"events": [{"frame": 0, "keys": ["hyper"]}]})


def test_the_player_holds_state_between_events() -> None:
    sc = inputs.from_json(
        {"events": [{"frame": 2, "joy2": ["fire"], "phase": "play"}, {"frame": 5, "joy2": []}]}
    )
    pl = inputs.Player(sc)
    assert pl.at(0) is None and pl.joy2 == 0
    assert pl.at(2) == "play" and pl.joy2 == inputs.DIRECTIONS["fire"]
    assert pl.at(4) is None and pl.joy2 == inputs.DIRECTIONS["fire"]
    pl.at(5)
    assert pl.joy2 == 0
    assert inputs.KEYS["space"] == (7, 4) and inputs.KEYS["return"] == (0, 1)


def test_the_keys_script_presses_each_key_in_turn() -> None:
    sc = inputs.keys_script(500)
    assert inputs.from_json(sc.to_json()).events == sc.events  # (a valid script)
    downs = [(e.frame, e.keys_down or e.joy2) for e in sc.events if e.keys_down or e.joy2]
    assert downs[:5] == [(40, ("space",)), (80, ("return",)), (120, ("f1",)), (160, ("y",)),
                         (200, ("fire",))]  # fmt: skip
    assert downs[-1][0] == 480 and len(downs) == 12
    pl = inputs.Player(sc)
    pl.at(40)
    assert pl.keys == {inputs.KEYS["space"]}
    pl.at(44)
    assert pl.keys == {inputs.KEYS["space"]}
    pl.at(45)
    assert pl.keys == frozenset()
    pl.at(200)
    assert pl.joy2 == inputs.DIRECTIONS["fire"]
    pl.at(205)
    assert pl.joy2 == 0

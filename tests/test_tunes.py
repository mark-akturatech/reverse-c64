"""Music written as notes (`rc64.values.tunes`): the scale by pitch, the events by their looks."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from rc64.values import tunes

SCALE = {"at": "$1000", "high": None, "entries": 13, "what": "the notes", "prefix": "NOTE",
         "first": 0, "step": 1}  # fmt: skip
FREQS = [round(452 * 2 ** (i / 12)) for i in range(13)]  # A0 and up, as an NTSC program has it
NAMES = {"PLAY_PULSE_48": 41, "PLAY_REST_24": 61, "END_TUNE": 255, "REPEAT_TUNE": 73}
TUNE = [41, 3, 61, 0, 41, 4, 73, 0x00, 0x10, 255]
EVENTS: list[dict[str, Any]] = [
    {"first": "PLAY_REST_*", "low": None, "high": None, "then": ["number"]},
    {"first": "PLAY_*", "low": None, "high": None, "then": ["note"]},
    {"first": "REPEAT_TUNE", "low": None, "high": None, "then": ["address"]},
    {"first": "END_TUNE", "low": None, "high": None, "then": []},
]
MEM = {
    **{0x1000 + 2 * i + k: b for i, f in enumerate(FREQS) for k, b in enumerate((f & 255, f >> 8))},
    **{0x2000 + i: v for i, v in enumerate(TUNE)},
}


def _tune(**more: Any) -> dict[str, Any]:
    return {"from": "$2000", "to": "$2009", "scale": "$1000", "events": EVENTS, **more}


def _lines(breaks: set[int], **more: Any) -> list[tuple[int, int, str, str]]:
    notes = tunes.notes(MEM.__getitem__, SCALE)
    places = {0x1000: "data__note_list"}
    return tunes.Reader(MEM.__getitem__, _tune(**more), NAMES, notes, places).lines(breaks)


def test_notes_are_named_by_their_pitch() -> None:
    got = tunes.notes(MEM.__getitem__, SCALE)
    assert list(got)[:4] == ["NOTE_A0", "NOTE_AS0", "NOTE_B0", "NOTE_C1"] and got["NOTE_A1"] == 12
    twice = tunes.notes(MEM.__getitem__, {**SCALE, "first": 1, "step": 2})
    assert twice["NOTE_AS0"] == 3
    assert tunes.pitches([100, 5000, 130, 9000, 77, 20000]) == [] or None in tunes.pitches(
        [100, 5000, 130, 9000, 77, 20000])  # fmt: skip


def test_a_scale_has_an_octave_to_a_line() -> None:
    (rows,) = tunes.scale_lines(MEM.__getitem__, SCALE, set())
    assert [(r[0], r[1], r[3]) for r in rows] == [
        (0x1000, 0x1018, "A0 to G#1"), (0x1018, 0x101A, "A1")]  # fmt: skip
    assert rows[0][2].startswith(".word 452, 479, 507")
    low, high = tunes.scale_lines(lambda a: 2, {**SCALE, "high": "$1100", "entries": 6}, set())
    assert low[0][2].startswith(".byte <514") and high[0][:2] == (0x1100, 0x1106)


def test_every_event_is_written_as_it_reads() -> None:
    assert _lines(set()) == [
        (0x2000, 0x2006, ".byte PLAY_PULSE_48, NOTE_C1, PLAY_REST_24, 0, "
         "PLAY_PULSE_48, NOTE_CS1", ""),
        (0x2006, 0x200A, ".byte REPEAT_TUNE, <data__note_list, >data__note_list, END_TUNE", ""),
    ]  # fmt: skip
    assert [r[:2] for r in _lines({0x2004})] == [(0x2000, 0x2004), (0x2004, 0x200A)]


def test_what_does_not_fit_is_said() -> None:
    with pytest.raises(tunes.TuneError, match="none of the events"):
        _lines(set(), events=EVENTS[:2])
    with pytest.raises(tunes.TuneError, match="has a name"):
        _lines({0x2001})
    with pytest.raises(tunes.TuneError, match="runs past"):
        _lines(set(), to="$2007")
    low = [{"first": "number", "low": 0, "high": 40, "then": []}]
    with pytest.raises(tunes.TuneError, match="holds 41"):
        _lines(set(), events=low)


def _check(**more: Any) -> set[str]:
    image = SimpleNamespace(read=MEM.__getitem__, loaded=MEM.__contains__)
    facts = SimpleNamespace(image=image, of=lambda _k: [], memo={}, semantics={})
    d = SimpleNamespace(facts=facts, data=MEM, places={"data__note_list": 0x1000})
    a = {"scales": [SCALE], "tunes": [_tune()], "labels": [], **more}
    return {f.code for f in tunes.check(a, d, NAMES, {"NOTE_TAKEN"}, {})}


def test_what_an_answer_is_refused_for(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tunes, "formulas", lambda f, at: False)
    assert _check() == set()
    assert _check(tunes=[_tune(scale=None)]) == {"no_number"}
    assert _check(tunes=[_tune(events=[{**EVENTS[0], "first": "STOP_*"}])]) == {"name"}
    assert _check(tunes=[_tune(), _tune()]) == {"twice"}
    assert _check(tunes=[_tune(events=EVENTS[:1])]) == {"wrong_value"}
    assert _check(scales=[{**SCALE, "at": "$2000", "entries": 6, "step": 9}], tunes=[]) == {"value"}


def test_an_answer_from_before_is_opened_again_for_its_music() -> None:
    d = SimpleNamespace(tunes={0x2000: (0x200A, "snd__tune")})
    old = {"kept": [{"at": ["$2000", "$3000"], "why": "music"}], "groups": [],
           "tables": [{"at": "$2002"}, {"at": "$4000"}]}  # fmt: skip
    assert tunes.missing(old, d) == [0x2000] and tunes.missing({**old, "tunes": []}, d) == []
    got = tunes.reopened(old, d, [0x2000])
    assert got["kept"][0]["at"] == ["$3000"] and got["tables"] == [{"at": "$4000"}]

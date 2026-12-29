"""Input scripts: what the joysticks and the keyboard do during a recorded run, and the phases
the run is cut into.

A script is JSON, a list of events by frame:

    {"format": 1, "source": "file:title.json", "events": [
      {"frame": 0, "phase": "title"},
      {"frame": 50, "joy2": ["fire"]},
      {"frame": 52, "joy2": []},
      {"frame": 200, "phase": "play", "keys": ["space"]},
      {"frame": 210, "keys_down": ["lshift", "a"]},
      {"frame": 213, "keys_up": ["a"]}]}

An event sets what it names and leaves the rest as it was: `joy1` and `joy2` are the
directions held (`up`, `down`, `left`, `right`, `fire`; `[]` lets go), `keys` the keys held
(names from `KEYS`), `keys_down` keys pressed and held on top of those, `keys_up` keys
released (`keys` first, then `keys_down`, then `keys_up` in one event), `phase` the phase the
run is in from that frame on. A run starts in the
phase `run` unless the script names one at frame 0. Frames never go backwards.

`random_script(seed, frames)` makes one with random fire and directions on port 2, so that a
random run can be repeated and is saved with the run like any other script. `idle_script()`
(no input), `fire_script()` (fire held on port 2 from frame 0), `keys_script(frames)` (the
keys title screens often wait for, pressed in turn) and `tested_keys_script(keys)` (the keys
the program's own code tests, each once) are the profile runs' others (`rc64.trace.profile`).
"""

from __future__ import annotations

import json
import random
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

FORMAT = 1
DEFAULT_PHASE = "run"
DIRECTIONS = {"up": 0x01, "down": 0x02, "left": 0x04, "right": 0x08, "fire": 0x10}  # active low
# the keyboard matrix (KB topic `keyboard-matrix`): key -> (column driven through $DC00, row
# read at $DC01)
_MATRIX = (
    ("del", "return", "crsr_right", "f7", "f1", "f3", "f5", "crsr_down"),
    ("3", "w", "a", "4", "z", "s", "e", "lshift"),
    ("5", "r", "d", "6", "c", "f", "t", "x"),
    ("7", "y", "g", "8", "b", "h", "u", "v"),
    ("9", "i", "j", "0", "m", "k", "o", "n"),
    ("+", "p", "l", "-", ".", ":", "@", ","),
    ("pound", "*", ";", "home", "rshift", "=", "up_arrow", "/"),
    ("1", "left_arrow", "ctrl", "2", "space", "cbm", "q", "stop"),
)
KEYS = {k: (c, r) for c, row in enumerate(_MATRIX) for r, k in enumerate(row)}
_PHASE = re.compile(r"^[A-Za-z0-9_.-]+$")


class ScriptError(ValueError):
    pass


@dataclass(frozen=True)
class Event:
    frame: int
    joy1: tuple[str, ...] | None = None
    joy2: tuple[str, ...] | None = None
    keys: tuple[str, ...] | None = None
    phase: str | None = None
    keys_down: tuple[str, ...] | None = None
    keys_up: tuple[str, ...] | None = None

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"frame": self.frame}
        for k in ("joy1", "joy2", "keys", "keys_down", "keys_up"):
            v = getattr(self, k)
            if v is not None:
                out[k] = list(v)
        if self.phase is not None:
            out["phase"] = self.phase
        return out


@dataclass
class Script:
    events: list[Event]
    source: str = "file"

    def to_json(self) -> dict[str, Any]:
        return {
            "format": FORMAT,
            "source": self.source,
            "events": [e.to_json() for e in self.events],
        }

    def phases(self) -> list[tuple[int, str]]:
        """(first frame, name) of each phase switch, the starting phase first."""
        out = [] if any(e.frame == 0 and e.phase for e in self.events) else [(0, DEFAULT_PHASE)]
        return out + [(e.frame, e.phase) for e in self.events if e.phase is not None]


def _names(value: Any, allowed: dict[str, Any], what: str, at: int) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ScriptError(f"event {at}: {what} is a list of names")
    bad = [v for v in value if v not in allowed]
    if bad:
        raise ScriptError(f"event {at}: unknown {what} {', '.join(bad)}")
    return tuple(value)


def from_json(obj: Any) -> Script:
    """The script in `obj`; anything malformed, or frames that go backwards, is refused."""
    if not isinstance(obj, dict) or not isinstance(obj.get("events"), list):
        raise ScriptError("a script is an object with an `events` list")
    if obj.get("format", FORMAT) != FORMAT:
        raise ScriptError(f"script format {obj.get('format')!r}; this rc64 reads {FORMAT}")
    events: list[Event] = []
    last = 0
    for i, e in enumerate(obj["events"]):
        if not isinstance(e, dict):
            raise ScriptError(f"event {i}: not an object")
        extra = set(e) - {"frame", "joy1", "joy2", "keys", "keys_down", "keys_up", "phase"}
        if extra:
            raise ScriptError(f"event {i}: unknown field {', '.join(sorted(extra))}")
        frame = e.get("frame")
        if not isinstance(frame, int) or isinstance(frame, bool) or frame < 0:
            raise ScriptError(f"event {i}: `frame` is a whole number from 0")
        if frame < last:
            raise ScriptError(f"event {i}: frame {frame} comes after frame {last}")
        last = frame
        phase = e.get("phase")
        if phase is not None and (not isinstance(phase, str) or not _PHASE.match(phase)):
            raise ScriptError(f"event {i}: a phase is a name of letters, digits, `_.-`")
        events.append(
            Event(
                frame,
                _names(e["joy1"], DIRECTIONS, "direction", i) if "joy1" in e else None,
                _names(e["joy2"], DIRECTIONS, "direction", i) if "joy2" in e else None,
                _names(e["keys"], KEYS, "key", i) if "keys" in e else None,
                phase,
                _names(e["keys_down"], KEYS, "key", i) if "keys_down" in e else None,
                _names(e["keys_up"], KEYS, "key", i) if "keys_up" in e else None,
            )
        )
    return Script(events, str(obj.get("source", "file")))


def load(path: Path) -> Script:
    try:
        obj = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise ScriptError(f"{path}: {exc}") from exc
    try:
        sc = from_json(obj)
    except ScriptError as exc:
        raise ScriptError(f"{path.name}: {exc}") from exc
    if sc.source == "file":
        sc.source = f"file:{path.name}"
    return sc


def save(sc: Script, path: Path) -> None:
    path.write_text(json.dumps(sc.to_json(), indent=1) + "\n")


STICK = ((), ("up",), ("down",), ("left",), ("right",))
DIAGONALS = (("up", "left"), ("up", "right"), ("down", "left"), ("down", "right"))


def random_script(seed: int, frames: int) -> Script:
    """Random directions and fire on joystick port 2, held 4 to 40 frames at a time: the same
    seed and frames always give the same script."""
    rng = random.Random(seed)
    events: list[Event] = []
    f = 0
    while f < frames:
        stick = rng.choice(STICK + STICK + DIAGONALS)  # (straight moves twice as likely)
        fire = ("fire",) if rng.random() < 0.4 else ()
        events.append(Event(f, joy2=stick + fire))
        f += rng.randint(4, 40)
    return Script(events, f"random:{seed}")


def idle_script() -> Script:
    """No input at all: the program as it runs untouched."""
    return Script([], "idle")


def fire_script() -> Script:
    """Fire held on joystick port 2 from frame 0 to the end."""
    return Script([Event(0, joy2=("fire",))], "fire")


KEYS_PRESSED = ("space", "return", "f1", "y", "fire")  # in turn ("fire": port 2)
KEYS_EVERY = 40  # frames between presses (the first at this frame)
KEYS_HELD = 5  # frames a press is held: more than one KERNAL scan, less than its repeat delay


def keys_script(frames: int) -> Script:
    """SPACE, RETURN, F1, Y and fire on port 2 pressed in turn, one every `KEYS_EVERY` frames
    from frame `KEYS_EVERY`, each held `KEYS_HELD` frames: what title screens wait for."""
    events: list[Event] = []
    for n, f in enumerate(range(KEYS_EVERY, frames, KEYS_EVERY)):
        k = KEYS_PRESSED[n % len(KEYS_PRESSED)]
        if k == "fire":
            events += [Event(f, joy2=("fire",)), Event(f + KEYS_HELD, joy2=())]
        else:
            events += [Event(f, keys_down=(k,)), Event(f + KEYS_HELD, keys_up=(k,))]
    return Script(events, "keys")


def tested_keys_script(keys: list[str], start: int = KEYS_EVERY) -> Script:
    """The keys a program's own input code tests (`rc64.trace.keyscan`), each pressed once in
    turn, one every `KEYS_EVERY` frames from `start`, held `KEYS_HELD` frames, then nothing: a
    title skipped this way can fall into its attract mode or demo."""
    events: list[Event] = []
    for n, k in enumerate(keys):
        f = start + n * KEYS_EVERY
        events += [Event(f, keys_down=(k,)), Event(f + KEYS_HELD, keys_up=(k,))]
    return Script(events, "keys:" + ",".join(keys))


class Player:
    """The script's state frame by frame: call `at(frame)` with frames in order."""

    def __init__(self, sc: Script | None) -> None:
        self.events = list(sc.events) if sc else []
        self.next = 0
        self.joy1 = self.joy2 = 0  # bits held (active high here)
        self.keys: frozenset[tuple[int, int]] = frozenset()
        self.phase: str | None = None

    def at(self, frame: int) -> str | None:
        """Apply the events up to `frame`; the phase switched to at it, if any."""
        switched = None
        while self.next < len(self.events) and self.events[self.next].frame <= frame:
            e = self.events[self.next]
            self.next += 1
            if e.joy1 is not None:
                self.joy1 = _bits(e.joy1)
            if e.joy2 is not None:
                self.joy2 = _bits(e.joy2)
            if e.keys is not None:
                self.keys = frozenset(KEYS[k] for k in e.keys)
            if e.keys_down is not None:
                self.keys |= {KEYS[k] for k in e.keys_down}
            if e.keys_up is not None:
                self.keys -= {KEYS[k] for k in e.keys_up}
            if e.phase is not None:
                self.phase = switched = e.phase
        return switched


def _bits(names: tuple[str, ...]) -> int:
    out = 0
    for n in names:
        out |= DIRECTIONS[n]
    return out

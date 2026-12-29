"""What the program does when nobody touches it: the saved machine run
on with no input, seen on VICE, so that a start which has a key of an earlier stage still in it,
and so a game already being played, does not pass for the program's own beginning.

The facts (texts, what the code tests, whether the picture moves) come from rc64's machine and are
the same every time; the pictures are VICE's where it can run here.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rc64.render import png
from rc64.start import screen, vice
from rc64.start.path import QUIET, open_machine
from rc64.start.trail import shot

FRAMES = (100, 400, 900, 1500)  # 30 seconds: a title often gives way to a demo in that time
WHAT = {
    "title": "sits at a title or menu screen",
    "demo": "plays a demo of itself",
    "waiting": "waits for the player to start",
    "in_play": "is already being played",
    "other": "does something else",
}


def run(snapshot: bytes, out: Path) -> dict[str, Any]:
    """The facts, with the pictures written to `out` (`idle-1.png`, ...)."""
    m = open_machine(snapshot, "vsf", None, None)
    rows: list[dict[str, Any]] = []
    own = []
    stop = None
    for i, f in enumerate(FRAMES, 1):
        reason, pc, detail = m.go(f)
        if reason != "frames":
            stop = f"{reason} at ${pc:04X} {detail}".strip()
            break
        own.append(shot(m))
        rows.append({"id": f"i{i}", "frame": f, "picture": f"idle-{i}.png",
                     "text": screen.text(m), "mode": screen.modes(m)})  # fmt: skip
    polled = screen.polls(m, QUIET)
    moves = any(a.pixels != b.pixels for a, b in zip(own, own[1:], strict=False))
    got, why = vice.pictures(snapshot, [r["frame"] for r in rows])
    out.mkdir(parents=True, exist_ok=True)
    for r, s in zip(rows, own, strict=True):
        (out / r["picture"]).write_bytes(got.pop(0) if got else png.encode(s.pixels))
    return {
        "frames": rows[-1]["frame"] if rows else 0, "screens": rows, "moves": moves,
        "tests": screen.wanted(m, polled), "polls": [p["what"] for p in polled], "stop": stop,
        "pictures_by": "rc64's machine: " + why if why else "VICE",
    }  # fmt: skip


def lines(facts: dict[str, Any]) -> list[str]:
    """The facts in plain words."""
    secs = facts["frames"] // 50
    how = "keeps moving" if facts["moves"] else "stands still"
    out = [f"With no key pressed and no joystick moved for {facts['frames']} frames ({secs} "
           f"seconds), the picture {how}."]  # fmt: skip
    if facts["tests"]:
        out.append("All that time its code looks for: " + ", ".join(facts["tests"]) + ".")
    elif facts["polls"]:
        out.append("All that time its code looks at " + "; ".join(facts["polls"]) + ".")
    else:
        out.append("Its code looks at no key and no joystick at the end of that time.")
    if facts["stop"]:
        out.append(f"The run stopped: {facts['stop']}.")
    return out

"""The proof of a start: the saved machine, started at the chosen entry
with the earlier stages' memory cleared, reaches the screens the full path reached."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

from rc64.analyze.util import hx
from rc64.load import vsf
from rc64.start.path import Route, open_machine
from rc64.start.scout import Scout
from rc64.start.trail import AROUND, SHOT, Shot, Start, _player, shot

SAME = 0.97  # of the picture's pixels
SAME_TEXT = 0.9  # of the cells that hold something on either screen
MOST = 0.8  # of the picture, where only the text is the same
# Frames around a rest's own time where every frame is compared: the saved machine starts at the
# top of a frame and the path did not, and what moves must be met at the same moment.
CLOSE = 4


def snapshot(m: Scout, left: list[tuple[int, int]], cleared: bool, origin: dict[str, Any]) -> bytes:
    """The machine as a snapshot; `origin` goes into rc64's module, with the memory left over
    (`load_vsf` does not load it). `cleared`: that memory is zero."""
    ram = bytearray(m.ram)
    if cleared:
        for a, b in left:
            ram[a:b] = bytes(b - a)
    io = m.io
    snap = vsf.build(
        bytes(ram), m.cpu(), port=(m.ram[1], m.ram[0]), vic=bytes(io[0:0x40]), cia1=m.cia(1),
        cia2=m.cia(2), colour=bytes(m.colour), sid=bytes(io[0x400:0x420]), vic_irq=m.vic_irq,
    )  # fmt: skip
    body = {**origin, "left": [[hx(a), hx(b)] for a, b in left]}
    return snap + vsf.module(vsf.ORIGIN, 1, 0, json.dumps(body, sort_keys=True).encode())


def display(s: Shot) -> Shot:
    """A screen without its border: a program that never sets the border's colour shows the one
    the machine had before it."""
    return replace(s, pixels=[row[36:348] for row in s.pixels[40:230]])


def alike(a: Shot, b: Shot) -> tuple[float, float]:
    """(share of equal pixels, share of equal text cells) of two screens."""
    total = same = 0
    for x, y in zip(a.pixels, b.pixels, strict=True):
        total += len(x)
        same += len(x) if x == y else sum(p == q for p, q in zip(x, y, strict=True))
    cells = [(p, q) for x, y in zip(a.rows, b.rows, strict=False)
             for p, q in zip(x, y, strict=False) if p != " " or q != " "]  # fmt: skip
    text = sum(p == q for p, q in cells) / len(cells) if len(cells) >= 8 else 0.0
    return same / total, text


def blank(s: Shot) -> bool:
    """A screen of one colour in its display: it shows nothing to compare."""
    return len({p for row in s.pixels[40:230] for p in row[36:348]}) < 2


def run(
    route: Route, s: Start, left: list[tuple[int, int]], cleared: bool = True,
    machine: Scout | None = None, within: tuple[int, int] = (0, 0x10000),
) -> dict[str, Any]:  # fmt: skip
    """Start the saved machine and compare its screens with the path's, rest by rest. `machine`:
    another one that stands at the same instruction, compared by its code in `within`."""
    if machine is None:
        m = open_machine(snapshot(s.at, left, cleared, {}), "vsf", None, route.box)
        m.drive.restore(s.at.drive.state())
    else:
        m = machine
    base = m.frame
    m.player = _player([replace(e, frame=e.frame + base) for e in s.events], base)
    out: dict[str, Any] = {"entry": hx(s.at.pc), "cleared": cleared, "rests": [], "ok": False}
    stop = None
    for r in s.rests:
        due = int(r["frame"]) - s.frame + base
        want = s.shots[r["id"]]
        empty = all(blank(w) for w in want)
        if machine is not None:
            want = [display(w) for w in want]
        best, near = 0.0, 0.0
        begun = max(m.frame, due - CLOSE)
        if m.frame < begun:
            stop = _go(m, begun)
        while stop is None:
            now = shot(m) if machine is None else display(shot(m))
            pixels, text = max((alike(now, w) for w in want), key=max)
            best, near = max(best, pixels), max(near, text)
            if best >= SAME or m.frame >= due + AROUND:
                break
            stop = _go(m, m.frame + (1 if m.frame < due + CLOSE else SHOT))
        out["rests"].append({"rest": r["id"], "frame": m.frame, "picture": round(best, 4),
                             "text": round(near, 4), "blank": empty,
                             "same": not empty and _same(best, near)})  # fmt: skip
        if stop is not None:
            break
    if stop is not None:
        out["stop"] = stop
    ran = {a for a, f in enumerate(m.first) if f} | set(m.old)
    path = {a for f, _l, _s, a, _sd in s.end.intervals()
            if f > s.step and within[0] <= a < within[1]}  # fmt: skip
    out["code_shared"] = round(len(ran & path) / len(path), 4) if path else 0.0
    shown = [r for r in out["rests"] if not r["blank"]]
    out["ok"] = stop is None and bool(shown) and shown[0]["same"] and out["code_shared"] >= 0.5
    if not out["ok"]:
        out["why"] = _why(out, stop, shown)
    return out


def _same(pixels: float, text: float) -> bool:
    """The picture is the same, or its text is and most of the picture (a scroller, sprites on the
    move). The same text alone proves little: its character set may be another."""
    return pixels >= SAME or (text >= SAME_TEXT and pixels >= MOST)


def _go(m: Scout, frame: int) -> dict[str, Any] | None:
    reason, pc, detail = m.go(frame)
    return None if reason == "frames" else {"reason": reason, "pc": hx(pc), "detail": detail}


def _why(out: dict[str, Any], stop: dict[str, Any] | None, shown: list[dict[str, Any]]) -> str:
    if stop is not None:
        at = f"{stop['reason']} at {stop['pc']} {stop['detail']}"
        return f"the saved machine stopped: {at}".strip()
    if not out["rests"]:
        return "the path holds no screen after this point to compare with"
    if not shown:
        return "every later screen of the path is blank, so nothing can be compared"
    if not shown[0]["same"]:
        r = shown[0]
        return (f"the saved machine does not show screen {r['rest']}: at best {r['picture']:.0%} "
                f"of the picture and {r['text']:.0%} of the text are the same")  # fmt: skip
    return f"only {out['code_shared']:.0%} of the code the path ran after this point runs again"


def prove(route: Route, s: Start, left: list[tuple[int, int]]) -> tuple[dict[str, Any], bool]:
    """(the proof, whether the leftover memory may be left out): first with that memory cleared,
    then, when that fails, with it kept."""
    got = run(route, s, left)
    if got["ok"] or not left:
        return got, bool(left) and got["ok"]
    kept = run(route, s, left, cleared=False)
    if kept["ok"]:
        kept["note"] = ("with the earlier stages' memory cleared the proof fails "
                        f"({got['why']}), so that memory stays loaded")  # fmt: skip
        return kept, False
    return got, False

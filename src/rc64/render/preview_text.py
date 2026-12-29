"""A preview's parameters in words, for the gallery and the data pass's packet: which frames or
glyphs are drawn at which size, in which mode, and what each of these rests on."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

BASIS = {
    "layout": "from the VIC layouts",
    "shown": "seen in a profile run",
    "neighbours": "as the frames seen beside them",
    "marker": "by the sprite editor's marker in its last byte",
    "same_code": "as the frames the same code showed",
    "register": "the register holds one value",
    "settled": "from the data pass",
}


def _span(a: int, n: int) -> str:
    return str(a) if n == 1 else f"{a}-{a + n - 1}"


def runs(p: Mapping[str, Any]) -> list[str]:
    """One line per stretch of one size, mode and basis, its inks listed together."""
    sprites = p.get("generator") == "sprites"
    out: list[list[Any]] = []
    at = 0
    for r in p.get("runs") or []:
        key = (r["stride"], r.get("stride_basis"), r["mode"], r.get("basis"), r.get("likely"))
        ink = (r.get("colours") or {}).get("sprite" if sprites else "foreground") or {}
        if out and out[-1][0] == key:
            out[-1][2] += int(r["count"])
        else:
            out.append([key, at, int(r["count"]), [], r.get("why")])
        if "value" in ink and ink["value"] not in out[-1][3]:
            out[-1][3].append(ink["value"])
        at += int(r["count"])
    lines = []
    for (stride, sb, mode, basis, guess), a, n, inks, why in out:
        what = f"{'frames' if sprites else 'glyphs'} {_span(a, n)}: "
        if sprites:
            what += f"{stride} bytes each" + (" (a guess)" if sb == "guess" else "") + ", "
        if mode == "unknown":
            what += f"mode unknown, both shown, {guess or 'hires'} likelier" + (
                f" ({why})" if why else ""
            )
        else:
            what += f"{mode} ({BASIS.get(str(basis), basis)})"
        lines.append(what + ", colour " + " ".join(str(i) for i in inks))
    return lines


def source(ref: Any) -> str:
    """A companion: an object id, a ROM set, or the segments a charset is put together from."""
    if not isinstance(ref, Mapping):
        return str(ref)
    parts = []
    for code, n, src, *at in ref.get("segments") or []:
        where = {"rom": "the character ROM", "computed": "the program's own drawing"}.get(src, "")
        parts.append(f"codes {_span(int(code), int(n))} from {where or at[0]}")
    return "the set shown with it: " + ", ".join(parts)

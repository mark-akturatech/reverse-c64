"""Draw C64 graphics bytes as a PNG, with the generators `rc64 build` uses for its previews.

From a file of raw bytes, or from a workspace's input by address:

    uv run python tools/gfx2png.py sprites FILE -o out.png [--offset N] [--size N]
        [--stride 64] [--mode hires|multicolour] [--colour NAME=N ...]
    uv run python tools/gfx2png.py charset FILE -o out.png [--mode multicolour]
    uv run python tools/gfx2png.py bitmap FILE -o out.png [--screen FILE] [--colours FILE]
    uv run python tools/gfx2png.py screen FILE -o out.png --charset FILE [--colours FILE]
    uv run python tools/gfx2png.py --workspace output/mygame --object 'd:$2000' -o out.png

With `--workspace` and `--object` the parameters come from the object's `preview` record and
the picture is the one `rc64 build` writes to `docs/assets/`. Colour names are those of the preview
records: background, sprite, multicolour0, multicolour1, multicolour2, foreground.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from rc64.render import png, previews
from rc64.render.assets import SCALE


def _colours(pairs: list[str]) -> dict[str, dict[str, Any]]:
    out = {}
    for p in pairs:
        name, _, value = p.partition("=")
        out[name] = {"value": int(value, 0), "assumed": False}
    return out


def _from_workspace(root: Path, oid: str) -> bytes | None:
    from rc64.facts import Facts  # noqa: PLC0415
    from rc64.render import assets, source  # noqa: PLC0415
    from rc64.store.workspace import Workspace  # noqa: PLC0415

    facts = Facts.load(Workspace(root))
    out = source.Renderer(facts).plan_only()
    a = assets.Assets(facts, out.items, out.names)
    it = a.by_id.get(oid)
    return a.picture(it) if it is not None else None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("generator", nargs="?", choices=["sprites", "charset", "bitmap", "screen"])
    ap.add_argument("file", nargs="?", type=Path, help="raw bytes (no load address)")
    ap.add_argument("-o", "--output", type=Path, required=True)
    ap.add_argument("--offset", type=lambda v: int(v, 0), default=0)
    ap.add_argument("--size", type=lambda v: int(v, 0))
    ap.add_argument(
        "--stride", type=int, default=64, help="bytes per sprite frame, or screen width"
    )
    ap.add_argument("--mode", default="hires", choices=["hires", "multicolour", "ecm"])
    ap.add_argument("--colour", action="append", default=[], metavar="NAME=N")
    ap.add_argument("--charset", type=Path, help="screen: 8 bytes per character code")
    ap.add_argument("--screen", type=Path, help="bitmap: the screen bytes (cell colours)")
    ap.add_argument("--colours", type=Path, help="the colour RAM image")
    ap.add_argument("--workspace", type=Path)
    ap.add_argument("--object", help="a data object id of the workspace, e.g. d:$2000")
    a = ap.parse_args()
    if a.workspace or a.object:
        if not (a.workspace and a.object):
            ap.error("--workspace and --object go together")
        data = _from_workspace(a.workspace, a.object)
        if data is None:
            print(f"gfx2png: {a.object} has no preview record in {a.workspace}", file=sys.stderr)
            return 1
        a.output.write_bytes(data)
        return 0
    if not a.generator or not a.file:
        ap.error("give a generator and a file, or --workspace and --object")
    raw = a.file.read_bytes()[a.offset :]
    raw = raw[: a.size] if a.size else raw
    p: dict[str, Any] = {"mode": a.mode, "colours": _colours(a.colour), "stride": a.stride}

    def side(path: Path | None) -> bytes | None:
        return path.read_bytes() if path else None

    if a.generator == "sprites":
        p["count"] = max(1, (len(raw) + (1 if a.stride == 64 else 0)) // a.stride)
        pix = previews.sprites(raw, p)
    elif a.generator == "charset":
        pix = previews.charset(raw, p)
    elif a.generator == "bitmap":
        pix = previews.bitmap(raw, p, side(a.screen), side(a.colours))
    else:
        p["stride"] = a.stride if a.stride != 64 else 40
        pix = previews.screen(raw, p, side(a.charset), side(a.colours))
    a.output.write_bytes(png.encode(png.scale(pix, SCALE[a.generator])))
    return 0


if __name__ == "__main__":
    sys.exit(main())

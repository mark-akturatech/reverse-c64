"""The `display_use` pass: what the workspace's profile runs showed on the screen, in image
addresses.

The runs of `.rc64/profile/` are joined and their readings summed. One record per

- sprite frame (`display_use:sprites:$XXXX`): where its bytes lie, the line of the shape they
  start on, how many a line, and its readings (mode and colours), most seen first. A shape only
  kept beside shown ones (`beside`) has the readings of the nearest of them, without samples;
- stretch of glyphs of one character set (`display_use:glyphs:$XXXX`): the set's first glyph, the
  shared colours and per glyph its mode and ink as runs. A glyph shown under several colours takes
  those of the set's commonest palette;
- stretch of screen cells (`display_use:screen:$XXXX:n`): the cell its first byte is shown in, mode,
  colours, an ink per cell (`.`: not seen) and the charset it was shown with, as segments of codes
  from the image or the character ROM.

Everything is `inferred`: a simulated run proves nothing. Without a profile of this input there are
no records (`run_profile` names a profile that does not fit).
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.util import hx, image
from rc64.store.records import Record
from rc64.trace import profile_store

SPRITE_COLOURS = ("sprite", "multicolour0", "multicolour1", "background")
CHAR_COLOURS = ("background", "multicolour1", "multicolour2", "background3")
CELL_GAP = 40  # cells not seen inside one stretch of a screen

Reading = tuple[Any, ...]


def colours(names: tuple[str, ...], values: Iterable[int]) -> dict[str, int]:
    return dict(zip(names, (int(v) for v in values), strict=False))


class DisplayUse(Pass):
    name = "display_use"
    stage = "load"
    needs = frozenset({"image"})
    produces = frozenset({"display_use"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        if not ctx.profile_dir:
            return
        try:
            prof = profile_store.load(Path(ctx.profile_dir))
        except profile_store.ProfileError:
            return  # (`run_profile` says so)
        if prof is None or prof["input_sha256"] != hashlib.sha256(ctx.input_bytes).hexdigest():
            return
        self.img = image(view)
        shown = [r["display"] for r in prof["runs"] if r.get("display")]
        yield from self._sprites(shown)
        yield from self._glyphs(shown)
        yield from self._screens(shown)

    def _held(self, a: int, b: int) -> bool:
        return 0 <= a < b <= 0x10000 and all(self.img.loaded(x) for x in range(a, b))

    def _use(self, rid: str, data: dict[str, Any]) -> Record:
        return self.rec("display_use", f"display_use:{rid}", "inferred", data, ["image:main"])

    # sprites ---------------------------------------------------------------------------------

    def _sprites(self, shown: list[dict[str, Any]]) -> Iterable[Record]:
        seen: dict[tuple[int, int], tuple[int, int, Counter[Reading]]] = {}
        for d in shown:
            for base, first, last, wide, looks in d["sprites"]:
                a = base + first // 3 * wide + first % 3
                b = base + (last - 1) // 3 * wide + (last - 1) % 3 + 1
                # (the longest stretch seen from one start: a frame caught half drawn is shorter)
                old = seen.get((a, wide))
                got = old[2] if old else Counter()
                for mode, cols, n in looks:
                    got[(mode, *cols)] += n
                seen[a, wide] = (max(b, old[0] if old else b), first // 3, got)
        for d in shown:
            for base, first, last, wide in d.get("beside", []):
                seen.setdefault((base, wide), (base + (last - 1) // 3 * wide + (last - 1) % 3 + 1,
                                               first // 3, Counter()))  # fmt: skip
        known = [(a, looks) for (a, _w), (_b, _l, looks) in sorted(seen.items()) if looks]
        taken = 0
        for (a, wide), (b, line, looks) in sorted(seen.items()):
            if a < taken or not self._held(a, b):
                continue  # (the tail of a frame already there)
            if line == 0 and self._held(b, b + -(b - a) % wide):
                b += -(b - a) % wide  # (a blank last byte of a line is easily taken for another)
            taken = b
            near = {} if looks else {"beside": True}
            if near:
                like = min(known, key=lambda t: (abs(t[0] - a), t[0]))[1]
                looks = Counter(dict.fromkeys(like, 0))
            yield self._use(
                f"sprites:{hx(a)}",
                {
                    "what": "sprites",
                    "start": hx(a),
                    "end": hx(b),
                    "line": line,
                    "width": wide,
                    "readings": [
                        {"mode": k[0], "colours": colours(SPRITE_COLOURS, k[1:]), "samples": n}
                        for k, n in (_ranked(looks) if not near else _ranked(like)[:1])
                    ],
                    **near,
                },
            )

    # glyphs ----------------------------------------------------------------------------------

    def _glyphs(self, shown: list[dict[str, Any]]) -> Iterable[Record]:
        sets: dict[int, dict[int, Counter[Reading]]] = {}  # set's first glyph -> glyph -> readings
        for d in shown:
            for g, looks in d["glyphs"]:
                for mode, ink, pal, base, n in looks:
                    sets.setdefault(base, {}).setdefault(g, Counter())[(mode, ink, tuple(pal))] += n
        done: set[int] = set()
        # (a glyph shown through two sets belongs to the one that showed more of them)
        for base, glyphs in sorted(sets.items(), key=lambda t: (-len(t[1]), t[0])):
            pals: Counter[tuple[int, ...]] = Counter()
            for looks in glyphs.values():
                pals.update({k[2] for k in looks})
            rank = {p: i for i, (p, _n) in enumerate(_ranked(pals))}
            best: dict[int, Reading] = {}
            for g, looks in glyphs.items():
                if g in done or not self._held(g, g + 8):
                    continue
                best[g] = min(looks, key=lambda k: (rank[k[2]], -looks[k], k))
            done |= set(best)
            yield from self._stretches(base, best)

    def _stretches(self, base: int, best: dict[int, Reading]) -> Iterable[Record]:
        run: list[int] = []
        for g in [*sorted(best), None]:
            if run and (g is None or g != run[-1] + 8 or best[g][2] != best[run[-1]][2]):
                looks: list[list[Any]] = []
                for x in run:
                    mode, ink, _pal = best[x]
                    if looks and looks[-1][1:] == [mode, ink]:
                        looks[-1][0] += 1
                    else:
                        looks.append([1, mode, ink])
                yield self._use(
                    f"glyphs:{hx(run[0])}",
                    {
                        "what": "glyphs",
                        "start": hx(run[0]),
                        "end": hx(run[-1] + 8),
                        "first": (run[0] - base) // 8,
                        "colours": colours(CHAR_COLOURS, best[run[0]][2]),
                        "looks": looks,
                    },
                )
                run = []
            if g is not None:
                run.append(g)

    # screens ---------------------------------------------------------------------------------

    def _screens(self, shown: list[dict[str, Any]]) -> Iterable[Record]:
        cells: dict[Reading, dict[int, tuple[int, str]]] = {}
        for d in shown:
            sets = [tuple(tuple(s) for s in c) for c in d["charsets"]]
            for a, cell, n, cs, mode, pal, inks, k in d["screens"]:
                if not self._held(a, a + n):
                    continue
                got = cells.setdefault((a - cell, mode, tuple(pal), sets[cs]), {})
                for i, ink in enumerate(inks):
                    if k > got.get(cell + i, (0, ""))[0]:
                        got[cell + i] = (k, ink)
        out: dict[int, int] = {}
        for (base, mode, pal, cs), got in sorted(
            cells.items(), key=lambda t: (-len(t[1]), str(t[0]))
        ):
            for run in _runs(sorted(got)):
                a = base + run[0]
                n = out[a] = out.get(a, 0) + 1
                by = dict.fromkeys(run)
                yield self._use(
                    f"screen:{hx(a)}:{n}",
                    {
                        "what": "screen",
                        "start": hx(a),
                        "end": hx(base + run[-1] + 1),
                        "cell": run[0],
                        "mode": mode,
                        "colours": colours(CHAR_COLOURS, pal),
                        "inks": "".join(
                            got[i][1] if i in by else "." for i in range(run[0], run[-1] + 1)
                        ),
                        "charset": [
                            [c, k, src] + ([] if at is None else [hx(at)]) for c, k, src, at in cs
                        ],
                        "samples": max(got[i][0] for i in run),
                    },
                )


def _ranked(c: Counter[Any]) -> list[tuple[Any, int]]:
    return sorted(c.items(), key=lambda t: (-t[1], t[0]))


def _runs(cells: list[int]) -> list[list[int]]:
    out: list[list[int]] = []
    for c in cells:
        if out and c - out[-1][-1] <= CELL_GAP:
            out[-1].append(c)
        else:
            out.append([c])
    return out

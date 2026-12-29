"""Preview parameters of the graphics objects, for the `layouts` pass.

A sprite or charset preview is a list of `runs`: stretches of the object with one stride, mode and
set of colours. What a run rests on is written beside it:

- `stride_basis`: the split's own basis (`offset_table`, `copy`, `vic`), `shown` for a grid a
  profile run showed, `guess`;
- `basis` of its mode: `layout` (the VIC layouts and sprite pointers prove it), `shown` (a profile
  run showed these bytes), `neighbours` (shown for other frames of the object), `same_code` (the
  store that shows them showed other objects' frames in it), `register` (the register holds one
  value in the whole program and the bytes look it), `marker` (the sprite editors' marker in byte 63
  of every shape says mode and colour), `unknown`. An unknown mode names the `likely`
  one and `why`; the picture then shows both.

Colours come from what was shown, else from a register with one value, else from what the
program's other graphics of the kind were shown with or the generator's default, both `assumed`.

Bytes that are no picture get none, and `layout.no_preview` says why (`no_picture`). Where a derived
copy brings an object's bytes from elsewhere, the preview's `content` names where they are, and the
copy's source says in which object it is drawn (`drawn_in`).
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from rc64.analyze import hwheld
from rc64.analyze.base import StoreView
from rc64.analyze.data.vic import configs
from rc64.analyze.finish.no_picture import why_not
from rc64.analyze.finish.shapes_look import (
    FRAME_LINES,
    PAIRS_LEAST,
    bytes_a_line,
    likely,
    pair_changes,
)
from rc64.analyze.util import hx, parse_hex
from rc64.store.records import Record

GENERATOR = {
    "sprites": "sprites",
    "charset": "charset",
    "screen_data": "screen",
    "colours": "screen",
    "bitmap": "bitmap",
}
STRIDE = {"sprites": 64, "charset": 8, "screen": 40, "bitmap": 8}
# colour registers per generator: name -> register; the default a generator draws with when
# the register is not single-valued (marked `assumed`)
COLOURS: dict[str, dict[str, tuple[int, int]]] = {
    "sprites": {
        "background": (0xD021, 0),
        "sprite": (0xD027, 1),
        "multicolour0": (0xD025, 12),
        "multicolour1": (0xD026, 11),
    },
    "charset": {
        "background": (0xD021, 0),
        "multicolour1": (0xD022, 12),
        "multicolour2": (0xD023, 11),
    },
    "screen": {
        "background": (0xD021, 0),
        "multicolour1": (0xD022, 12),
        "multicolour2": (0xD023, 11),
    },
    "bitmap": {"background": (0xD021, 0)},
}
FOREGROUND = 1  # character and hires bitmap ink when no colour source is known
MOVE_MIN = 32  # bytes a copy must bring to be an object's picture

Seg = dict[str, Any]


class Previews:
    """The `preview` data per object. Built once per run of the pass."""

    def __init__(self, view: StoreView, img: Any, objects: list[Record]) -> None:
        self.view, self.img = view, img
        self.objects = sorted(
            (parse_hex(o.data["start"]), parse_hex(o.data["end"]), o) for o in objects
        )
        self._held: dict[int, list[tuple[int, int]]] | None = None
        uses = [
            (parse_hex(r.data["start"]), parse_hex(r.data["end"]), r)
            for r in view.of("display_use")
        ]
        uses.sort(key=lambda t: (t[0], t[1], t[2].id))
        self.uses = {
            w: [u for u in uses if u[2].data["what"] == w] for w in ("sprites", "glyphs", "screen")
        }
        self.banks = {c.bank for c in configs(view, firm=True)}
        self.banks &= {
            parse_hex(r.data["bank"])
            for r in view.of("vic_layout_fact")
            if r.data["bank"] is not None and (r.data["sites"] or r.data["copies"])
        } or self.banks  # (the bank the machine starts in, unless the program selects none)
        self.common = {w: self._common(w) for w in ("sprites", "glyphs")}
        self.marks = [
            (parse_hex(m[0]), parse_hex(m[1]))
            for c in view.of("cand")
            if (m := (c.data.get("params") or {}).get("marked"))
        ]
        self.moves = self._moves()
        self._shown_where_copied()
        self.codes = self._codes()

    # what is shared --------------------------------------------------------------------------

    def bytes_at(self, s: int, e: int) -> bytes:
        return bytes(self.img.read(a) for a in range(s, e))

    def _common(self, what: str) -> dict[str, int]:
        """The colours most of the program's shown sprites (or glyphs) have."""
        votes: dict[str, Counter[int]] = {}
        for s, e, r in self.uses[what]:
            cols = r.data["readings"][0]["colours"] if what == "sprites" else r.data["colours"]
            for k, v in cols.items():
                votes.setdefault(k, Counter())[v] += e - s
        return {k: max(c.items(), key=lambda t: (t[1], -t[0]))[0] for k, c in votes.items()}

    def _moves(self) -> dict[str, list[tuple[int, int, int, str, str]]]:
        """Destination object -> (start, end, source address, copy id, source object id) of the
        derived copies that bring graphics into it, where the object's own bytes are blank."""
        out: dict[str, list[tuple[int, int, int, str, str]]] = {}
        for c in sorted(self.view.of("copy"), key=lambda r: (parse_hex(r.data["dst"]), r.id)):
            n = int(c.data["len"])
            if c.authority == "inferred" or not c.data.get("src_in_image") or n < MOVE_MIN:
                continue
            src, dst = parse_hex(c.data["src"]), parse_hex(c.data["dst"])
            at = self.object_at(dst)
            if at is None or at[2].data.get("kind") not in GENERATOR:
                continue
            s, e, o = at
            a, b = max(s, dst), min(e, dst + n)
            if b - a < MOVE_MIN or not all(self.img.loaded(x) for x in (a, b - 1)):
                continue
            came = self.bytes_at(src + a - dst, src + b - dst)
            if not _blank(self.bytes_at(a, b)) or _blank(came):
                continue  # (the file holds something there itself, or the copy brings nothing)
            owner = self.object_at(src + a - dst)
            out.setdefault(o.id, []).append(
                (a, b, src + a - dst, c.id, owner[2].id if owner else "")
            )
        return out

    def _shown_where_copied(self) -> None:
        """Bytes a run showed count as shown in the object a copy brings them to as well, and in
        one kept to be copied over them (the other half of a picture that is swapped)."""
        moved = [m[:3] for mv in self.moves.values() for m in mv]
        for c in self.view.of("copy"):
            n, src, dst = int(c.data["len"]), parse_hex(c.data["src"]), parse_hex(c.data["dst"])
            if c.authority == "inferred" or not c.data.get("src_in_image") or n < MOVE_MIN:
                continue
            if not any(s < src + n and src < e for u in self.uses.values() for s, e, _r in u):
                moved.append((src, src + n, dst))
        for what in ("sprites", "glyphs"):
            more = [
                (dst + s - src, dst + e - src, r)
                for s, e, r in self.uses[what]
                for dst, end, src in moved
                if src <= s and e <= src + end - dst
            ]
            self.uses[what] = sorted(self.uses[what] + more, key=lambda t: (t[0], t[1], t[2].id))

    def _codes(self) -> dict[str, list[Record]]:
        """Store that fills a displayed sprite -> the shown frames it took from any object."""
        out: dict[str, list[Record]] = {}
        for sink in self._sinks():
            s, e = parse_hex(sink.data["start"]), parse_hex(sink.data["end"])
            looks = [r for a, b, r in self.uses["sprites"] if s <= a and b <= e]
            for x in sink.supports:
                if x.startswith("xref:"):
                    out.setdefault(x, []).extend(looks)
        return out

    def _sinks(self) -> list[Record]:
        return [r for r in self.view.of("sink") if r.data["kind"] == "sprites"]

    def _by_code(self, s: int, e: int) -> Record | None:
        """A frame shown from another object by the very store that shows this one's, where every
        frame that store took was shown in one mode."""
        looks: dict[str, Record] = {}
        for sink in self._sinks():
            if parse_hex(sink.data["start"]) <= s and e <= parse_hex(sink.data["end"]):
                for x in sink.supports:
                    looks.update({r.id: r for r in self.codes.get(x, [])})
        if len({r.data["readings"][0]["mode"] for r in looks.values()}) != 1:
            return None
        most = Counter({k: sum(x["samples"] for x in r.data["readings"]) for k, r in looks.items()})
        return looks[min(most, key=lambda k: (-most[k], k))]

    def object_at(self, a: int) -> tuple[int, int, Record] | None:
        return next((t for t in self.objects if t[0] <= a < t[1]), None)

    def _whole(self, oid: str) -> bool:
        """Every byte of the object comes from others of its kind: they are the picture, this is
        the place it is shown from or kept in."""
        mv = self.moves.get(oid)
        o = self.view.get(oid)
        if not mv or o is None:
            return False
        s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"])
        own = bytes(self.img.read(x) for x in range(s, e) if not any(a <= x < b for a, b, *_ in mv))
        owners = [self.view.get(m[4]) for m in mv]
        same = all(x is not None and x.data.get("kind") == o.data.get("kind") for x in owners)
        return same and len(own) * 2 < e - s and (not own or _blank(own))

    def _register(self, reg: int, default: int, common: int | None = None) -> dict[str, Any]:
        if self._held is None:
            regs = {r for g in COLOURS.values() for r, _d in g.values()}
            self._held = hwheld.held(self.view, regs | set(range(0xD027, 0xD02F)) | {0xD01C})
        v = hwheld.single(self._held.get(reg, []), 0x0F)
        if v is not None:
            return {"value": v, "assumed": False}
        if common is not None:
            return {"value": common, "assumed": True, "from": "the program's other graphics"}
        return {"value": default, "assumed": True}

    def _flags(self) -> str | None:
        """The sprites' mode where `$D01C` only ever selects one for every sprite it switches."""
        self._register(0xD021, 0)
        vals = (self._held or {}).get(0xD01C, [])
        known = {v for v, m in vals if not m}
        if len(known) != len(vals) or not known:
            return None
        if known == {0}:
            return "hires"
        return "multicolour" if known - {0} == {0xFF} else None

    # one object ------------------------------------------------------------------------------

    def generator(self, o: Record) -> str:
        return GENERATOR[str(o.data["kind"])]

    def no_picture(self, o: Record, s: int, e: int, used: list[Record]) -> str | None:
        """Why an object of a graphics kind is no picture, None when it is one."""
        return why_not(self, o, s, e, used)

    def frames(self, s: int, e: int, used: list[Record]) -> int:
        return sum(int(x["count"]) for x in self._sprite_segments(s, e, used))

    def over(self, what: str, s: int, e: int) -> Record | None:
        """The stretch of screen cells that covers most of the object."""
        best: tuple[int, int, Record] | None = None
        for a, b, r in self.uses[what]:
            ov = min(b, e) - max(a, s)
            k = (ov, int(r.data.get("samples", 0)))
            if ov > 0 and (best is None or k > best[:2]):
                best = (*k, r)
        return best[2] if best is not None and best[0] * 2 >= e - s else None

    def record(self, o: Record, s: int, e: int, used: list[Record]) -> tuple[dict[str, Any], Any]:
        """(the preview's data, the source split it takes its parameters from)."""
        gen = GENERATOR[str(o.data["kind"])]
        src = next((r for r in used if (r.data.get("preview") or {}).get("generator") == gen), None)
        data: dict[str, Any] = {
            "object": o.id,
            "generator": gen,
            "offset": hx(s),
            "size": e - s,
            "source": src.id if src is not None else "none",
        }
        read = self._read(o.id, s)
        if gen == "sprites":
            self._sprites(data, s, e, used, read)
        elif gen == "charset":
            self._charset(data, s, e, src, read)
        else:
            self._cells(data, o, s, e, src)
        if o.id in self.moves and self._whole(o.id):
            data["drawn_in"] = self.moves[o.id][0][4]
        elif o.id in self.moves:
            data["content"] = [[a - s, b - a, hx(at)] for a, b, at, _c, _o in self.moves[o.id]]
        for dst, mv in self.moves.items():
            got = sum(b - a for a, b, _at, _c, owner in mv if owner == o.id)
            if dst != o.id and got * 2 >= e - s and not self._whole(dst):
                data["drawn_in"] = dst
        return data, src

    def _read(self, oid: str, s: int) -> Any:
        """The object's bytes as they are shown: a copy's where one brings them."""
        moved = self.moves.get(oid, [])

        def read(a: int, b: int) -> bytes:
            out = bytearray(self.bytes_at(a, b))
            for x, y, at, _c, _o in moved:
                lo, hi = max(a, x), min(b, y)
                if lo < hi:
                    out[lo - a : hi - a] = self.bytes_at(at + lo - x, at + hi - x)
            return bytes(out)

        return read

    # sprites ---------------------------------------------------------------------------------

    def _sprite_segments(self, s: int, e: int, used: list[Record]) -> list[Seg]:
        """The object as stretches of one stride, each on its own split's grid."""
        cut: list[Seg] = []
        at = s
        own = [r for r in used if r.data.get("kind") == "sprites" and r.data.get("stride")]
        # (a split inside a longer one of another stride describes the same frames' place)
        own = [r for r in own if not any(_inside(r, q) for q in own if q is not r)]
        for r in sorted(own, key=lambda r: parse_hex(r.data["start"])):
            rs, re_ = parse_hex(r.data["start"]), parse_hex(r.data["end"])
            stride = int(r.data["stride"])
            a = rs if rs >= at else rs + -(-(at - rs) // stride) * stride
            if r.data.get("stride_basis") == "guess" and stride == 64 and at % 64 == 0 and rs < at:
                a = at  # (the VIC's own grid before a guessed one)
            b = min(re_, e)
            if a > at and a - at >= STRIDE["sprites"]:
                cut.append({"start": at, "end": a, "stride": 64, "stride_basis": "guess"})
            if b - a >= min(stride, 63):
                basis = str(r.data.get("stride_basis") or "guess")
                mode = str((r.data.get("preview") or {}).get("mode") or "unknown")
                cut.append({"start": a, "end": b, "stride": stride, "stride_basis": basis,
                            "mode": mode})  # fmt: skip
                at = b
        if e - at >= STRIDE["sprites"] - 1 or (not cut and self._shown_in(at, e)):
            cut.append({"start": at, "end": e, "stride": 64, "stride_basis": "guess"})
        out: list[Seg] = []
        for g in cut:
            out += self._regrid(g) if g["stride_basis"] == "guess" else [g]
        for g in out:
            n, st = g["end"] - g["start"], g["stride"]
            g["count"] = (n + (1 if st == 64 else 0)) // st
        return [g for g in out if g["count"]]

    def _shown_in(self, s: int, e: int) -> list[tuple[int, int]]:
        return [(a, b) for a, b, _r in self.uses["sprites"] if s <= a and b <= e]

    def _regrid(self, g: Seg) -> list[Seg]:
        """A stretch whose stride is a guess, on the grid of the frames a run showed in it."""
        shown = self._shown_in(g["start"], g["end"])
        if not shown:
            return [g]
        size = max(b - a for a, b in shown)
        stride = 64 if size == 63 else size
        first = shown[0][0]
        if (first - g["start"]) % stride == 0:
            first = g["start"]
        out = [{**g, "start": first, "stride": stride, "stride_basis": "shown"}]
        if first - g["start"] >= 64:
            out.insert(0, {**g, "end": first})
        return out

    def _marked(self, a: int, stride: int) -> bool:
        return stride == 64 and any(s <= a < e and (a - s) % 64 == 0 for s, e in self.marks)

    @staticmethod
    def _mixed(body: bytes, stride: int, guess: str) -> bool:
        """Many frames of the stretch look drawn in the other mode than it does as a whole."""
        each = [body[i : i + stride] for i in range(0, len(body), stride)]
        other = sum(likely(f)[0] != guess and sum(pair_changes(f)) >= PAIRS_LEAST for f in each)
        return len(each) >= 4 and other * 4 >= len(each)

    def _look(self, a: int, b: int) -> Record | None:
        return next(
            (r for s, e, r in self.uses["sprites"] if a <= s < b and (e - s) * 2 >= min(b - a, 63)),
            None,
        )

    def _sprites(self, data: dict[str, Any], s: int, e: int, used: list[Record], read: Any) -> None:
        segs = self._sprite_segments(s, e, used)
        runs: list[dict[str, Any]] = []
        flags = self._flags()
        # the frames of the object a run showed, per stride: they speak for the others of it
        seen: dict[int, list[tuple[int, Record]]] = {}
        for g in segs:
            for a in (g["start"] + i * g["stride"] for i in range(g["count"])):
                r = self._look(a, min(a + g["stride"], e))
                if r is not None:
                    seen.setdefault(g["stride"], []).append((a, r))
        for g in segs:
            st, n = g["stride"], g["count"]
            at = [g["start"] + i * st for i in range(n)]
            here = dict(seen.get(st, []))
            looks = [here.get(a) for a in at]
            whole = st == 64 or st % 3 == 0  # (else no lines of a sprite, and not shown as such)
            code = self._by_code(g["start"], g["end"]) if whole and not here else None
            body = b"".join(read(a, min(a + st, e)) for i, a in enumerate(at) if looks[i] is None)
            for i in range(n):
                near = min(here, key=lambda a: (abs(a - at[i]), a), default=None)
                look = here[near] if near is not None else None
                sure = near == at[i] and look is not None and not look.data.get("beside")
                run = self._one(g, look, sure, flags, code, body)
                if run["basis"] not in ("shown", "layout") and self._marked(at[i], st):
                    # (the shape's own marker says its mode and colour)
                    tag = read(at[i] + 63, at[i] + 64)[0]
                    run.update(mode="multicolour" if tag & 0x80 else "hires", basis="marker")
                    run["colours"]["sprite"] = {"value": tag & 15, "assumed": False}
                    for k in ("likely", "why"):
                        run.pop(k, None)
                wide = bytes_a_line(st) if look is None or near != at[i] else look.data["width"]
                run.update(offset=at[i] - s, stride=st, count=1, width=wide,
                           stride_basis=g["stride_basis"])  # fmt: skip
                last = runs[-1] if runs else None
                if (
                    last is not None
                    and last["offset"] + last["count"] * last["stride"] == run["offset"]
                    and all(last.get(k) == run.get(k) for k in _SAME)
                ):
                    last["count"] += 1
                else:
                    runs.append(run)
        _summary(data, runs, STRIDE["sprites"])
        data["width"] = (
            24 if data["stride"] % 3 == 0 or data["stride"] == 64 else 8 * runs[0]["width"]
        )
        data["height"] = min(FRAME_LINES, data["stride"] // (data["width"] // 8))

    def _one(self, g: Seg, look: Record | None, here: bool,
             flags: str | None, code: Record | None, body: bytes) -> dict[str, Any]:  # fmt: skip
        """One frame's mode and colours and what they rest on. `look` is the nearest frame a run
        showed (`here`: the frame itself), `body` all its stretch holds that no run showed."""
        mode, basis = g.get("mode", "unknown"), "layout"
        out: dict[str, Any] = {}
        if look is not None and (here or mode == "unknown"):
            mode = look.data["readings"][0]["mode"]
            basis = "shown" if here else "neighbours"
        elif mode == "unknown" and code is not None:
            look, mode, basis = code, code.data["readings"][0]["mode"], "same_code"
        if mode == "unknown":
            guess, why = likely(body)
            if flags == guess and not self._mixed(body, g["stride"], guess):
                mode, basis = guess, "register"
            else:
                out.update(likely=guess, why=why)
                basis = "unknown"
            if flags is not None and mode == "unknown":
                out["why"] += f"; $D01C $D01C only ever selects {flags}"
        cols: dict[str, Any] = {}
        for k, (reg, dflt) in COLOURS["sprites"].items():
            if look is not None:
                v = look.data["readings"][0]["colours"][k]
                cols[k] = {"value": v, "assumed": not here, "from": basis}
            else:
                cols[k] = self._register(reg, dflt, self.common["sprites"].get(k))
        return {"mode": mode, "basis": basis, "colours": cols, **out}

    # charsets --------------------------------------------------------------------------------

    def _charset(self, data: dict[str, Any], s: int, e: int, src: Record | None, read: Any) -> None:
        pre = (src.data.get("preview") or {}) if src is not None else {}
        base = (src.data.get("base") if src is not None else None) or None
        shown: dict[int, tuple[str, int, dict[str, int]]] = {}
        for a, b, r in self.uses["glyphs"]:
            if b <= s or e <= a:
                continue
            g = a
            for n, mode, ink in r.data["looks"]:
                for _ in range(n):
                    shown[g] = (mode, int(ink), r.data["colours"])
                    g += 8
        phase = (parse_hex(base) - s) % 8 if base else (min(shown) - s) % 8 if shown else 0
        count = (e - s - phase) // 8
        glyphs = [s + phase + 8 * i for i in range(count)]
        mine = [g for g in glyphs if g in shown]
        mode = str(pre.get("mode", "unknown"))
        runs: list[dict[str, Any]] = []
        for g in glyphs:
            run: dict[str, Any]
            if mine:
                near = min(mine, key=lambda x: (abs(x - g), x))
                how, ink, pal = shown[near]
                cols = {k: {"value": v, "assumed": near != g} for k, v in pal.items()}
                cols["foreground"] = {"value": ink, "assumed": near != g}
                run = {"mode": how, "basis": "shown" if near == g else "neighbours",
                       "colours": cols}  # fmt: skip
            else:
                cols = {
                    k: self._register(reg, dflt, self.common["glyphs"].get(k))
                    for k, (reg, dflt) in COLOURS["charset"].items()
                }
                cols["foreground"] = {"value": FOREGROUND, "assumed": True}
                run = {"mode": mode, "basis": "layout" if mode != "unknown" else "unknown",
                       "colours": cols}  # fmt: skip
                if mode == "unknown":
                    run["likely"], run["why"] = likely(read(s + phase, e))
            run.update(offset=g - s, stride=8, count=1)
            last = runs[-1] if runs else None
            if last is not None and all(last.get(k) == run.get(k) for k in _SAME):
                last["count"] += 1
            else:
                runs.append(run)
        _summary(data, runs, STRIDE["charset"])

    # screens and bitmaps ---------------------------------------------------------------------

    def _cells(self, data: dict[str, Any], o: Record, s: int, e: int, src: Record | None) -> None:
        gen = data["generator"]
        p: dict[str, Any] = dict(src.data["preview"]) if src is not None else {}
        stride = int(p.get("stride") or STRIDE[gen])
        data["stride"] = stride
        data["count"] = -(-(e - s) // stride) if gen == "screen" else (e - s) // stride
        data["mode"] = p.get("mode", "unknown")
        colours = {k: self._register(reg, dflt) for k, (reg, dflt) in COLOURS[gen].items()}
        if o.data["kind"] == "colours":
            data["role"] = "colour"
        if gen == "bitmap" or "colour" not in p:
            colours["foreground"] = {"value": FOREGROUND, "assumed": True}
        sources: dict[str, Any] = {
            k: self._named(p[k]) for k in ("charset", "screen", "colour", "bitmap") if k in p
        }
        if gen == "screen" and p.get("charset_rom"):
            sources["charset"] = f"rom:{p['charset_rom']}"
        use = self.over("screen", s, e) if gen == "screen" and "tiles" not in p else None
        if use is not None and data.get("role") != "colour":
            u = use.data
            a = parse_hex(u["start"])
            first = int(u["cell"]) - a + s  # the cell the object's first byte is shown in
            data.update(stride=40, mode=u["mode"], basis="shown", cell=max(first, 0))
            data["count"] = -(-(data["cell"] % 40 + e - s) // 40)
            inks = u["inks"]
            data["inks"] = "".join(
                inks[x - a] if 0 <= x - a < len(inks) else "." for x in range(s, e)
            )
            if u["mode"] == "hires":  # (text in the background's colour, to be shown later)
                data["inks"] = data["inks"].replace(f"{u['colours']['background']:X}", ".")
            colours.update({k: {"value": v, "assumed": False} for k, v in u["colours"].items()})
            sources["charset"] = {"segments": u["charset"]}
        elif gen == "screen" and "charset" not in sources:
            sources["charset"] = "rom:upper"
            data["assumed"] = ["charset"]
        data["colours"] = colours
        if sources:
            data["sources"] = sources
        for k in ("width", "rows", "tiles", "frames"):
            if k in p and k not in data:
                data[k] = p[k]

    def _named(self, addr: Any) -> Any:
        """An address a split named as a companion (a screen, a charset) -> its data object."""
        if not isinstance(addr, str) or not addr.startswith("$"):
            return addr
        at = self.object_at(parse_hex(addr))
        return at[2].id if at is not None else addr  # not in the image: the address stands


_SAME = ("stride", "mode", "basis", "stride_basis", "likely", "why", "colours", "width")


def _blank(data: bytes) -> bool:
    """One value but for a stray byte or two: a buffer the program fills, not a picture."""
    top = max(Counter(data).values(), default=0)
    return (len(data) - top) * 64 <= len(data)


def guessed(data: dict[str, Any]) -> bool:
    """Something in the parameters rests on a simulated run or on no evidence at all."""
    parts = [data, *data.get("runs", [])]
    return any(p.get("basis", "layout") != "layout" for p in parts) or any(
        r.get("stride_basis") in ("shown", "guess") for r in data.get("runs", [])
    )


def _inside(r: Record, q: Record) -> bool:
    """`r` lies in `q`, a longer split of another stride whose frames start before it."""
    a, b = parse_hex(r.data["start"]), parse_hex(r.data["end"])
    s, e = parse_hex(q.data["start"]), parse_hex(q.data["end"])
    return s <= a and b <= e and e - s > b - a and q.data.get("stride_basis") != "guess"


def _summary(data: dict[str, Any], runs: list[dict[str, Any]], stride: int) -> None:
    """The record's one-value fields, for readers that take the object as one: the stride, mode
    and colours most of its frames have."""
    size: Counter[int] = Counter()
    modes: Counter[str] = Counter()
    for r in runs:
        size[r["stride"]] += r["count"]
        modes[r["mode"]] += r["count"]
    data["stride"] = max(size.items(), key=lambda t: (t[1], -t[0]))[0] if size else stride
    data["count"] = sum(r["count"] for r in runs)
    data["mode"] = max(modes.items(), key=lambda t: (t[1], t[0]))[0] if modes else "unknown"
    best = max(runs, key=lambda r: r["count"], default=None)
    data["colours"] = dict(best["colours"]) if best is not None else {}
    data["runs"] = runs

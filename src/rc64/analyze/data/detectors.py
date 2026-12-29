"""The `detectors` pass: scored guesses for bytes no stronger evidence explains.

Only bytes that proven code, accessor extents, copies, sinks, fills and the BASIC chain leave
open are scanned, so a detector never competes with evidence (and never reads the arbiter's own
output, which would feed back into it). Every candidate is `inferred`, carries the rules that fired
and a score, and is weighed by `resolve` below every derived claim.

- padding: a run of at least 16 equal bytes;
- text: at least 8 bytes of PETSCII or screen-code letters, digits, spaces and punctuation, at
  least 60% letters, optionally ending in a zero terminator;
- sprites: a 64-byte aligned block that is not uniform, whose byte 63 is a pad (zero, or the
  sprite editors' marker: bit 7 for multicolour and a colour in the low nibble), with at least
  3 distinct rows, and that holds no text run;
- marked sprites: blocks in a row whose byte 63 is the editors' marker, at least `MARKED_MIN` of
  them multicolour, blank ones among them: no other data has it every 64 bytes, so the set goes
  before what a VIC window or a charset guess says of the same bytes (`params.marked`: its span);
- padding stops at the 64-byte line where the run's last bytes are the blank start of such a
  block;
- sprite run: off the grid, at least 3 such 64-byte frames in a row from the first free byte;
- charset: a 2K-aligned 1K or 2K block whose space character (offset $100) is blank and whose
  other characters are mostly non-blank;
- the table samplers (`samplers`): bit masks, row tables, sines, frequency tables and quarter
  squares, in the free bytes and in tables an accessor bounds but nothing gives a kind (those
  must fit the whole extent, or two touching extents of one length as a low and a high column).

The source of a copy that no sink or accessor explains is scanned like free bytes: the copy
bounds it, and nothing says what it is.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.data import samplers
from rc64.analyze.util import hx, image, parse_hex, program_mask, runs
from rc64.store.records import Record

PAD_MIN = 16
TEXT_MIN = 8
RUN_MIN = 3  # frames: fewer in a row off the grid is chance


def _petscii_letter(b: int) -> bool:
    return 0x41 <= b <= 0x5A or 0xC1 <= b <= 0xDA or 0x61 <= b <= 0x7A


def _petscii_text(b: int) -> bool:
    return 0x20 <= b <= 0x5F or 0xC1 <= b <= 0xDA or 0x61 <= b <= 0x7A or b == 0x0D


def _screen_letter(b: int) -> bool:
    return 0x01 <= b <= 0x1A


def _screen_text(b: int) -> bool:
    return 0x01 <= b <= 0x1A or 0x20 <= b <= 0x3F


def _shape(blk: list[int]) -> bool:
    """A 64-byte block that can be a sprite shape: a pad byte in byte 63, not uniform, at least
    3 distinct rows."""
    rows = {tuple(blk[i : i + 3]) for i in range(0, 63, 3)}
    return blk[63] & 0x70 == 0 and len(set(blk[:63])) >= 3 and len(rows) >= 3


MARKED_MIN = 8  # multicolour markers in a row that make a set of the sprite editors


def marker(pad: int) -> bool:
    """Byte 63 as the sprite editors leave it: bit 7 for a multicolour shape, its colour below."""
    return pad & 0x70 == 0 and pad != 0


CPU_PAGES = 0x0200  # a set shown from the zero page is a layout on its way to another
SHOWN_FRAME = 21  # bytes of a shown frame worth a claim
SHOWN_GLYPHS = 8  # shown glyphs that make a set
SHOWN_GAP = 128  # bytes of glyphs not shown between two that were


class Detectors(Pass):
    name = "detectors"
    needs = frozenset({"image", "accessor", "sink"})
    uses = frozenset({"copy", "fill", "basic_program", "ins", "display_use"})
    produces = frozenset({"cand"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        found = list(self._found(view))
        for kind, s, e, rules, ids in self._shown(view):
            # a set the byte pattern found on the same grid is the set the shown shapes are of
            step = 64 if kind == "sprites" else 8
            of = [
                c
                for c in found
                if c.data["kind"] == kind
                and parse_hex(c.data["start"]) < e
                and s < parse_hex(c.data["end"])
                and (parse_hex(c.data["start"]) - s) % step == 0
            ]
            found = [c for c in found if c not in of]
            lo = min([s, *(parse_hex(c.data["start"]) for c in of)])
            hi = max([e, *(parse_hex(c.data["end"]) for c in of)])
            if kind == "sprites" and (hi - lo) % 64 == 63 and image(view).loaded(hi):
                hi += 1  # (the byte behind a shape on the 64-byte grid is its own)
            rules = [*rules, *(str(r) for c in of for r in c.data["rules"])]
            params: dict[str, Any] = {"shown": True, "stored": True}
            marks = [m for c in of if (m := (c.data.get("params") or {}).get("marked"))]
            if marks:
                params["marked"] = [min(m[0] for m in marks), max(m[1] for m in marks)]
            found.append(self._cand(kind, lo, hi, 60, rules, params, ids))
        yield from found

    def _found(self, view: StoreView) -> Iterable[Record]:
        img = image(view)
        mask = program_mask(view)
        taken: set[int] = set()
        for r in view.of("ins"):
            if r.authority != "inferred":
                a = parse_hex(r.data.get("stored_at") or r.data["addr"])
                taken.update(range(a, a + int(r.data["len"])))
        for t, s_key, e_key in (
            ("accessor", "start", "end"),
            ("sink", "start", "end"),
            ("copy", "src", "src_end"),
            ("fill", "start", "end"),
            ("basic_program", "start", "end"),
        ):
            for r in view.of(t):
                if t in ("accessor", "sink") and r.authority == "inferred":
                    continue
                taken.update(range(parse_hex(r.data[s_key]), parse_hex(r.data[e_key])))
        yield from self._bounded(view, img)
        free = [a for a in range(0x10000) if mask[a] and a not in taken]
        # a copy bounds its source and says nothing of what it is when nothing uses the
        # destination as anything: those bytes are looked at too, inside the copy's bounds
        known = [
            (parse_hex(r.data[s_key]), parse_hex(r.data[e_key]))
            for t, s_key, e_key in (("sink", "start", "end"), ("accessor", "start", "end"))
            for r in view.of(t)
        ]
        segments = list(runs(free))
        guess_ends = {
            parse_hex(r.data["end"])
            for t in ("accessor", "sink")
            for r in view.of(t)
            if r.authority == "inferred"
        }
        for c in view.of("copy"):
            cs, ce = parse_hex(c.data["src"]), parse_hex(c.data["src_end"])
            if (
                c.authority != "inferred"
                and c.data.get("src_in_image")
                and ce - cs >= 64
                and not any(s < ce and cs < e for s, e in known)
            ):
                segments.append((cs, ce))
        for s, e in sorted(set(segments)):
            # a table is exact where the other detectors are statistical: it goes first, and
            # they look at what it leaves
            hits = list(samplers.scan(bytes(img.read(a) for a in range(s, e))))
            for h in hits:
                yield self._cand(h.kind, s + h.start, s + h.end, h.score, h.rules, h.params)
            edges = [s, *(x for h in hits for x in (s + h.start, s + h.end)), e]
            for ls, le in zip(edges[::2], edges[1::2], strict=True):
                if le <= ls:
                    continue
                yield from self._padding(img, ls, le)
                texts = list(self._text(img, ls, le))
                yield from texts
                spans = [(parse_hex(t.data["start"]), parse_hex(t.data["end"])) for t in texts]
                marked = list(self._marked(img, ls, le))
                yield from marked
                sets = [(parse_hex(m.data["start"]), parse_hex(m.data["end"])) for m in marked]
                # (a guessed extent that ends in here is a place a stored set can start)
                for at in [ls, *sorted(x for x in guess_ends if ls < x < le)]:
                    for r in self._sprite_run(img, at, le, spans):
                        if not any(a < parse_hex(r.data["end"]) and at < b for a, b in sets):
                            yield r
                yield from self._sprites(img, ls, le, spans, sets)
                yield from self._charset(img, ls, le)

    def _shown(self, view: StoreView) -> Iterable[tuple[str, int, int, list[str], list[str]]]:
        """Sprite frames that follow each other and glyph runs a profile run showed."""
        frames: list[tuple[int, int, list[str]]] = []
        last_frame = 0
        glyphs: list[tuple[int, int, list[str], int, str]] = []
        for r in sorted(view.of("display_use"), key=lambda r: (parse_hex(r.data["start"]), r.id)):
            s, e = parse_hex(r.data["start"]), parse_hex(r.data["end"])
            if r.data["what"] == "sprites" and r.data["width"] == 3 and e - s >= SHOWN_FRAME:
                # (byte 64 of a shape is never shown)
                gap = s - frames[-1][1] if frames else -1
                if gap == 0 or (gap == 1 and s - last_frame == 64):
                    frames[-1] = (frames[-1][0], e, [*frames[-1][2], r.id])
                else:
                    frames.append((s, e, [r.id]))
                last_frame = s
            elif r.data["what"] == "glyphs" and s - 8 * int(r.data["first"]) >= CPU_PAGES:
                base = hx(s - 8 * int(r.data["first"]))
                last = glyphs[-1] if glyphs else None
                if last is not None and last[4] == base and s - last[1] <= SHOWN_GAP:
                    n = last[3] + (e - s) // 8
                    glyphs[-1] = (last[0], e, [*last[2], r.id], n, base)
                else:
                    glyphs.append((s, e, [r.id], (e - s) // 8, base))
        for s, e, ids in frames:
            yield "sprites", s, e, [f"{len(ids)} shape(s) a profile run showed"], ids
        for s, e, ids, n, _base in glyphs:
            if n >= SHOWN_GLYPHS:
                yield "charset", s, e, [f"{n} glyphs a profile run showed"], ids

    def _cand(
        self,
        kind: str,
        s: int,
        e: int,
        score: int,
        rules: list[str],
        params: dict[str, Any] | None = None,
        sup: list[str] | None = None,
    ) -> Record:
        data = {"kind": kind, "start": hx(s), "end": hx(e), "score": score, "rules": rules}
        if params is not None:
            data["params"] = params
        return self.rec("cand", f"cand:{kind}:{hx(s)}", "inferred", data, sup or [])

    def _bounded(self, view: StoreView, img: Any) -> Iterable[Record]:
        """Tables an accessor bounds and no sink gives a kind: the sampler that fits the whole
        extent, or two touching extents of one length read as a low and a high column."""
        sunk = [(parse_hex(r.data["start"]), parse_hex(r.data["end"])) for r in view.of("sink")]
        accs = sorted(
            (
                (parse_hex(r.data["start"]), parse_hex(r.data["end"]), r)
                for r in view.of("accessor")
                if r.data["kind"] in ("table", "word_table", "address_table")
                and r.authority != "inferred"  # (a guessed extent is scanned as free bytes)
                and r.data.get("size_evidence") != "terminator"
            ),
            key=lambda t: (t[0], t[1], t[2].id),
        )
        accs = [t for t in accs if not any(s < t[1] and t[0] < e for s, e in sunk)]
        done = -1
        for i, (s, e, r) in enumerate(accs):
            if s < done or not 4 <= e - s <= 1024:
                continue
            # a low and a high column first: either alone may look like a table of its own
            hit = None
            sup = [r.id]
            nxt = next((t for t in accs[i + 1 :] if t[0] >= e), None)
            if nxt is not None and nxt[0] == e and nxt[1] - e == e - s:
                hit = samplers.whole(bytes(img.read(a) for a in range(s, nxt[1])))
                if hit is not None and hit.params.get("form") not in ("lo_hi", "hi_lo"):
                    hit = None
                sup = [r.id, nxt[2].id]
            if hit is None:
                hit = samplers.whole(bytes(img.read(a) for a in range(s, e)))
                sup = [r.id]
            if hit is not None:
                done = s + hit.end
                yield self._cand(hit.kind, s, s + hit.end, hit.score, hit.rules, hit.params, sup)

    def _padding(self, img: object, s: int, e: int) -> Iterable[Record]:
        read = img.read  # type: ignore[attr-defined]
        a = s
        while a < e:
            v = read(a)
            b = a
            while b < e and read(b) == v:
                b += 1
            cut = b & ~63
            if a < cut < b and cut + 64 <= e and _shape([read(x) for x in range(cut, cut + 64)]):
                b = cut  # (the run's tail is the blank start of a shape)
            if b - a >= PAD_MIN:
                yield self._cand("padding", a, b, b - a, [f"run of {b - a} x ${v:02X}"])
            a = max(b, a + 1)

    def _text(self, img: object, s: int, e: int) -> Iterable[Record]:
        read = img.read  # type: ignore[attr-defined]
        for name, ok, letter in (
            ("text", _petscii_text, _petscii_letter),
            ("screen_text", _screen_text, _screen_letter),
        ):
            a = s
            while a < e:
                b = a
                while b < e and ok(read(b)):
                    b += 1
                n = b - a
                if n >= TEXT_MIN:
                    letters = sum(1 for x in range(a, b) if letter(read(x)))
                    distinct = len({read(x) for x in range(a, b)})
                    if letters >= 0.6 * n and distinct >= 4:
                        end = b + 1 if b < e and read(b) == 0 else b
                        rules = [f"{letters}/{n} letters", f"{distinct} distinct bytes"]
                        if end > b:
                            rules.append("zero terminator")
                        yield self._cand(name, a, end, n, rules)
                a = max(b, a + 1)

    def _sprites(
        self, img: object, s: int, e: int, texts: list[tuple[int, int]],
        marked: list[tuple[int, int]],
    ) -> Iterable[Record]:  # fmt: skip
        """Shapes on the 64-byte grid; shapes in a row are one set."""
        read = img.read  # type: ignore[attr-defined]
        a = (s + 63) & ~63
        run: list[tuple[int, int, int]] = []  # (start, score, distinct rows) of the open set

        def close() -> Iterable[Record]:
            if run:
                start, n = run[0][0], len(run)
                score = max(sc for _a, sc, _r in run) + 5 * (n - 1)
                rules = ["64-byte aligned", f"pad byte ${read(start + 63):02X}"]
                rules.append(f"{run[0][2]} rows" if n == 1 else f"{n} shapes")
                yield self._cand("sprites", start, start + 64 * n, min(score, 60), rules)
                run.clear()

        while a + 64 <= e:
            blk = [read(x) for x in range(a, a + 64)]
            # (a block holding a text run is not a shape)
            if (
                not any(ms <= a < me for ms, me in marked)
                and _shape(blk)
                and not any(ts < a + 64 and a < te for ts, te in texts)
            ):
                rows = [tuple(blk[i : i + 3]) for i in range(0, 63, 3)]
                blank = any(r == (0, 0, 0) for r in rows)
                score = 20 + (10 if blank else 0) + (5 if blk[63] == 0x80 else 0)
                run.append((a, score, len(set(rows))))
            else:
                yield from close()
            a += 64
        yield from close()

    def _marked(self, img: object, s: int, e: int) -> Iterable[Record]:
        read = img.read  # type: ignore[attr-defined]
        blocks = range((s + 63) & ~63, e - 63, 64)
        for a, b in runs(x // 64 for x in blocks if marker(read(x + 63))):
            shape = {k: _shape([read(x) for x in range(k * 64, k * 64 + 64)]) for k in range(a, b)}
            multi = {k for k in range(a, b) if read(k * 64 + 63) & 0x80}
            # (a low byte by chance before or behind the set is no marker)
            while a < b and a not in multi and not shape[a]:
                a += 1
            while a < b and b - 1 not in multi and not shape[b - 1]:
                b -= 1
            n = b - a
            if len(multi) >= MARKED_MIN and sum(shape[k] for k in range(a, b)) * 2 >= n:
                rules = [f"{n} blocks with the sprite editors' marker"]
                params = {"stored": True, "marked": [hx(a * 64), hx(b * 64)]}
                yield self._cand("sprites", a * 64, b * 64, 60, rules, params)

    def _sprite_run(
        self, img: object, s: int, e: int, texts: list[tuple[int, int]]
    ) -> Iterable[Record]:
        """Shapes kept off the 64-byte grid (a program copies them to where the VIC reads
        them): at least `RUN_MIN` frames of 64 from the start of the bytes, which other
        evidence put there, each with its pad byte and rows of its own."""
        if s % 64 == 0:
            return  # (on the grid: `_sprites`)
        read = img.read  # type: ignore[attr-defined]
        a = s
        while a + 64 <= e:
            blk = [read(x) for x in range(a, a + 64)]
            rows = {tuple(blk[i : i + 3]) for i in range(0, 63, 3)}
            if blk[63] & 0x7F or len(set(blk[:63])) < 3 or len(rows) < 3:
                break
            # (letters by chance in a later frame do not end a set that has begun)
            if (a - s) // 64 < RUN_MIN and any(ts < a + 64 and a < te for ts, te in texts):
                break
            a += 64
        n = (a - s) // 64
        if n >= RUN_MIN:
            rules = ["starts where other evidence ends", f"{n} frames of 64 with a pad byte"]
            yield self._cand("sprites", s, a, min(60, 25 + 5 * n), rules, {"stored": True})

    def _charset(self, img: object, s: int, e: int) -> Iterable[Record]:
        read = img.read  # type: ignore[attr-defined]
        a = (s + 0x7FF) & ~0x7FF
        while a + 0x400 <= e:
            size = 0x800 if a + 0x800 <= e else 0x400
            space_blank = all(read(x) == 0 for x in range(a + 0x100, a + 0x108))
            chars = [tuple(read(x) for x in range(c, c + 8)) for c in range(a, a + size, 8)]
            filled = sum(1 for ch in chars if any(ch))
            if space_blank and filled >= 0.6 * len(chars):
                rules = ["2K aligned", "space glyph blank", f"{filled}/{len(chars)} glyphs drawn"]
                yield self._cand("charset", a, a + size, 40, rules)
            a += 0x800

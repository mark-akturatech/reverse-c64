"""The `docs/assets/` export: copies people and other tools can open, never read by the build.

For every graphics and known-player music object `docs/assets/<label>.bin` holds exactly its
bytes (no load address). Every object with a `preview` record gets `docs/assets/<label>.png`,
drawn from the record's parameters and the image bytes only and enlarged by `SCALE` so a frame
is legible. A tune of a known player gets `docs/assets/<label>.sid`: a PSID file whose load,
init and play addresses come from the signature match, over the player and the music data its
template found. Each `.bin` and each `.sid` data part is recorded in the manifest with its
range, and `rc64 verify` compares it with the input. `docs/ASSETS.md` is the gallery: one
section per exported object, facts only, with the picture embedded.
"""

from __future__ import annotations

import struct
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.load import roms
from rc64.render import computed_tables, png, preview_text, previews, settled, splits, tree
from rc64.render.manifest import Blobs
from rc64.semantics.shown import shown
from rc64.style import wording

GRAPHICS = ("sprites", "charset", "bitmap", "screen_data", "colours")
PSID_HEADER = 0x7C
DIR = "docs/assets"
GALLERY = "docs/ASSETS.md"
# preview enlargement per generator: a display choice, never written to the facts
SCALE = {"sprites": 3, "charset": 3, "screen": 2, "bitmap": 2}


def stem(it: tree.Item, names: dict[int, str]) -> str:
    return names.get(it.start) or f"d_{it.start:04x}"


def psid(load: int, init: int, play: int, data: bytes, name: str = "") -> bytes:
    """A PSID v2 file: one song, played at the frame rate, the data led by its load address."""

    def text(s: str) -> bytes:
        return s.encode("latin-1", "replace")[:31].ljust(32, b"\0")

    head = struct.pack(">4sHHHHHHHI", b"PSID", 2, PSID_HEADER, 0, init, play, 1, 1, 0)
    head += text(name) + text("") + text("")
    head += struct.pack(">HBBBB", 0, 0, 0, 0, 0)
    assert len(head) == PSID_HEADER
    return head + struct.pack("<H", load) + data


class Assets:
    def __init__(self, facts: Facts, items: list[tree.Item], names: dict[int, str]) -> None:
        self.f = facts
        self.img = facts.image
        self.items = items
        self.names = names
        self.by_id = {it.id: it for it in items if it.obj is not None}
        self.previews = splits.read(facts).previews
        self.sem = shown(facts)  # (purposes with today's names)
        self._chargen: bytes | None | bool = False

    def bytes_of(self, s: int, e: int) -> bytes:
        return bytes(self.img.read(a) for a in range(s, e))

    def chargen(self) -> bytes | None:
        if self._chargen is False:
            self._chargen = roms.locate().images.get("chargen")
        return self._chargen  # type: ignore[return-value]

    def _source(self, ref: Any) -> bytes | None:
        """The bytes of a companion a preview names: an object, a character ROM half, or a
        charset put together from segments of the image and the ROM."""
        if isinstance(ref, dict):
            return self._composed(ref.get("segments") or [])
        if not isinstance(ref, str):
            return None
        if ref.startswith("rom:"):
            rom = self.chargen()
            if rom is None:
                return None
            return rom[0x800:0x1000] if ref == "rom:lower" else rom[:0x800]
        it = self.by_id.get(ref)
        return self.bytes_of(it.start, it.end) if it is not None else None

    def _composed(self, segments: list[list[Any]]) -> bytes | None:
        out = bytearray(0x800)
        for code, count, src, *at in segments:
            if not at:
                continue  # (glyphs the program computes: blank)
            a, n = parse_hex(at[0]), 8 * int(count)
            if src == "rom":
                rom = self.chargen()
                if rom is None:
                    return None
                got = rom[a : a + n]
            else:
                got = self.bytes_of(a, a + n)
            out[8 * int(code) : 8 * int(code) + n] = got
        return bytes(out[:0x800])

    def shown_bytes(self, it: tree.Item, p: dict[str, Any]) -> bytes:
        """The object's bytes as the program shows them: where a copy brings a part of them
        from elsewhere (`content`), that part's bytes."""
        data = bytearray(self.bytes_of(it.start, it.end))
        for off, n, at in p.get("content") or []:
            a = parse_hex(at)
            data[int(off) : int(off) + int(n)] = self.bytes_of(a, a + int(n))
        return bytes(data)

    def params(self, it: tree.Item) -> dict[str, Any] | None:
        """The preview parameters: the data pass's settled view merged into the static record,
        the static record alone where nothing is settled. Bytes of one value throughout, which
        the program fills at run time, are no picture whatever their kind."""
        static = self.previews.get(it.id)
        if static is None and len(set(self.bytes_of(it.start, it.end))) == 1:
            return None
        return settled.preview(self.sem, it.id, it.end - it.start, static)

    def kind(self, it: tree.Item) -> Any:
        return settled.kind(self.sem, it.id, it.obj.data.get("kind") if it.obj else None)

    def picture(self, it: tree.Item) -> bytes | None:
        p = self.params(it)
        if p is None or p.get("drawn_in"):
            return None
        data = self.shown_bytes(it, p)
        src = p.get("sources") or {}
        gen = p["generator"]
        if gen == "sprites":
            pix = previews.sprites(data, p)
        elif gen == "charset":
            pix = previews.charset(data, p)
        elif gen == "screen":
            pix = previews.screen(
                data, p, self._source(src.get("charset")), self._source(src.get("colour"))
            )
        elif gen == "bitmap":
            pix = previews.bitmap(
                data, p, self._source(src.get("screen")), self._source(src.get("colour"))
            )
        else:
            return None
        return png.encode(png.scale(pix, SCALE[gen]))

    def blobs(self) -> Blobs:
        out: Blobs = {}
        for it in self.items:
            if it.obj is None or it.cls != "data":
                continue
            kind = self.kind(it)
            name = stem(it, self.names)
            meta = {"object": it.id, "start": hx(it.start), "end": hx(it.end)}
            if (kind in GRAPHICS and it.form != "inline") or it.form == "music":
                out[f"{DIR}/{name}.bin"] = (self.bytes_of(it.start, it.end), "asset", meta)
            pic = self.picture(it) if kind in GRAPHICS else None
            if pic is not None:
                out[f"{DIR}/{name}.png"] = (pic, "asset", {"object": it.id})
        for t in splits.tunes(self.f):
            label = self.names.get(t.label_at) or f"tune_{t.start:04x}"
            data = psid(t.start, t.init, t.play, self.bytes_of(t.start, t.end), t.player)
            tune: dict[str, Any] = {
                "object": f"tune:{hx(t.start)}",
                "start": hx(t.start),
                "end": hx(t.end),
                "skip": PSID_HEADER + 2,
                "init": hx(t.init),
                "play": hx(t.play),
            }
            out[f"{DIR}/{label}.sid"] = (data, "asset", tune)
        return out

    def _preview_rows(self, p: dict[str, Any]) -> list[tuple[str, str]]:
        gen = str(p["generator"])
        keys = ("count",) if p.get("runs") else ("stride", "count", "mode")
        parts = [gen, *(f"{k} {p[k]}" for k in keys if k in p)]
        parts.append(f"scale {SCALE[gen]}x")
        rows = [("preview", ", ".join(parts))]
        rows += [("drawn", line) for line in preview_text.runs(p)]
        if p.get("inks"):
            rows.append(("cells", "colours as a profile run showed them"))
        for off, n, at in p.get("content") or []:
            rows.append(("bytes shown", f"{n} from `{at}`, which a copy brings to +{off}"))
        cols = p.get("colours") or {}
        if cols:
            shown = (
                f"{k} {v['value']}"
                + (" (assumed)" if v.get("assumed") else "")
                + (f" (from {v['from']})" if v.get("from") else "")
                for k, v in cols.items()
            )
            rows.append(("colours", ", ".join(shown)))
        for label, first, n in p.get("groups") or []:
            rows.append(("frames", f"{label}: {first}-{first + n - 1}"))
        assumed = set(p.get("assumed") or [])
        srcs = []
        for k, ref in (p.get("sources") or {}).items():
            it = self.by_id.get(ref) if isinstance(ref, str) else None
            what = f"{stem(it, self.names)} {ref}" if it is not None else preview_text.source(ref)
            srcs.append(f"{k} {what}" + (" (assumed)" if k in assumed else ""))
        if srcs:
            rows.append(("drawn with", ", ".join(srcs)))
        return rows

    def gallery(self, title: str, blobs: Blobs) -> str | None:
        """`docs/ASSETS.md`: every exported object in address order with its facts, links to
        its files relative to `docs/`, and its picture, then the tables a formula gives. None
        when there is neither."""

        def link(path: str) -> str:
            rel = path.removeprefix("docs/")
            return f"[{rel}]({rel})"

        def size(n: int) -> str:
            return f"{n:,} byte" + ("" if n == 1 else "s")

        def section(head: str, rows: list[tuple[str, str]], pic: str | None) -> list[str]:
            body = [f"## {head}", "", "| | |", "|---|---|"]
            body += [f"| {k} | {v} |" for k, v in rows]
            body.append("")
            if pic is not None:
                body += [f"![{head.split()[0]}]({pic.removeprefix('docs/')})", ""]
            return body

        sections: list[tuple[int, int, list[str]]] = []
        for it in self.items:
            if it.obj is None or it.cls != "data":
                continue
            name = stem(it, self.names)
            raw, pic = f"{DIR}/{name}.bin", f"{DIR}/{name}.png"
            if raw not in blobs and pic not in blobs:
                continue
            rows = [
                ("kind", str(self.kind(it))),
                ("size", size(it.end - it.start)),
                ("source", f"[{it.file}](../{it.file})"),
            ]
            purpose = (self.sem.get(it.id) or {}).get("purpose") if settled.view(
                self.sem, it.id) else None  # fmt: skip
            if purpose:
                rows.insert(1, ("purpose", str(purpose).replace("|", "\\|")))
            if raw in blobs:
                rows.append(("bytes", link(raw)))
            if (made := computed_tables.formula(self.f, it.id)) is not None:
                rows.append(("formula", made))
            p = self.params(it)
            if p is not None and pic in blobs:
                rows += self._preview_rows(p)
            elif p is not None and p.get("drawn_in") in self.by_id:
                there = self.by_id[p["drawn_in"]]
                rows.append(("picture", f"with `{stem(there, self.names)}`, between which and "
                             "this object a copy moves the bytes"))  # fmt: skip
            head = f"{name} `{hx(it.start)}-{hx(it.end - 1)}`"
            sections.append((it.start, 0, section(head, rows, pic if pic in blobs else None)))
        for it in self.items:
            if it.obj is None or it.cls != "data" or not settled.text(self.sem, it.id):
                continue
            sections.append((it.start, 0, self._text_section(it, section, size)))
        for t in splits.tunes(self.f):
            label = self.names.get(t.label_at) or f"tune_{t.start:04x}"
            rows = [
                ("kind", f"music, {t.player} player"),
                ("size", size(t.end - t.start)),
                ("init", f"`{hx(t.init)}`"),
                ("play", f"`{hx(t.play)}`"),
                ("sid", link(f"{DIR}/{label}.sid")),
            ]
            if f"{DIR}/{label}.bin" in blobs:
                rows.append(("bytes", link(f"{DIR}/{label}.bin")))
            head = f"{label} `{hx(t.start)}-{hx(t.end - 1)}`"
            sections.append((t.start, 1, section(head, rows, None)))
        tables = computed_tables.lines(self.f, self.names)
        if not sections and not tables:
            return None
        lines = [
            f"# Assets of {title}",
            "",
            "Copies for people and other tools. The build never reads them: `src/data/` holds "
            "what it assembles. Each `.bin` is the object's bytes with no load address. Pictures "
            "are drawn at the scale stated; a colour or charset marked assumed is a default the "
            "program was not seen to set.",
            "",
        ]
        for _, _, body in sorted(sections, key=lambda s: s[:2]):
            lines += body
        lines += tables
        return wording.page("\n".join(lines).rstrip("\n") + "\n")

    def _text_section(self, it: tree.Item, section: Any, size: Any) -> list[str]:
        """A settled string: its label, extent, purpose and text (the `text_value` strings, else
        the bytes as hex), never a picture."""
        name = stem(it, self.names)
        rec = self.sem.get(it.id) or {}
        view = settled.view(self.sem, it.id) or {}
        shown = (view.get("text") or {}).get("shown")
        rows = [("kind", "text"), ("size", size(it.end - it.start)),
                ("source", f"[{it.file}](../{it.file})")]  # fmt: skip
        if rec.get("purpose"):
            rows.insert(1, ("purpose", str(rec["purpose"]).replace("|", "\\|")))
        if shown is not None:
            rows.append(("shown", "yes" if shown else "never shown (cut content candidate)"))
        tv = next((r for r in self.f.of("text_value") if r.data.get("object") == it.id), None)
        strings = [str(x.get("text", "")) for x in (tv.data.get("strings", []) if tv else [])]
        body = section(f"{name} `{hx(it.start)}-{hx(it.end - 1)}`", rows, None)
        text = strings or [" ".join(f"{b:02X}" for b in self.bytes_of(it.start, it.end))]
        return [*body, "```", *text, "```", ""]

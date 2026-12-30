"""Source lines for data objects with a layout: sprites as binary rows with their picture,
text as `.encoding`/`.text`, and layout rows of any other format one `.byte` line per row.

Every function returns units: `(start, end, text, comment)` over consecutive bytes of the
object, each a line of source that produces exactly those bytes. The renderer adds labels and
address comments, and replaces a unit by plain bytes when a label falls inside it. Nothing here
decides what the bytes are; the layout rows (from the splitters) do.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

from rc64 import encodings
from rc64.render import addresses, byte_rows, fills, forms, settled

Unit = tuple[int, int, str, str]  # start, end, source text, comment
Read = Callable[[int], int]
ROW = 16
INK, DIGITS = ".-o#", ".123"  # a multicolor pixel by its value
ROOM = 6  # bytes of a line whose pixels fit beside it at two columns each
WORDS_PER_LINE = 4  # pointer table entries on one `.word` line
UNSAFE = {'"', "\\"}  # characters a KickAssembler string cannot hold as they are
STRING_MIN = 4  # a decoded string left as bytes is written above them from this length


def hex_units(read: Read, s: int, e: int, comment: str = "", width: int = ROW) -> Iterator[Unit]:
    for a in range(s, e, width):
        b = min(a + width, e)
        vals = ",".join(f"${read(x):02X}" for x in range(a, b))
        yield a, b, f".byte {vals}", comment


def picture(vals: list[int], multi: bool, seen: bool = True) -> str:
    """The pixels of a line. A multicolor pixel is twice as wide as another, so it takes two
    columns where the line has room; as its number in a text asked about (not `seen`), so that
    no earlier question moves."""
    if multi:
        ink = INK if seen else DIGITS
        n = 2 if seen and len(vals) <= ROOM else 1
        return "".join(ink[(v >> (6 - 2 * i)) & 3] * n for v in vals for i in range(4))
    return "".join("#" if v & (0x80 >> i) else "." for v in vals for i in range(8))


def sprite_frame(
    read: Read, s: int, e: int, index: int, base: int, mode: str, seen: bool = True
) -> Iterator[Unit]:
    """One frame: 3 bytes per line with the picture, then what is left (the pad byte)."""
    multi = mode == "multicolour"
    lines = min(21, (e - s) // 3)
    for y in range(lines):
        a = s + 3 * y
        vals = [read(a + i) for i in range(3)]
        note = picture(vals, multi, seen)
        if y == 0:
            note += f"   frame {index} (+{s - base})"
        yield a, a + 3, ".byte " + ",".join(f"%{v:08b}" for v in vals), note
    rest = s + 3 * lines
    if rest < e:
        yield from hex_units(read, rest, e, "pad" if e - rest == 1 else "")


def text_units(read: Read, s: int, e: int, encoding: str) -> Iterator[Unit]:
    """`.text` for every run of bytes that maps back exactly, `.byte` for the others."""
    a = s
    while a < e:
        ch = encodings.char(read(a), encoding)
        if ch is None or ch in UNSAFE:
            name = encodings.control(read(a)) if encoding.startswith("petscii") else None
            yield a, a + 1, f".byte ${read(a):02X}", name or "not a character of the encoding"
            a += 1
            continue
        b, out = a, []
        while b < e:
            c = encodings.char(read(b), encoding)
            if c is None or c in UNSAFE:
                break
            out.append(c)
            b += 1
        yield a, b, f'.text "{"".join(out)}"', ""
        a = b


def string_comments(text_values: list[Any], evidenced: set[str]) -> dict[int, str]:
    """Start address -> a comment line with the decoded string, for every `text_value` string
    the source leaves as bytes that reads as text: its object is in `evidenced` (not a detector
    guess alone: an object above `inferred`, or one a call reaches), and the string has at
    least `STRING_MIN` characters, not all one, with `{$XX}` in at most a quarter of them."""
    out: dict[int, str] = {}
    for t in text_values:
        if t.data["object"] not in evidenced:
            continue
        for st in t.data["strings"]:
            if st.get("rendered") != "bytes":
                continue
            text = str(st["text"])
            escapes = text.count("{$")
            chars = len(text) - 5 * escapes  # (`{$XX}` is one byte)
            if chars < STRING_MIN or len(set(text)) < 2 or escapes * 4 > chars + escapes:
                continue
            out[int(str(st["start"])[1:], 16)] = f'// "{text}"'
    return out


def layout_units(
    read: Read, s: int, rows: list[dict[str, Any]], seen: bool = True
) -> Iterator[tuple[str, Unit]]:
    """The units of an object from its layout rows, each with the directive it needs first
    (`.encoding "..."` before text, else an empty string)."""
    a, frame = s, 0
    for r in rows:
        n, fmt = int(r["bytes"]), r["format"]
        note = str(r.get("comment", ""))
        if fmt == "hex" and n == 1:
            # single bytes in a row: 16 to a line, not a line each
            end = a + int(r["repeat"])
            for us, ue, text in byte_rows.split(read, a, end):
                yield "", (us, ue, text, note)
            a = end
            continue
        for _ in range(int(r["repeat"])):
            if fmt == "sprite":
                for u in sprite_frame(
                    read, a, a + n, frame, s, str(r.get("mode", "unknown")), seen
                ):
                    yield "", u
                frame += 1
            elif fmt == "text" and r.get("encoding"):
                enc = str(r["encoding"])
                for u in text_units(read, a, a + n, enc):
                    yield (f'.encoding "{enc}"' if u[2].startswith(".text") else ""), u
            else:
                for u in hex_units(read, a, a + n, note, n if n <= 32 else ROW):
                    yield "", u
            a += n


def address_rows(lay: Any) -> bool:
    """A layout of nothing but two-byte addresses (a pointer table)."""
    return (
        lay is not None
        and bool(lay.rows)
        and all(r["format"] == "address" and int(r["bytes"]) == 2 for r in lay.rows)
    )


def in_words(r: Any, oid: str) -> bool:
    """The object is written as `.word` lines: its layout or the data pass says it is a table of
    addresses."""
    sem = r.f.semantics
    held = address_rows(r.layouts.get(oid)) and forms.may_hold_addresses(sem, oid)
    return held or settled.words(sem, oid)


def formula(r: Any, out: Any, file: str, o: Any) -> bool:
    """Write `o` with the lines an answer gave for it (`rc64.values.written`), or as the formula
    the `table_formulas` pass fitted (`render/fills.py`); False, with nothing written, when it has
    neither or it is a table of addresses whose entries are labels (one label per entry says more
    than a stride)."""
    from rc64.values import written  # noqa: PLC0415

    if written.write(r, out, file, o):
        return True
    s = int(str(o.data["start"])[1:], 16)
    if addresses.within(r.f, s, int(str(o.data["end"])[1:], 16)) and not r.packet:
        return False
    if in_words(r, o.id) and (r.img.read(s) | r.img.read(s + 1) << 8) in r.named:
        return False
    return fills.write(r, out, file, o)


def word_units(read: Read, s: int, e: int, names: dict[int, str]) -> Iterator[Unit]:
    """`.word` units from `s` while every entry points at an address `names` labels; they stop
    at the first entry that does not (the rest is bytes)."""
    a = s
    while a + 2 <= e:
        got: list[str] = []
        b = a
        while b + 2 <= e and len(got) < WORDS_PER_LINE:
            v = read(b) | read(b + 1) << 8
            name = names.get(v)
            if name is None:
                break
            # (no table points at the CPU port: an entry of 0 is "none")
            got.append(name if v > 1 else f"${v:04X}")
            b += 2
        if not got:
            return
        yield a, b, ".word " + ", ".join(got), ""
        a = b

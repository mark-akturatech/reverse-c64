"""Decode a write to a chip register into its fields, from the KB's checked register sheet.

Pure: (register, value) in, fields and text out. The `annotate` pass, `rc64 kb decode` and
`rc64 show` all call `decode`. A value is a constant, a set of at most `SET_MAX` constants, or an
abstract value with some bits known; fields whose bits are all known are decoded, the rest are
stated as unknown. The write mode decides what the bits mean: `set_clear_mask` names the mask
bits written as 1 and whether bit 7 sets or clears them, `ack_on_1` the flags acknowledged,
`latch` that the value goes to the timer latch, `read_only` that the write does nothing; a field
marked `strobe` is an action when written as 1.

Text: `<symbol> = <value>: <fields>`, at most `TEXT_MAX` characters, cut with `(+n more)`. Fields
with a non-zero value come first, high bits first, then the zero-valued ones; a flag whose label
for its value is `-` is left out (it does nothing worth saying).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from rc64.analyze.state.banking import layer
from rc64.cpu import domain_abstract as d
from rc64.cpu.domain_abstract import AV
from rc64.kbdata import Field, Register

SET_MAX = 8
TEXT_MAX = 120


@dataclass(frozen=True)
class Decoded:
    reg: int
    symbol: str
    values: tuple[int, ...]  # the constants decoded (empty when only some bits are known)
    known: int  # mask of bits known
    bits: int  # their values
    write_mode: str
    fields: tuple[dict[str, object], ...] = field(default_factory=tuple)
    text: str = ""


def _name(r: Register) -> str:
    return r.symbol or f"${r.addr:04X}"


def _field_text(f: Field, v: int) -> str | None:
    if f.kind == "unused":
        return None
    lab = f.label(v)
    if lab == "-":
        return None
    if f.kind in ("flag", "enum") and lab:
        return lab + (" (strobe)" if f.strobe and v else "")
    if f.kind == "address":
        a = f.address(v)
        if a is not None:
            return f"{f.name} {'+' if f.relative_to == 'vic_bank' else ''}${a:04X}"
    width = f.hi - f.lo + 1
    return f"{f.name} {f'${v:02X}' if width == 8 else v}"


def _ordered(r: Register) -> list[Field]:
    return sorted((f for f in r.write if f.kind != "unused"), key=lambda f: -f.lo)


# the port's map bits and the area each one is about: what is mapped there depends on the others too
_MAPS = {"LORAM": 0xA000, "HIRAM": 0xE000, "CHAREN": 0xD000}


def _map_text(f: Field, byte: int, known: int) -> str:
    """What a map bit of the 6510 port does under the other two: BASIC is out with the KERNAL
    (`%101`), and I/O with both (`%100`). Where an unknown bit decides, the bit itself."""
    pats = {p for p in range(8) if not (p ^ byte) & known & 7}
    got = {layer(p, _MAPS[f.name]) for p in pats}
    if len(got) > 1:
        return f"{f.name} {f.value(byte)}"
    (lay,) = got
    if f.name == "CHAREN" and lay == "ram":
        return "RAM at $D000"
    return f.label(int(lay in ("basic", "kernal", "io"))) or f"{f.name} {f.value(byte)}"


def _plain(r: Register, byte: int, known: int = 0xFF) -> list[tuple[Field, int, str | None]]:
    """(field, value, text) for each field whose bits are all known, non-zero values first."""
    out = []
    for f in _ordered(r):
        if f.mask & known != f.mask:
            continue
        v = f.value(byte)
        mapped = r.addr == 1 and f.name in _MAPS
        out.append((f, v, _map_text(f, byte, known) if mapped else _field_text(f, v)))
    out.sort(key=lambda t: (t[1] == 0, -t[0].lo))
    return out


def _fields(rows: list[tuple[Field, int, str | None]]) -> tuple[dict[str, object], ...]:
    out: list[dict[str, object]] = [
        {"name": f.name, "bits": f.bits, "value": v, "label": t} for f, v, t in rows
    ]
    return tuple(out)


def _mask_names(r: Register, byte: int) -> list[str]:
    return [
        f.name
        for f in sorted(r.write, key=lambda f: f.lo)
        if f.lo < 7 and f.kind == "flag" and f.value(byte)
    ]


def _all_mask_names(r: Register) -> list[str]:
    return [f.name for f in sorted(r.write, key=lambda f: f.lo) if f.lo < 7 and f.kind == "flag"]


def _mode_text(r: Register, byte: int) -> list[str] | None:
    """Text for the modes whose meaning is not field by field; None for plain decoding."""
    if r.write_mode == "read_only":
        return ["no effect (read-only)"]
    if r.write_mode == "set_clear_mask":
        names = _mask_names(r, byte)
        verb = "set" if byte & 0x80 else "clear"
        if not names:
            return ["no mask changed"]
        if names == _all_mask_names(r):
            return [f"{verb} all masks ({', '.join(names)})"]
        return [f"{verb} mask{'s' if len(names) > 1 else ''} {', '.join(names)}"]
    if r.write_mode == "ack_on_1":
        acked = [
            f for f in sorted(r.write, key=lambda f: f.lo) if f.kind == "flag" and f.value(byte)
        ]
        if not acked:
            return ["acknowledge nothing"]
        every = [f for f in r.write if f.kind == "flag"]
        if len(acked) == len(every):
            return [f"acknowledge all ({', '.join(f.name for f in acked)})"]
        return [f"acknowledge {', '.join(f.name for f in acked)}"]
    if r.write_mode == "latch":
        return [f"to latch ({' '.join(t for _f, _v, t in _plain(r, byte) if t)})"]
    return None


def _cut(head: str, parts: list[str]) -> str:
    text = head + ", ".join(parts)
    if len(text) <= TEXT_MAX:
        return text
    for n in range(len(parts) - 1, 0, -1):
        cand = head + ", ".join(parts[:n]) + f" (+{len(parts) - n} more)"
        if len(cand) <= TEXT_MAX:
            return cand
    return text[: TEXT_MAX - 3] + "..."


def _one(r: Register, byte: int) -> list[str]:
    mt = _mode_text(r, byte)
    if mt is not None:
        return mt
    return [t for _f, _v, t in _plain(r, byte) if t]


def decode(r: Register, value: AV | int, rmw: bool = False) -> Decoded | None:
    """The decode of a write of `value` to `r`, or None when no bit of it is known.

    `rmw` marks a read-modify-write (`INC`, `ASL`, ...): on an `ack_on_1` register it
    acknowledges the flags it read, whatever they were."""
    sym = _name(r)
    if rmw and r.write_mode == "ack_on_1":
        return Decoded(
            r.addr, sym, (), 0, 0, r.write_mode, (), f"{sym}: acknowledge the pending flags it read"
        )
    av = d.const(value) if isinstance(value, int) else value
    vals = av.members(SET_MAX)
    if vals is not None and len(vals) == 1:
        (b,) = vals
        fields = _fields(_plain(r, b))
        return Decoded(
            r.addr,
            sym,
            (b,),
            0xFF,
            b,
            r.write_mode,
            fields,
            _cut(f"{sym} = ${b:02X}: ", _one(r, b)),
        )
    if vals is not None:
        bs = sorted(vals)
        per = {b: _one(r, b) for b in bs}
        shared = [t for t in per[bs[0]] if all(t in per[b] for b in bs)]
        parts = list(shared)
        for b in bs:
            rest = [t for t in per[b] if t not in shared]
            if rest:
                parts.append(f"${b:02X}: {' '.join(rest)}")
        head = f"{sym} in {{{', '.join(f'${b:02X}' for b in bs)}}}: "
        return Decoded(r.addr, sym, tuple(bs), 0, 0, r.write_mode, (), _cut(head, parts))
    tv, tm = d.as_tnum(av)
    known = 0xFF & ~tm
    if not known:
        return None
    if r.write_mode != "plain":
        return None  # a partly known mask or ack is not worth guessing at
    parts = [t for _f, _v, t in _plain(r, tv, known) if t]
    unknown = [f.name for f in _ordered(r) if f.mask & known != f.mask and f.label(0) != "-"]
    if unknown:
        parts.append(f"{', '.join(unknown)} unknown")
    fields = _fields(_plain(r, tv, known))
    return Decoded(
        r.addr,
        sym,
        (),
        known,
        tv & known,
        r.write_mode,
        fields,
        _cut(f"{sym} = {_pattern(tv, known)}: ", parts),
    )


def _pattern(tv: int, known: int) -> str:
    """%10.1.... style: known bits as digits, unknown as dots."""
    return "%" + "".join(str((tv >> i) & 1) if known & (1 << i) else "." for i in range(7, -1, -1))

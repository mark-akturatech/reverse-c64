"""The decodes of a patched opcode whose stored values are all known.

An `opcode_value` that lists every value its proven stores put there (`stored`), each of the
image instruction's length (a `JMP` toggled to `BIT`, `$4C`/`$2C`), runs as each of them: the
walker walks every decode's successors and the state walk steps each one. The image's own
opcode runs only if the instruction executes before any store: its decode is proven only when
a store also puts it there. Anything else stays a guess (`walk`'s `generated`).
"""

from __future__ import annotations

from dataclasses import dataclass

from rc64.analyze.base import StoreView
from rc64.analyze.util import parse_hex
from rc64.cpu.decode import Instruction, decode
from rc64.cpu.opcodes import info
from rc64.load.image import Image


@dataclass(frozen=True)
class Variants:
    stored: tuple[int, ...]  # the opcodes the stores put there
    image_stored: bool  # the image's own opcode is one of them


def variants(view: StoreView, img: Image) -> dict[int, Variants]:
    """Site -> its known decodes, for every `opcode_value` that has them."""
    out: dict[int, Variants] = {}
    for o in view.of("opcode_value"):
        stored = o.data.get("stored")
        site = parse_hex(o.data["site"])
        if stored is None or o.authority == "inferred" or not img.loaded(site):
            continue
        own = img.read(site)
        vals = tuple(parse_hex(v) for v in stored)
        n = _length(own)
        if vals and all(_length(v) == n for v in vals):
            out[site] = Variants(vals, own in vals)
    return out


def _length(op: int) -> int:
    i = info(op)
    return 2 if i.mnemonic == "brk" else i.length


def decode_as(img: Image, ins: Instruction, opcode: int) -> Instruction:
    """`ins` with its opcode byte replaced (its operand bytes as the image holds them)."""
    a = ins.addr
    return decode(lambda x: opcode if x == a else img.read(x & 0xFFFF), a)

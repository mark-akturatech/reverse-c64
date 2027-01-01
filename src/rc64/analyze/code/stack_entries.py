"""The `stack_entries` pass: return addresses on a snapshot's stack.

A snapshot taken inside a subroutine holds its caller's return address on the stack: the address
of the `JSR`'s last byte, low byte first, above the stack pointer. Every byte pair above SP is
tried at every offset (a `PHA` shifts the alignment); a pair is a return address when the three
bytes before the address it resumes at are a `JSR` in program RAM whose operand is a place code
can be. Anything else is pushed data and gives nothing, and so does a pair that points into a text:
`" BY CAPTAIN"` holds the bytes of `JSR $5942`. Each hit is a `stack_return`, which the
`entries` pass turns into a `derived` entry (source `stack_return`) that cites the stack cells.
"""

from __future__ import annotations

from collections.abc import Iterable

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.util import hx, image, parse_hex, program_mask
from rc64.load.image import Image
from rc64.store.records import Record

JSR = 0x20
STACK = 0x0100
AROUND = 6  # bytes looked at on each side of a call
LETTERS = (range(0x41, 0x5B), range(0x01, 0x1B))  # of a text in PETSCII, in screen codes
SIGNS = (range(0x20, 0x60), range(0x00, 0x40))
CODE_FLOOR = 0x0200  # below this is zero page and the stack: no call site, no call target


class StackEntries(Pass):
    name = "stack_entries"
    needs = frozenset({"image", "seed_state"})
    uses = frozenset({"ram_window"})
    produces = frozenset({"stack_return"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        img = image(view)
        seed = view.artifact("seed") or {}
        sp = (seed.get("cpu") or {}).get("sp")
        if img.format != "vsf" or sp is None:
            return
        mask = program_mask(view)
        pos = (int(sp) & 0xFF) + 1
        while pos < 0xFF:
            lo, hi = STACK + pos, STACK + pos + 1
            if not (img.loaded(lo) and img.loaded(hi)):
                pos += 1
                continue
            resume = ((img.read(lo) | img.read(hi) << 8) + 1) & 0xFFFF
            site = resume - 3
            if not self._is_call(img, mask, site, resume):
                pos += 1
                continue
            yield self.rec(
                "stack_return",
                f"stack_return:{hx(lo)}",
                "derived",
                {
                    "addr": hx(resume),
                    "cells": [hx(lo), hx(hi)],
                    "jsr": hx(site),
                    "callee": hx(img.read(site + 1) | img.read(site + 2) << 8),
                },
                ["seed:main"],
            )
            pos += 2  # both bytes belong to this return address

    @staticmethod
    def _is_call(img: Image, mask: bytearray, site: int, resume: int) -> bool:
        if site < CODE_FLOOR or resume < 3 or STACK <= site < STACK + 0x100:
            return False
        if not all(mask[a] for a in range(site, resume + 1)):
            return False  # the JSR and the instruction after it must be program RAM
        if img.read(site) != JSR:
            return False
        if (img.read(site + 1) | img.read(site + 2) << 8) < CODE_FLOOR:
            return False
        near = [img.read(a) for a in range(site - AROUND, min(resume + AROUND, 0x10000))]
        return not any(all(b in signs for b in near) and sum(b in abc for b in near) * 2 > len(near)
                       for abc, signs in zip(LETTERS, SIGNS, strict=True))  # fmt: skip


def entries_from_stack(view: StoreView) -> Iterable[tuple[int, str]]:
    """(address, record id) per stack return address, for the `entries` pass."""
    for r in view.of("stack_return"):
        yield parse_hex(r.data["addr"]), r.id

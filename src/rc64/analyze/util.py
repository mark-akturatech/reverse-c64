"""Shared helpers for passes: the decoder over the image, ranges and formatting."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from functools import lru_cache
from typing import Any

from rc64.analyze.base import StoreView
from rc64.cpu.decode import Instruction, decode
from rc64.load.image import Image


def hx(a: int) -> str:
    # $10000 is the exclusive end of a range that runs to the top of memory, not $0000
    return "$10000" if a == 0x10000 else f"${a & 0xFFFF:04X}"


@lru_cache(maxsize=1 << 16)  # (the same few thousand addresses, asked millions of times)
def parse_hex(text: str) -> int:
    return int(str(text).lstrip("$"), 16)


class Decoder:
    """Cached decode of the image at any offset; `fits` says whether all bytes are loaded."""

    def __init__(self, image: Image) -> None:
        self.image = image
        self._cache: dict[int, Instruction] = {}

    def at(self, addr: int) -> Instruction:
        ins = self._cache.get(addr)
        if ins is None:
            ins = decode(self.image.read, addr)
            self._cache[addr] = ins
        return ins

    def fits(self, ins: Instruction, mask: bytearray | bytes) -> bool:
        return (
            all(mask[(ins.addr + i) & 0xFFFF] for i in range(ins.length))
            and ins.addr + ins.length <= 0x10000
        )


def image(view: StoreView) -> Image:
    img = view.artifact("image")
    assert isinstance(img, Image)
    return img


def decoder(view: StoreView) -> Decoder:
    d = view.artifact("decoder")
    if d is None:
        d = Decoder(image(view))
        view.artifacts["decoder"] = d
    assert isinstance(d, Decoder)
    return d


def program_mask(view: StoreView) -> bytearray:
    """Bytes that can be program: the load stage's mask under the seed state, plus RAM under a
    ROM that a reachable state banks out (`ram_window`)."""
    m = view.artifact("program_mask")
    if m is None:
        return image(view).mask
    assert isinstance(m, bytearray)
    wins = view.of("ram_window")
    if not wins:
        return m
    key = tuple(sorted(w.id for w in wins))
    cached = view.artifact("program_mask_windows")
    if cached is not None and cached[0] == key:
        return cached[1]  # type: ignore[no-any-return]
    out = bytearray(m)
    img = image(view)
    for w in wins:
        s, e = parse_hex(w.data["start"]), parse_hex(w.data["end"])
        for a in range(s, e):
            out[a] = img.mask[a]
    view.artifacts["program_mask_windows"] = (key, out)
    return out


def runs(addrs: Iterable[int]) -> Iterator[tuple[int, int]]:
    """Sorted addresses as (start, end_exclusive) runs."""
    start = prev = None
    for a in sorted(set(addrs)):
        if start is None:
            start = prev = a
            continue
        assert prev is not None
        if a == prev + 1:
            prev = a
            continue
        yield start, prev + 1
        start = prev = a
    if start is not None and prev is not None:
        yield start, prev + 1


def ins_map(view: StoreView) -> dict[int, dict[str, Any]]:
    """addr -> instruction record data (with authority) from the walk."""
    out = {}
    for r in view.of("ins"):
        d = dict(r.data)
        d["authority"] = r.authority
        out[parse_hex(d["addr"])] = d
    return out
